from datetime import datetime, timedelta, timezone
from os import environ
from unittest.mock import patch
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from dotenv import load_dotenv
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.db import get_session
from app.main import app
from app.models import DeliveryEvent, Run


@pytest.fixture(scope="session")
def pg_engine():
    load_dotenv(environ.get("LAB2_ENV_FILE", ".env"))
    url = environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.fail("Set TEST_DATABASE_URL to a separate PostgreSQL test database.")
    db = make_url(url)
    if not db.drivername.startswith("postgresql") or not (db.database or "").endswith("_test"):
        pytest.fail("Use a PostgreSQL database whose name ends with _test.")
    with patch.dict(environ, {"DATABASE_URL": url}):
        command.upgrade(Config("alembic.ini"), "head")
    engine = create_engine(url)
    yield engine
    engine.dispose()


@pytest.fixture()
def client(pg_engine):
    with pg_engine.connect() as connection, connection.begin() as transaction:
        def db_override():
            with Session(connection, expire_on_commit=False,
                         join_transaction_mode="create_savepoint") as session:
                yield session

        app.dependency_overrides[get_session] = db_override
        try:
            with TestClient(app, base_url="http://testserver/api/v1") as browser:
                yield browser, connection
        finally:
            app.dependency_overrides.pop(get_session)
            if transaction.is_active:
                transaction.rollback()


def post(browser, path, payload):
    response = browser.post(path, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def prepare(browser, *, timeout=180):
    operator = post(browser, "users", {"name": "Тестовий оператор", "email": "lab@example.invalid"})
    nodes = [
        post(browser, "nodes", {"code": code, "name": f"Вузол {code}"})
        for code in ("A", "B")
    ]
    scenario = post(browser, "scenarios", {"title": "Тестовий сценарій"})
    version = post(browser, f"scenarios/{scenario['id']}/versions",
                   {"message": "Навчальне сповіщення", "timeout_seconds": timeout})
    payload = {"operator_id": operator["id"], "scenario_version_id": version["id"],
               "node_ids": [node["id"] for node in nodes]}
    return nodes, scenario, payload


def event(kind, occurred_at=None):
    return {
        "event_id": str(uuid4()),
        "kind": kind,
        "occurred_at": (occurred_at or datetime.now(timezone.utc)).isoformat(),
    }


def test_catalog_crud_and_unique_code(client):
    browser, _ = client
    payload = {"code": "TEST", "name": "Пробний вузол"}
    node = post(browser, "nodes", payload)
    endpoint = f"nodes/{node['id']}"
    assert browser.get(endpoint).json()["code"] == "TEST"
    assert browser.post("nodes", json=payload).status_code == 409
    response = browser.put(endpoint, json={"code": "TEST", "name": "Вузол 1"})
    assert response.json()["name"] == "Вузол 1"
    assert browser.delete(endpoint).status_code == 204
    assert browser.get(endpoint).status_code == 404


def test_version_remains_attached_and_run_blocks_delete(client):
    browser, _ = client
    nodes, scenario, payload = prepare(browser)
    version_url = f"scenarios/{scenario['id']}/versions"
    first = post(browser, "runs", payload)
    second_version = post(browser, version_url, {"message": "Змінений текст"})
    assert second_version["version"] == 2
    assert browser.get(f"runs/{first['id']}").json()["scenario_version_id"] != second_version["id"]
    assert browser.get(f"nodes/{nodes[0]['id']}/messages").json()[0]["message"] == "Навчальне сповіщення"
    assert browser.delete(f"scenarios/{scenario['id']}").status_code == 409
    assert browser.delete(f"nodes/{nodes[0]['id']}").status_code == 409


def test_two_nodes_and_buffered_confirmation(client):
    browser, connection = client
    (a, b), _, payload = prepare(browser)
    run = post(browser, "runs", payload)
    run_id = run["id"]
    for node in (a, b):
        node_id = node["id"]
        assert browser.get(f"nodes/{node_id}/messages").json()[0]["run_id"] == run_id
        post(browser, f"runs/{run_id}/nodes/{node_id}/events", event("received"))
        assert browser.get(f"nodes/{node_id}/messages").json() == []
    post(browser, f"runs/{run_id}/nodes/{a['id']}/events", event("confirmed"))
    before = browser.get(f"runs/{run_id}").json()
    assert (before["received_count"], before["confirmed_count"]) == (2, 1)

    at_node = datetime.now(timezone.utc) - timedelta(seconds=4)
    endpoint = f"runs/{run_id}/nodes/{b['id']}/events"
    buffered = event("confirmed", at_node)
    saved = post(browser, endpoint, buffered)
    repeat = browser.post(endpoint, json=buffered)
    assert repeat.status_code == 200 and repeat.json() == saved
    assert browser.post(endpoint, json={**buffered, "kind": "received"}).status_code == 409
    assert browser.post(endpoint, json=event("confirmed")).status_code == 409
    after = browser.get(f"runs/{run_id}").json()
    assert (after["received_count"], after["confirmed_count"]) == (2, 2)
    assert datetime.fromisoformat(saved["ingested_at"]) > datetime.fromisoformat(saved["occurred_at"])
    rows = connection.scalar(select(func.count()).select_from(DeliveryEvent)
                             .where(DeliveryEvent.run_id == run_id))
    assert rows == 4


def test_validation_and_unknown_delivery(client):
    browser, _ = client
    (a, _), _, payload = prepare(browser)
    repeated_nodes = {**payload, "node_ids": [a["id"], a["id"]]}
    assert browser.post("runs", json=repeated_nodes).status_code == 422
    assert browser.post("runs", json={**payload, "operator_id": 999999}).status_code == 404
    run = post(browser, "runs", payload)
    assert browser.post(f"runs/{run['id']}/nodes/999999/events",
                        json=event("received")).status_code == 404
    no_zone = {**event("received"), "occurred_at": "2026-12-01T12:00:00"}
    assert browser.post(f"runs/{run['id']}/nodes/{a['id']}/events", json=no_zone).status_code == 422


def test_heartbeat_status(client):
    browser, _ = client
    (a, _), _, _ = prepare(browser)
    endpoint = f"nodes/{a['id']}"
    assert browser.get(f"{endpoint}/status").json()["status"] == "unknown"
    assert browser.post(f"{endpoint}/heartbeats").status_code == 201
    assert browser.get(f"{endpoint}/status").json()["status"] == "online"


def test_expired_run_keeps_late_event_in_history(client):
    browser, connection = client
    (a, _), _, payload = prepare(browser, timeout=1)
    run = post(browser, "runs", payload)
    connection.execute(Run.__table__.update().where(Run.id == run["id"]).values(
        started_at=datetime.now(timezone.utc) - timedelta(minutes=2),
        deadline_at=datetime.now(timezone.utc) - timedelta(minutes=1),
    ))
    assert browser.get(f"nodes/{a['id']}/messages").json() == []
    post(browser, f"runs/{run['id']}/nodes/{a['id']}/events", event("received"))
    detail = browser.get(f"runs/{run['id']}").json()
    assert detail["received_count"] == 0
    assert detail["deliveries"][0]["status"] == "expired"
    assert len(detail["deliveries"][0]["events"]) == 1
