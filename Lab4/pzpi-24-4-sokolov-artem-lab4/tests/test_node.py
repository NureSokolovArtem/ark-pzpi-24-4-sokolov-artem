import json
from os import environ
from pathlib import Path
import subprocess
from uuid import uuid4

import pytest


@pytest.fixture
def node(tmp_path):
    binary = Path(environ.get("LAB4_NODE_EXE", ".runtime/lab4-node.exe")).resolve()
    if not binary.is_file():
        pytest.fail("Build lab4-node.exe or set LAB4_NODE_EXE.")
    file = tmp_path / "A.json"

    def run(requests):
        encoded = "".join(json.dumps(line) + "\n" for line in requests)
        result = subprocess.run(
            [str(binary), str(file), "1", "8002"], env={**environ, "LAB4_DEVICE_KEY": "1.fixture"},
            input=encoded, capture_output=True, text=True, encoding="utf-8", check=True, timeout=10,
        )
        return [json.loads(line) for line in result.stdout.splitlines()]
    return run, file


def test_window_keeps_latest_five_temperature_samples(node):
    run, _ = node
    results = run([{"op": "sample", "temperature": n} for n in [20, 21, 22, 23, 24, 25]])
    assert results[-1]["state"]["samples"] == [21, 22, 23, 24, 25]
    assert results[-1]["state"]["average"] == 23
    assert run([{"op": "sample", "temperature": 140}])[0]["ok"] is False


def test_interval_persists_and_restores_after_restart(node):
    run, _ = node
    assert run([{"op": "interval", "seconds": 8}])[0]["state"]["interval_seconds"] == 8
    assert run([{"op": "state"}])[0]["state"]["interval_seconds"] == 8
    assert run([{"op": "reset_interval"}])[0]["state"]["interval_seconds"] == 4


def test_full_queue_keeps_pending_records_and_counts_loss_once(node):
    run, file = node
    state = run([{"op": "state"}])[0]["state"]
    keys = ("node_id", "interval_seconds", "queue", "runs", "samples", "log", "loss_count", "last_ack")
    state = {key: state[key] for key in keys}
    state["runs"]["90"] = {"message": "Test", "confirmed_locally": False}
    for i in range(1, 9):
        state["queue"].append({
            "run_id": i, "payload": {"event_id": str(uuid4()), "kind": "received", "occurred_at": "2026-12-04T16:00:00Z"},
            "attempts": 0, "next_ms": 0, "blocked": False,
        })
    file.write_text(json.dumps(state), encoding="utf-8")
    results = run([{"op": "link", "enabled": False}, {"op": "confirm", "run_id": 90},
                   {"op": "confirm", "run_id": 90}])
    assert results[1]["result"]["action"] == "overflow"
    assert results[2]["result"]["action"] == "already_confirmed"
    assert results[2]["state"]["queue"] == state["queue"]
    assert results[2]["state"]["loss_count"] == 1
    assert run([{"op": "state"}])[0]["state"]["loss_count"] == 1
