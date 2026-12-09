from contextlib import asynccontextmanager
import json
from os import environ
from pathlib import Path
from subprocess import CREATE_NO_WINDOW, PIPE, Popen, TimeoutExpired
from threading import Event, Lock, Thread
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
import httpx2
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.audit import record_action
from app.db import engine
from app.main import app as server_api
from app.models import Node, Scenario, ScenarioVersion, User
from app.security import issue_device_key
from scripts.bootstrap_demo import bootstrap_demo

WEB_ROOT = Path(__file__).with_name("web")
RUNTIME = Path(environ["LAB4_RUNTIME"])
PORT = int(environ["LAB4_PORT"])


def sync_interval(node_id, interval):
    with Session(engine()) as db, db.begin():
        node = db.get(Node, node_id, with_for_update=True)
        previous = node.heartbeat_interval_seconds
        if previous != interval:
            admin = db.scalar(select(User).where(User.email == "admin@lab3.example"))
            node.heartbeat_interval_seconds = interval
            record_action(db, admin, "node.settings.update", "node", node_id,
                          previous_interval_seconds=previous, interval_seconds=interval)


class Worker:
    def __init__(self, label, node_id, key):
        self.label = label
        self.node_id = node_id
        self._key = key
        self._lock = Lock()
        self._process = None
        self._state = {}
        self._error = None

    def _start(self):
        cwd = RUNTIME / "state"
        cwd.mkdir(exist_ok=True)
        with (cwd / f"{self.label}.log").open("ab") as log:
            self._process = Popen(
                [str(RUNTIME / "lab4-node.exe"), f"{self.label}.json", str(self.node_id), str(PORT)],
                stdin=PIPE, stdout=PIPE, stderr=log, cwd=cwd,
                text=True, encoding="utf-8", env={**environ, "LAB4_DEVICE_KEY": self._key},
                creationflags=CREATE_NO_WINDOW,
            )

    def _call(self, request):
        process = self._process
        if process is None or process.poll() is not None:
            raise HTTPException(503, "Віртуальний вузол зупинено.")
        process.stdin.write(json.dumps(request) + "\n")
        process.stdin.flush()
        answer = process.stdout.readline()
        if not answer:
            raise HTTPException(503, "Вузол не повернув відповідь.")
        result = json.loads(answer)
        if not result["ok"]:
            raise HTTPException(409, result["error"])
        self._state = result["state"]
        self._error = None
        return result["result"]

    def call(self, request):
        with self._lock:
            return self._call(request)

    def configure(self, request):
        with self._lock:
            previous = self._state["interval_seconds"]
            result = self._call(request)
            try:
                sync_interval(self.node_id, result["interval_seconds"])
            except SQLAlchemyError as exc:
                self._call({"op": "interval", "seconds": previous})
                raise HTTPException(503, "Сервер не зберіг інтервал. Попереднє значення відновлено.") from exc
            return result

    def _stop(self):
        if self._process is None:
            return
        self._process.stdin.close()
        try:
            self._process.wait(timeout=3)
        except TimeoutExpired:
            self._process.terminate()
            self._process.wait(timeout=3)
        self._process.stdout.close()
        self._process = None

    def restart(self):
        with self._lock:
            was_enabled = self._state.get("link_enabled", True)
            self._stop()
            self._start()
            if not was_enabled:
                self._call({"op": "link", "enabled": False})
            self._call({"op": "state"})
            return {"interval_seconds": self._state["interval_seconds"],
                    "queued": len(self._state["queue"])}

    def close(self):
        with self._lock:
            self._stop()

    def snapshot(self):
        with self._lock:
            return {**self._state, "error": self._error}

    def poll(self, stop):
        while not stop.is_set():
            try:
                self.call({"op": "tick"})
            except (OSError, ValueError, HTTPException) as exc:
                with self._lock:
                    self._error = exc.detail if isinstance(exc, HTTPException) else str(exc)
            stop.wait(0.4)


def prepare_nodes():
    bootstrap_demo()
    nodes = {}
    with Session(engine(), expire_on_commit=False) as db, db.begin():
        db.execute(select(func.pg_advisory_xact_lock(405026)))
        for label in ("A", "B"):
            code = f"LAB4-{label}"
            record = db.scalar(select(Node).where(Node.code == code))
            if record is None:
                record = Node(code=code, name=f"Віртуальний вузол {label}")
                db.add(record)
                db.flush()
            nodes[label] = Worker(label, record.id, issue_device_key(record))
        title = "ЛР № 4. Навчальний прогін"
        scenario = db.scalar(select(Scenario).where(Scenario.title == title))
        if scenario is None:
            scenario = Scenario(title=title)
            db.add(scenario)
            db.flush()
            version = ScenarioVersion(scenario_id=scenario.id, version=1,
                                      message="Навчальне сповіщення. Підтвердьте отримання.",
                                      timeout_seconds=90)
            db.add(version)
            db.flush()
        else:
            version = db.scalar(select(ScenarioVersion).where(ScenarioVersion.scenario_id == scenario.id)
                                .order_by(ScenarioVersion.version.desc()).limit(1))
        return nodes, version.id


def api_call(stand, method, path, **kwargs):
    try:
        response = stand.state.http.request(method, "/api/v1" + path, **kwargs)
        response.raise_for_status()
    except httpx2.HTTPStatusError as exc:
        raise HTTPException(exc.response.status_code, exc.response.json().get("detail")) from exc
    except httpx2.RequestError as exc:
        raise HTTPException(503, "REST API тимчасово недоступний.") from exc
    return response.json()


@asynccontextmanager
async def lifecycle(stand):
    nodes, version_id = prepare_nodes()
    stop = Event()
    stand.state.nodes = nodes
    stand.state.version_id = version_id
    stand.state.guard = Lock()
    stand.state.run_id = None
    stand.state.http = httpx2.Client(base_url=f"http://127.0.0.1:{PORT}", timeout=6,
                                    auth=("operator@lab3.example", environ["LAB3_OPERATOR_PASSWORD"]))
    threads = []
    try:
        for worker in nodes.values():
            settings = worker.restart()
            sync_interval(worker.node_id, settings["interval_seconds"])
            thread = Thread(target=worker.poll, args=(stop,), name=f"node-{worker.label}", daemon=True)
            thread.start()
            threads.append(thread)
        yield
    finally:
        stop.set()
        for thread in threads:
            thread.join()
        for worker in nodes.values():
            worker.close()
        stand.state.http.close()


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    timeout_seconds: int = Field(ge=8, le=180)


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: Literal["confirm", "sample", "interval", "reset_interval", "link", "restart", "replay"]
    run_id: int | None = Field(default=None, gt=0)
    temperature: float | None = Field(default=None, ge=-40, le=125, allow_inf_nan=False)
    seconds: int | None = Field(default=None, ge=1, le=60)
    enabled: bool | None = None


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifecycle)


@app.get("/")
def home():
    return RedirectResponse("/stand/")


@app.get("/stand/")
def index():
    return FileResponse(WEB_ROOT / "index.html")


@app.get("/stand/api/state")
def state():
    with app.state.guard:
        run_id = app.state.run_id
    report = api_call(app, "GET", f"/runs/{run_id}") if run_id is not None else None
    return {"nodes": {label: worker.snapshot() for label, worker in app.state.nodes.items()}, "run": report}


@app.post("/stand/api/runs", status_code=201)
def new_run(request: RunRequest):
    with app.state.guard:
        if app.state.run_id is not None:
            active = api_call(app, "GET", f"/runs/{app.state.run_id}")
            if active["finished_at"] is None:
                raise HTTPException(409, "Дочекайтеся завершення поточного прогону.")
        result = api_call(app, "POST", "/runs", json={
            "scenario_version_id": app.state.version_id,
            "node_ids": [worker.node_id for worker in app.state.nodes.values()],
            "timeout_seconds": request.timeout_seconds,
        })
        app.state.run_id = result["id"]
        return result


@app.post("/stand/api/nodes/{label}")
def operate_node(label: Literal["A", "B"], command: Command):
    required = {"confirm": "run_id", "sample": "temperature", "interval": "seconds", "link": "enabled"}
    if command.op in required and getattr(command, required[command.op]) is None:
        raise HTTPException(422, "Укажіть значення для обраної дії.")
    node = app.state.nodes[label]
    if command.op == "restart":
        return node.restart()
    request = command.model_dump(exclude_none=True)
    if command.op in {"interval", "reset_interval"}:
        return node.configure(request)
    return node.call(request)


app.mount("/stand/assets", StaticFiles(directory=WEB_ROOT))
app.mount("/", server_api)
