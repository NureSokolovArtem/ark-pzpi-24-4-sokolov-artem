import argparse
import json
from pathlib import Path
from time import monotonic, sleep

from dotenv import dotenv_values
import httpx2


def ready(client, predicate, deadline=12):
    until = monotonic() + deadline
    while monotonic() < until:
        state = client.get("/stand/api/state").raise_for_status().json()
        if predicate(state):
            return state
        sleep(0.25)
    raise AssertionError(f"Timed out waiting for state: {state}")


def operate(client, node, op, **params):
    return client.post(f"/stand/api/nodes/{node}", json={"op": op, **params}).raise_for_status().json()


def start(client, seconds):
    return client.post("/stand/api/runs", json={"timeout_seconds": seconds}).raise_for_status().json()


def received(state, run):
    return state["run"]["id"] == run and state["run"]["received_count"] == 2


def exercise(base, runtime):
    auth_env = dotenv_values(runtime / "backend.env")
    with (
        httpx2.Client(base_url=base, timeout=8) as client,
        httpx2.Client(base_url=base, timeout=8,
                      auth=("operator@lab3.example", auth_env["LAB3_OPERATOR_PASSWORD"])) as operator,
    ):
        ready(client, lambda s: all(node["reachable"] for node in s["nodes"].values()))
        for reading in (20, 21, 22, 23, 24, 25):
            operate(client, "A", "sample", temperature=reading)
        state = ready(client, lambda s: s["nodes"]["A"]["average"] == 23)
        assert state["nodes"]["A"]["samples"] == [21, 22, 23, 24, 25]
        operate(client, "B", "interval", seconds=8)
        device_id = state["nodes"]["B"]["node_id"]
        endpoint = f"/api/v1/nodes/{device_id}"
        assert operator.get(endpoint).raise_for_status().json()["heartbeat_interval_seconds"] == 8
        restored = operate(client, "B", "restart")
        assert restored["interval_seconds"] == 8
        reset = operate(client, "B", "reset_interval")
        assert reset["interval_seconds"] == 4
        assert operator.get(endpoint).raise_for_status().json()["heartbeat_interval_seconds"] == 4

        success_id = start(client, 40)["id"]
        ready(client, lambda s: received(s, success_id))
        for label in ("A", "B"):
            operate(client, label, "confirm", run_id=success_id)
        success = ready(client, lambda s: s["run"]["finish_reason"] == "criteria_met")["run"]
        assert success["received_count"] == success["confirmed_count"] == 2

        run_id = start(client, 15)["id"]
        ready(client, lambda s: received(s, run_id))
        operate(client, "B", "link", enabled=False)
        operate(client, "B", "confirm", run_id=run_id)
        operate(client, "A", "confirm", run_id=run_id)
        queued = ready(client, lambda s: len(s["nodes"]["B"]["queue"]) == 1)
        original = queued["nodes"]["B"]["queue"][0]["payload"]
        reboot = operate(client, "B", "restart")
        assert reboot == {"interval_seconds": 4, "queued": 1}
        offline = ready(client, lambda s: not s["nodes"]["B"]["link_enabled"])
        assert offline["nodes"]["B"]["queue"][0]["payload"] == original

        before = ready(client, lambda s: s["run"]["finish_reason"] == "timeout", deadline=20)["run"]
        operate(client, "B", "link", enabled=True)
        after = ready(client, lambda s: s["run"]["late_event_count"] == 1)
        assert not after["nodes"]["B"]["queue"]
        assert after["run"]["finished_at"] == before["finished_at"]
        assert after["run"]["received_count"] == 2 and after["run"]["confirmed_count"] == 1
        ack = after["nodes"]["B"]["last_ack"]
        assert ack["late"] and ack["http"] == 201 and ack["payload"] == original
        replay = operate(client, "B", "replay")
        assert replay["status"] == 200 and replay["server_id"] == ack["server_id"]
        assert replay["event_id"] == original["event_id"] and replay["same_server_id"]
        final = ready(client, lambda s: not s["nodes"]["B"]["queue"])
        assert sum(len(d["events"]) for d in final["run"]["deliveries"]) == 4

        retry_run = start(client, 40)["id"]
        statuses = ready(client, lambda s: received(s, retry_run))
        node_id = statuses["nodes"]["B"]["node_id"]
        path = f"/api/v1/runs/{retry_run}/nodes/{node_id}/connection"
        operator.put(path, json={"offline": True}).raise_for_status()
        operate(client, "B", "confirm", run_id=retry_run)
        waiting = ready(client, lambda s: s["nodes"]["B"]["queue"] and
                        s["nodes"]["B"]["queue"][0]["attempts"] >= 2)
        retry_event = waiting["nodes"]["B"]["queue"][0]["payload"]
        delays = [entry["data"]["delay"] for entry in waiting["nodes"]["B"]["log"]
                  if entry["type"] == "retry" and entry["data"]["run_id"] == retry_run]
        assert delays[:2] == [1, 2]
        operator.put(path, json={"offline": False}).raise_for_status()
        operate(client, "A", "confirm", run_id=retry_run)
        retry_done = ready(client, lambda s: s["run"]["finish_reason"] == "criteria_met")["nodes"]["B"]["last_ack"]
        assert retry_done["payload"] == retry_event
        return {
            "sample_window": [21, 22, 23, 24, 25], "average": state["nodes"]["A"]["average"],
            "saved_seconds": restored["interval_seconds"], "restored_seconds": reset["interval_seconds"],
            "success": success, "timeout": final["run"], "replay": replay,
            "late_ack": ack, "queue_after_restart": reboot["queued"],
            "retry_delays": delays[:2], "retry_run": retry_run,
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8002")
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    results = exercise(args.url, args.runtime)
    if args.output:
        args.output.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("Перевірено: температура, налаштування, два вузли, черга після перезапуску, таймаут, повтор і паузи.")
