import argparse
from datetime import datetime, timezone
import json
from os import environ
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

from dotenv import load_dotenv
import httpx2

from scripts.bootstrap_demo import DEMO_USERS


def body(kind: str) -> dict[str, str]:
    return {"event_id": str(uuid4()), "kind": kind,
            "occurred_at": datetime.now(timezone.utc).isoformat()}


def request(client, method, url, expected=200, **values):
    response = client.request(method, "/api/v1" + url, **values)
    if response.status_code != expected:
        raise RuntimeError(f"{method} {url}: HTTP {response.status_code}; {response.text}")
    return response.json()


def put_event(device, run_id, node_id, payload, expected=201):
    return request(device, "POST", f"/runs/{run_id}/nodes/{node_id}/events", expected, json=payload)


def start(operator, version_id, node_ids, timeout):
    return request(operator, "POST", "/runs", 201,
                   json={"scenario_version_id": version_id, "node_ids": node_ids, "timeout_seconds": timeout})


def get_result(operator, run_id, a, b):
    result = request(operator, "GET", f"/runs/{run_id}")
    if (result["received_count"], result["confirmed_count"]) != (a, b):
        raise RuntimeError("Неочікувані лічильники прогону.")
    return result


def run_demo(api_url, video: bool) -> dict:
    load_dotenv(environ.get("LAB3_ENV_FILE", ".env"))
    (_, admin_email, admin_env, _), (_, operator_email, operator_env, _) = DEMO_USERS[:2]
    with (
        httpx2.Client(base_url=api_url, auth=(admin_email, environ[admin_env]), timeout=10) as admin,
        httpx2.Client(base_url=api_url, auth=(operator_email, environ[operator_env]), timeout=10) as operator,
    ):
        health = admin.get("/health")
        if health.status_code != 200 or health.json().get("lab") != "3":
            raise RuntimeError("За цією адресою має працювати сервер ЛР № 3.")

        suffix = uuid4().hex[:8]
        nodes = [
            request(admin, "POST", "/nodes", 201, json={"code": f"{code}-{suffix}", "name": f"Вузол {code}"})
            for code in ("A", "B")
        ]
        a, b = (node["id"] for node in nodes)
        keys = [request(admin, "POST", f"/nodes/{id_}/key", 201)["key"] for id_ in (a, b)]
        scenario = request(admin, "POST", "/scenarios", 201, json={"title": f"Навчальний сценарій {suffix}"})
        version = request(admin, "POST", f"/scenarios/{scenario['id']}/versions", 201,
                          json={"message": "Навчальне сповіщення. Підтвердьте отримання."})
        with (
            httpx2.Client(base_url=api_url, headers={"X-Node-Key": keys[0]}, timeout=10) as device_a,
            httpx2.Client(base_url=api_url, headers={"X-Node-Key": keys[1]}, timeout=10) as device_b,
        ):
            devices = ((a, device_a), (b, device_b))
            for node_id, node in devices:
                request(node, "POST", f"/nodes/{node_id}/heartbeats", 201)
            availability = request(operator, "GET", f"/nodes/{a}/status")["status"]
            if availability != "online":
                raise RuntimeError("Після службового сигналу вузол має бути доступним.")
            successful = start(operator, version["id"], [a, b], 30)
            for node_id, node in devices:
                messages = request(node, "GET", f"/nodes/{node_id}/messages")
                if not any(item["run_id"] == successful["id"] for item in messages):
                    raise RuntimeError("Вузол не одержав навчальне повідомлення.")
                put_event(node, successful["id"], node_id, body("received"))
                put_event(node, successful["id"], node_id, body("confirmed"))
            success_detail = get_result(operator, successful["id"], 2, 2)
            if success_detail["finish_reason"] != "criteria_met":
                raise RuntimeError("Вчасний прогін має завершитися за критерієм.")

            started = start(operator, version["id"], [a, b], 5)
            run_id = started["id"]
            for node_id, node in devices:
                put_event(node, run_id, node_id, body("received"))
            connection = f"/runs/{run_id}/nodes/{b}/connection"
            request(operator, "PUT", connection, json={"offline": True})
            pending = body("confirmed")
            put_event(device_b, run_id, b, pending, expected=503)
            put_event(device_a, run_id, a, body("confirmed"))

            wait_limit = monotonic() + 12
            while True:
                before = get_result(operator, run_id, 2, 1)
                if before["finish_reason"] == "timeout":
                    break
                if monotonic() >= wait_limit:
                    raise RuntimeError("Сервер не завершив прогін після дедлайну.")
                sleep(0.35)

            request(operator, "PUT", connection, json={"offline": False})
            late = put_event(device_b, run_id, b, pending)
            repeat = put_event(device_b, run_id, b, pending, expected=200)
            after = get_result(operator, run_id, 2, 1)
            if (
                not late["late"] or repeat != late or after["finished_at"] != before["finished_at"]
                or after["finish_reason"] != "timeout" or after["late_event_count"] != 1
                or sum(len(row["events"]) for row in after["deliveries"]) != 4
            ):
                raise RuntimeError("Помилка фіксації результату або обробки повтору.")

        audit = request(admin, "GET", f"/admin/audit?target_type=run&target_id={run_id}")
        modes = [entry["details"]["offline"] for entry in audit if entry["action"] == "run.connection.update"]
        if modes != [False, True]:
            raise RuntimeError("Не знайдено обох змін режиму зв’язку.")
        admin_result = {}
        if not video:
            endpoint = f"/nodes/{b}/settings"
            new_interval = {"heartbeat_interval_seconds": 15}
            forbidden = request(operator, "PATCH", endpoint, expected=403, json=new_interval)
            allowed = request(admin, "PATCH", endpoint, json=new_interval)
            entries = request(admin, "GET", f"/admin/audit?target_type=node&target_id={b}&limit=1")
            if allowed["heartbeat_interval_seconds"] != 15 or entries[0]["details"] != {
                "previous_interval_seconds": 10, "interval_seconds": 15
            }:
                raise RuntimeError("Неочікуваний результат адміністративної операції.")
            admin_result = {"operator_http": 403, "admin_http": 200, "refusal": forbidden,
                            "node": allowed, "audit": entries[0]}
        summary = request(operator, "GET", f"/runs/{run_id}/summary")
        return {"success": success_detail, "timeout": after, "late": late, "repeat_http": 200,
                "blocked_event_http": 503, "availability_after_heartbeat": availability,
                "summary": summary, "node_a": a, "node_b": b, "version_id": version["id"],
                "connection_audit": audit, "administration": admin_result}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8001")
    parser.add_argument("--video", action="store_true")
    parser.add_argument("--output", type=Path)
    options = parser.parse_args()
    result = run_demo(options.url, options.video)
    if options.output:
        options.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Прогін за критерієм: run_id = {result['success']['id']}; отримали 2/2; підтвердили 2/2")
    print(f"Прогін за таймаутом: run_id = {result['timeout']['id']}; отримали 2/2; підтвердили 1/2")
    print(f"Вузол A: node_id = {result['node_a']}. Вузол B: node_id = {result['node_b']}.")
    print("Імітація збою: HTTP 503. Запізніла подія: HTTP 201. Повтор: HTTP 200.")
    if not options.video:
        print("Зміна параметра: оператор HTTP 403, адміністратор HTTP 200. Запис журналу перевірено.")


if __name__ == "__main__":
    main()
