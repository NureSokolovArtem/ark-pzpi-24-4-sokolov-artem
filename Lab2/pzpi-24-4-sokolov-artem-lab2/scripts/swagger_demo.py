"""Prepare demo data and JSON bodies for manual requests in Swagger UI."""

import argparse
import json
import subprocess

import httpx2

from demo import payload, prepare_run_data


def copy_body(body):
    text = json.dumps(body, indent=2)
    subprocess.run(["clip.exe"], input=text.encode("ascii"), check=True)
    print(text)
    print("JSON скопійовано.", flush=True)


def wait_for_run(client, data):
    while True:
        input()
        response = client.get("runs")
        response.raise_for_status()
        run = next((item for item in response.json()
                    if item["scenario_version_id"] == data["scenario_version_id"]
                    and item["operator_id"] == data["operator_id"]), None)
        if run:
            return run["id"]
        print("Стан: очікування запуску прогону.")
        copy_body(data)


def guide(client):
    data = prepare_run_data(client, timeout_seconds=600)
    node_a, node_b = data["node_ids"]
    print(f"Вузол A: node_id = {node_a}. Вузол B: node_id = {node_b}.")
    print("1. Створення прогону")
    copy_body(data)
    run_id = wait_for_run(client, data)
    print(f"run_id = {run_id}")
    for label, node_id, kind in (
        ("2. Вузол A отримав повідомлення", node_a, "received"),
        ("3. Вузол B отримав повідомлення", node_b, "received"),
        ("4. Вузол A підтвердив отримання", node_a, "confirmed"),
        ("5. Вузол B підтвердив отримання", node_b, "confirmed"),
    ):
        print(f"\n{label} | node_id = {node_id}", flush=True)
        input()
        copy_body(payload(kind))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    try:
        with httpx2.Client(base_url=f"{args.base_url.rstrip('/')}/api/v1/", timeout=10) as client:
            guide(client)
    except (EOFError, KeyboardInterrupt):
        raise SystemExit("Показ завершено.") from None
    except (httpx2.HTTPError, RuntimeError, OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"Помилка підготовки запитів: {error}") from None


if __name__ == "__main__":
    main()
