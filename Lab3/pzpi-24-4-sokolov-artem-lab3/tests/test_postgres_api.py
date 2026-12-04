from datetime import datetime, timedelta, timezone
from os import environ
from unittest.mock import patch
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from dotenv import load_dotenv
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, update
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.db import get_session
from app.main import app
from app.models import AuditEntry, DeliveryEvent, Heartbeat, Run, User
from app.security import hash_password

PASSWORD = "test-lab3-local"
ADMIN = ("admin@tests.invalid", PASSWORD)
OPERATOR = ("operator@tests.invalid", PASSWORD)
OBSERVER = ("observer@tests.invalid", PASSWORD)
PARTICIPANT = ("participant@tests.invalid", PASSWORD)


@pytest.fixture(scope="session")
def pg_engine():
    load_dotenv(environ.get("LAB3_ENV_FILE", ".env"))
    url = environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.fail("Вкажіть TEST_DATABASE_URL.")
    parsed = make_url(url)
    if not parsed.drivername.startswith("postgresql") or not (parsed.database or "").endswith("_test"):
        pytest.fail("Потрібна окрема тестова база PostgreSQL.")
    with patch.dict(environ, {"DATABASE_URL": url}):
        command.upgrade(Config("alembic.ini"), "head")
    engine = create_engine(url)
    yield engine
    engine.dispose()


@pytest.fixture()
def client(pg_engine):
    with pg_engine.connect() as connection, connection.begin() as transaction:
        hashed = hash_password(PASSWORD)
        connection.execute(User.__table__.insert(), [
            {"name": role, "email": credentials[0], "role": role, "password_hash": hashed}
            for role, credentials in (("admin", ADMIN), ("operator", OPERATOR),
                                      ("observer", OBSERVER), ("participant", PARTICIPANT))
        ])

        def db_override():
            with Session(connection, expire_on_commit=False, join_transaction_mode="create_savepoint") as db:
                yield db

        app.dependency_overrides[get_session] = db_override
        try:
            with TestClient(app, base_url="http://testserver/api/v1") as browser:
                yield browser, connection
        finally:
            app.dependency_overrides.pop(get_session)
            if transaction.is_active:
                transaction.rollback()


def post(browser, path, payload=None, *, auth=ADMIN, headers=None, expected=201):
    response = browser.post(path, json=payload, auth=auth, headers=headers)
    assert response.status_code == expected, response.text
    return response.json()


def prepare(browser):
    nodes = [post(browser, "nodes", {"code": code, "name": f"Вузол {code}"})["id"] for code in ("A", "B")]
    keys = {node: {"X-Node-Key": post(browser, f"nodes/{node}/key")["key"]} for node in nodes}
    scenario = post(browser, "scenarios", {"title": "Навчальний сценарій"})["id"]
    version = post(browser, f"scenarios/{scenario}/versions", {"message": "Навчальне сповіщення"})
    return nodes, keys, scenario, {"scenario_version_id": version["id"], "node_ids": nodes}


def event(kind):
    return {"event_id": str(uuid4()), "kind": kind, "occurred_at": datetime.now(timezone.utc).isoformat()}


def send(browser, run_id, node_id, keys, data, expected=201):
    return post(browser, f"runs/{run_id}/nodes/{node_id}/events", data,
                auth=None, headers=keys[node_id], expected=expected)


def result(browser, run_id):
    response = browser.get(f"runs/{run_id}", auth=OPERATOR)
    assert response.status_code == 200, response.text
    return response.json()


def test_catalog_audit_and_duplicate_rollback(client):
    browser, connection = client
    payload = {"code": "A", "name": "Вузол A"}
    node = post(browser, "nodes", payload)
    endpoint = f"nodes/{node['id']}"
    assert browser.get(endpoint, auth=OBSERVER).json()["code"] == "A"
    assert browser.post("nodes", json=payload, auth=ADMIN).status_code == 409
    assert browser.put(endpoint, json={**payload, "name": "Вузол 1"}, auth=ADMIN).json()["name"] == "Вузол 1"
    assert browser.delete(endpoint, auth=ADMIN).status_code == 204
    assert browser.get(endpoint, auth=ADMIN).status_code == 404
    actions = connection.scalars(select(AuditEntry.action).where(AuditEntry.target_id == node["id"])
                                 .order_by(AuditEntry.id)).all()
    assert actions == ["node.create", "node.update", "node.delete"]


def test_permissions_and_settings_audit(client):
    browser, _ = client
    node = post(browser, "nodes", {"code": "A", "name": "Вузол A"})
    path = f"nodes/{node['id']}/settings"
    data = {"heartbeat_interval_seconds": 15}
    assert browser.patch(path, json=data).status_code == 401
    assert browser.patch(path, json=data, auth=OPERATOR).status_code == 403
    assert browser.get(f"nodes/{node['id']}", auth=OBSERVER).json()["heartbeat_interval_seconds"] == 10
    assert browser.patch(path, json=data, auth=ADMIN).json()["heartbeat_interval_seconds"] == 15
    assert browser.get("admin/audit", auth=OBSERVER).status_code == 403
    entry = browser.get("admin/audit", params={"target_type": "node", "target_id": node["id"], "limit": 1},
                        auth=ADMIN).json()[0]
    assert entry["action"] == "node.settings.update" and entry["actor_role"] == "admin"
    assert entry["details"] == {"previous_interval_seconds": 10, "interval_seconds": 15}


def test_user_roles_and_device_key_rotation(client):
    browser, _ = client
    data = {"name": "Учасник", "email": "new@tests.invalid", "password": PASSWORD, "role": "participant"}
    assert browser.post("users", json={**data, "password": "локальний-пароль"}, auth=ADMIN).status_code == 422
    user = post(browser, "users", data)
    assert user["role"] == "participant" and "password_hash" not in user
    assert browser.get("users", auth=(data["email"], PASSWORD)).status_code == 403
    admin = browser.get("auth/me", auth=ADMIN).json()
    assert browser.delete(f"users/{admin['id']}", auth=ADMIN).status_code == 409
    (a, b), keys, _, _ = prepare(browser)
    assert browser.get(f"nodes/{a}/messages", auth=ADMIN).status_code == 401
    assert browser.get(f"nodes/{b}/messages", headers=keys[a]).status_code == 403
    new = post(browser, f"nodes/{a}/key")["key"]
    assert browser.get(f"nodes/{a}/messages", headers=keys[a]).status_code == 401
    assert browser.get(f"nodes/{a}/messages", headers={"X-Node-Key": new}).status_code == 200


def test_version_and_existing_delivery_references(client):
    browser, _ = client
    (a, _), keys, scenario, payload = prepare(browser)
    first = post(browser, "runs", payload, auth=OPERATOR)
    second = post(browser, f"scenarios/{scenario}/versions", {"message": "Новий текст"})
    assert second["version"] == 2
    assert result(browser, first["id"])["scenario_version_id"] != second["id"]
    assert browser.get(f"nodes/{a}/messages", headers=keys[a]).json()[0]["message"] == "Навчальне сповіщення"
    assert browser.delete(f"scenarios/{scenario}", auth=ADMIN).status_code == 409
    assert browser.delete(f"nodes/{a}", auth=ADMIN).status_code == 409


def test_completed_run_and_duplicate_event(client):
    browser, connection = client
    (a, b), keys, _, payload = prepare(browser)
    run_id = post(browser, "runs", payload, auth=OPERATOR)["id"]
    for node in (a, b):
        send(browser, run_id, node, keys, event("received"))
        assert browser.get(f"nodes/{node}/messages", headers=keys[node]).json() == []
    send(browser, run_id, a, keys, event("confirmed"))
    assert result(browser, run_id)["finish_reason"] is None
    confirmation = event("confirmed")
    saved = send(browser, run_id, b, keys, confirmation)
    assert send(browser, run_id, b, keys, confirmation, expected=200) == saved
    send(browser, run_id, b, keys, {**confirmation, "kind": "received"}, expected=409)
    after = result(browser, run_id)
    assert after["finish_reason"] == "criteria_met" and after["finished_at"] == saved["ingested_at"]
    assert (after["received_count"], after["confirmed_count"], after["confirmed_percent"]) == (2, 2, 100)
    assert all(row["received_latency_ms"] >= 0 for row in after["deliveries"])
    assert connection.scalar(select(func.count()).select_from(DeliveryEvent).where(DeliveryEvent.run_id == run_id)) == 4


def test_timeout_while_one_node_disconnected(client):
    browser, connection = client
    (a, b), keys, _, payload = prepare(browser)
    run_id = post(browser, "runs", payload, auth=OPERATOR)["id"]
    for node in (a, b):
        send(browser, run_id, node, keys, event("received"))
    control = f"runs/{run_id}/nodes/{b}/connection"
    assert browser.put(control, json={"offline": True}, auth=OBSERVER).status_code == 403
    assert browser.put(control, json={"offline": True}, auth=OPERATOR).json()["offline"] is True
    pending = event("confirmed")
    send(browser, run_id, b, keys, pending, expected=503)
    timely = send(browser, run_id, a, keys, event("confirmed"))
    deadline = datetime.fromisoformat(timely["ingested_at"])
    connection.execute(update(Run).where(Run.id == run_id).values(deadline_at=deadline))
    before = result(browser, run_id)
    assert before["finish_reason"] == "timeout" and before["finished_at"] == before["deadline_at"]
    assert browser.put(control, json={"offline": False}, auth=OPERATOR).json()["offline"] is False
    late = send(browser, run_id, b, keys, pending)
    assert late["late"] is True and send(browser, run_id, b, keys, pending, expected=200) == late
    after = result(browser, run_id)
    assert after["finished_at"] == before["finished_at"]
    assert (after["received_count"], after["confirmed_count"], after["confirmed_percent"], after["late_event_count"]) == (2, 1, 50, 1)
    summary = browser.get(f"runs/{run_id}/summary", auth=PARTICIPANT).json()
    assert summary["confirmed_percent"] == 50 and "operator_id" not in summary and "deliveries" not in summary


def test_expired_before_first_receipt_and_validation(client):
    browser, connection = client
    (a, _), keys, _, payload = prepare(browser)
    assert browser.post("runs", json=payload, auth=OBSERVER).status_code == 403
    assert browser.post("runs", json={**payload, "node_ids": [a, a]}, auth=OPERATOR).status_code == 422
    assert browser.post("runs", json={**payload, "operator_id": 999999}, auth=OPERATOR).status_code == 403
    run_id = post(browser, "runs", payload, auth=OPERATOR)["id"]
    past = datetime.now(timezone.utc) - timedelta(minutes=1)
    connection.execute(update(Run).where(Run.id == run_id)
                       .values(started_at=past - timedelta(seconds=30), deadline_at=past))
    assert browser.get(f"nodes/{a}/messages", headers=keys[a]).json() == []
    assert send(browser, run_id, a, keys, event("received"))["late"] is True
    after = result(browser, run_id)
    assert after["received_count"] == 0 and after["deliveries"][0]["status"] == "expired"


def test_heartbeat_availability(client):
    browser, connection = client
    (a, _), keys, _, _ = prepare(browser)
    endpoint = f"nodes/{a}"
    assert browser.get(f"{endpoint}/status", auth=OBSERVER).json()["status"] == "unknown"
    beat = post(browser, f"{endpoint}/heartbeats", auth=None, headers=keys[a])
    assert browser.get(f"{endpoint}/status", auth=OBSERVER).json()["status"] == "online"
    old = datetime.now(timezone.utc) - timedelta(minutes=1)
    connection.execute(update(Heartbeat).where(Heartbeat.id == beat["id"]).values(ingested_at=old))
    assert browser.get(f"{endpoint}/status", auth=OBSERVER).json()["status"] == "offline"
