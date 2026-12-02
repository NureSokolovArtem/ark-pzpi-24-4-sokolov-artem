import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from time import sleep
from uuid import uuid4

import httpx2


def payload(kind):
    return {
        "event_id": str(uuid4()),
        "kind": kind,
        "occurred_at": datetime.now(timezone.utc).isoformat(),
    }


def send(client, method, path, expected, data=None):
    response = client.request(method, path, json=data)
    if response.status_code != expected:
        raise RuntimeError(f"{method} {path}: HTTP {response.status_code} {response.text}")
    print(f"{method:4} {path} -> {response.status_code}", flush=True)
    return response.json()


def prepare_run_data(client, *, timeout_seconds=180):
    suffix = uuid4().hex[:8]
    operator = send(client, "POST", "users", 201,
                    {"name": "Демо-оператор", "email": f"lab2-{suffix}@example.invalid"})
    node_a, node_b = (
        send(client, "POST", "nodes", 201, {"code": f"{name}-{suffix}", "name": f"Вузол {name}"})
        for name in ("A", "B")
    )
    scenario = send(client, "POST", "scenarios", 201, {"title": f"Навчальний прогін {suffix}"})
    version = send(client, "POST", f"scenarios/{scenario['id']}/versions", 201,
                   {"message": "Навчальне сповіщення. Підтвердьте отримання.",
                    "timeout_seconds": timeout_seconds})
    return {
        "operator_id": operator["id"], "scenario_version_id": version["id"],
        "node_ids": [node_a["id"], node_b["id"]],
    }


def run_demo(client, pause_seconds):
    data = prepare_run_data(client)
    run = send(client, "POST", "runs", 201, data)
    run_path = f"runs/{run['id']}"
    node_a, node_b = data["node_ids"]
    for node_id in data["node_ids"]:
        node_url = f"nodes/{node_id}"
        send(client, "POST", f"{node_url}/heartbeats", 201)
        send(client, "GET", f"{node_url}/status", 200)
        messages = send(client, "GET", f"{node_url}/messages", 200)
        assert any(message["run_id"] == run["id"] for message in messages)
        send(client, "POST", f"{run_path}/{node_url}/events", 201, payload("received"))
    send(client, "POST", f"{run_path}/nodes/{node_a}/events", 201, payload("confirmed"))
    before = send(client, "GET", run_path, 200)
    assert (before["received_count"], before["confirmed_count"]) == (2, 1)
    print("До відновлення обміну: отримали 2/2, підтвердив 1/2.", flush=True)
    buffered = payload("confirmed")
    print(f"Вузол B зберіг підтвердження локально. Симуляція паузи {pause_seconds:g} с.",
          flush=True)
    sleep(pause_seconds)
    send(client, "POST", f"nodes/{node_b}/heartbeats", 201)
    route = f"{run_path}/nodes/{node_b}/events"
    saved = send(client, "POST", route, 201, buffered)
    repeated = send(client, "POST", route, 200, buffered)
    after = send(client, "GET", run_path, 200)
    assert saved == repeated
    assert (after["received_count"], after["confirmed_count"]) == (2, 2)
    assert sum(len(item["events"]) for item in after["deliveries"]) == 4
    lag = (datetime.fromisoformat(saved["ingested_at"])
           - datetime.fromisoformat(saved["occurred_at"])).total_seconds()
    print("Після відновлення обміну: отримали 2/2, підтвердили 2/2.")
    print(f"Прогін {run['id']}; подій 4; затримка підтвердження вузла B {lag:.3f} с.")
    return {"before": before, "after": after, "repeated_event": repeated, "delay_seconds": lag}


def main():
    parser = argparse.ArgumentParser(description="Демонстрація обміну двох програмних вузлів.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--pause", type=float, default=8, help="Пауза перед підтвердженням вузла B.")
    parser.add_argument("--json", type=Path, help="Записати результат демонстрації у файл JSON.")
    args = parser.parse_args()
    if not 0 <= args.pause <= 120:
        parser.error("--pause: дозволено від 0 до 120 с")
    with httpx2.Client(base_url=f"{args.base_url.rstrip('/')}/api/v1/", timeout=10) as client:
        result = run_demo(client, args.pause)
    if args.json:
        args.json.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
