from base64 import b64encode
from contextlib import asynccontextmanager
import csv
from io import BytesIO, StringIO
from os import environ
from pathlib import Path
from secrets import token_urlsafe
from threading import Lock
from time import monotonic
from typing import Annotated, Literal

from fastapi import Cookie, FastAPI, HTTPException, Response
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
import httpx2
from pydantic import BaseModel, Field, StringConstraints
import qrcode
from qrcode.image.pure import PyPNGImage

from panel import server as stand


WEB = Path(__file__).with_name("web")
LABEL = Literal["A", "B"]
TEXT = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
TRIAL_SECONDS = 120
MOBILE_SECONDS = 600
BINDING_COOKIE = "lab5_mobile"


@asynccontextmanager
async def lifecycle(_app):
    async with stand.app.router.lifespan_context(stand.app):
        yield


app = FastAPI(lifespan=lifecycle, docs_url=None, redoc_url=None, openapi_url=None)
pairing_guard = Lock()
catalog_guard = Lock()
claims = {}
sessions = {}


def api(method, path, **kwargs):
    return stand.api_call(stand.app, method, path, **kwargs)


def credentials(role):
    return (f"{role}@lab3.example", environ[f"LAB3_{role.upper()}_PASSWORD"])


def current_run():
    state = stand.app.state
    with state.guard:
        run_id = state.run_id
    if run_id is None:
        raise HTTPException(409, "Спочатку запустіть прогін.")
    return api("GET", f"/runs/{run_id}")


def active_delivery(run, node):
    if run["finished_at"] is not None:
        raise HTTPException(409, "Прогін завершено.")
    return next(delivery for delivery in run["deliveries"] if delivery["node_id"] == node.node_id)


def mobile_binding(key):
    with pairing_guard:
        binding = sessions.get(key)
    if binding is None or binding[2] <= monotonic():
        raise HTTPException(401, "Прив’язка відсутня або її строк минув.")
    run = current_run()
    if run["id"] != binding[0]:
        raise HTTPException(409, "Мобільна прив’язка стосується попереднього прогону.")
    return (run, binding[1])


@app.get("/")
def home():
    return RedirectResponse("/demo/")


@app.get("/demo/")
def index():
    return FileResponse(WEB / "index.html")


@app.get("/mobile/")
def mobile_page():
    return FileResponse(WEB / "mobile.html")


@app.get("/demo/api/status")
def status():
    nodes = stand.app.state.nodes
    try:
        response = stand.app.state.http.get("/health")
        running = True
        database = response.is_success and response.json().get("status") == "ok"
    except httpx2.RequestError:
        running = False
        database = False
    states = {label: node.snapshot() for label, node in nodes.items()}
    return {"database": database, "api": running, "nodes": {
        label: {"id": nodes[label].node_id, "online": state.get("reachable", False),
                "error": state.get("error")} for label, state in states.items()}}


@app.get("/demo/api/scenarios")
def scenarios():
    return [{"id": item["id"], "title": item["title"],
             "versions": api("GET", f'/scenarios/{item["id"]}/versions')}
            for item in api("GET", "/scenarios")]


class Scenario(BaseModel):
    title: TEXT = Field(max_length=120)
    message: TEXT = Field(max_length=2000)
    timeout_seconds: int = Field(ge=8, le=180)


@app.post("/demo/api/scenarios", status_code=201)
def add_version(payload: Scenario):
    auth = credentials("admin")
    with catalog_guard:
        item = next((item for item in api("GET", "/scenarios") if item["title"] == payload.title), None)
        if item is None:
            item = api("POST", "/scenarios", auth=auth, json={"title": payload.title})
        return api("POST", f'/scenarios/{item["id"]}/versions', auth=auth,
                   json=payload.model_dump(exclude={"title"}))


class Run(BaseModel):
    scenario_version_id: int = Field(gt=0)
    timeout_seconds: int = Field(ge=8, le=180)


@app.post("/demo/api/runs", status_code=201)
def start(payload: Run):
    state = stand.app.state
    with state.guard:
        if state.run_id is not None:
            live = api("GET", f"/runs/{state.run_id}")
            if live["finished_at"] is None:
                raise HTTPException(409, "Дочекайтеся завершення поточного прогону.")
        run = api("POST", "/runs", json={**payload.model_dump(),
                  "node_ids": [node.node_id for node in state.nodes.values()]})
        state.run_id = run["id"]
    return run


@app.get("/demo/api/runs")
def archive(reason: Literal["criteria_met", "timeout"] | None = None):
    runs = api("GET", "/runs")
    return [run for run in runs if reason is None or run["finish_reason"] == reason][:100]


@app.get("/demo/api/runs/{run_id}")
def details(run_id: int):
    return {"run": api("GET", f"/runs/{run_id}"), "summary": api("GET", f"/runs/{run_id}/summary")}


@app.get("/demo/api/runs/{run_id}/csv")
def export(run_id: int):
    run = api("GET", f"/runs/{run_id}")
    output = StringIO(newline="")
    writer = csv.writer(output, delimiter=";")
    writer.writerow(["Прогін", "Вузол", "Стан", "Подія", "UUID",
                     "Час на вузлі", "Час сервера", "Запізніла"])
    for delivery in run["deliveries"]:
        events = delivery["events"] or [{}]
        for event in events:
            writer.writerow([
                run["id"], delivery["node_code"], delivery["status"],
                event.get("kind", ""), event.get("event_id", ""),
                event.get("occurred_at", ""), event.get("ingested_at", ""),
                event.get("late", ""),
            ])
    return Response(
        output.getvalue().encode("utf-8-sig"), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="run-{run_id}.csv"'},
    )


class AdminCheck(BaseModel):
    role: Literal["admin", "operator"]
    label: LABEL
    seconds: int = Field(ge=1, le=60)


@app.post("/demo/api/admin/check")
def admin_check(payload: AdminCheck):
    worker = stand.app.state.nodes[payload.label]
    with catalog_guard:
        previous = worker.snapshot()["interval_seconds"]
        path = f"/nodes/{worker.node_id}/settings"
        auth = credentials(payload.role)
        data = api("PATCH", path, auth=auth, json={"heartbeat_interval_seconds": payload.seconds})
        try:
            worker.configure({"op": "interval", "seconds": payload.seconds})
        except (HTTPException, OSError, ValueError):
            api("PATCH", path, auth=auth, json={"heartbeat_interval_seconds": previous})
            raise
        return data


@app.get("/demo/api/admin/audit")
def audit():
    return api("GET", "/admin/audit", auth=credentials("admin"))[:10]


class Pairing(BaseModel):
    label: LABEL


@app.post("/demo/api/pairing", status_code=201)
def pair(payload: Pairing):
    run = current_run()
    node = stand.app.state.nodes[payload.label]
    active_delivery(run, node)
    ticket = token_urlsafe(24)
    now = monotonic()
    with pairing_guard:
        for store in (claims, sessions):
            for expired in [key for key, value in store.items() if value[2] <= now]:
                del store[expired]
        claims[ticket] = (run["id"], payload.label, now + TRIAL_SECONDS)
    path = f"/mobile/#{ticket}"
    qr = qrcode.make(f"http://127.0.0.1:{stand.PORT}{path}", image_factory=PyPNGImage, box_size=4)
    image = BytesIO()
    qr.save(image)
    return {"url": path, "qr": "data:image/png;base64," + b64encode(image.getvalue()).decode("ascii"),
            "expires_in": TRIAL_SECONDS}


class Claim(BaseModel):
    ticket: str = Field(min_length=30, max_length=48)


@app.post("/demo/api/mobile/claim")
def claim(payload: Claim, response: Response):
    run = current_run()
    now = monotonic()
    key = token_urlsafe(30)
    with pairing_guard:
        ticket = claims.pop(payload.ticket, None)
        if ticket is None or ticket[2] <= now or ticket[0] != run["id"] or run["finished_at"] is not None:
            raise HTTPException(404, "Код вичерпано, прострочено або прогін завершився.")
        sessions[key] = (ticket[0], ticket[1], now + MOBILE_SECONDS)
    response.set_cookie(BINDING_COOKIE, key, max_age=MOBILE_SECONDS, httponly=True, samesite="strict")
    return {"run_id": ticket[0], "label": ticket[1]}


@app.get("/demo/api/mobile/state")
def mobile_state(lab5_mobile: Annotated[str | None, Cookie()] = None):
    run, label = mobile_binding(lab5_mobile)
    worker = stand.app.state.nodes[label]
    snapshot = worker.snapshot()
    local = snapshot["runs"].get(str(run["id"]), {})
    delivery = next(item for item in run["deliveries"] if item["node_id"] == worker.node_id)
    return {"run_id": run["id"], "label": label, "status": delivery["status"],
            "can_confirm": run["finished_at"] is None and bool(local)
            and not local["confirmed_locally"]}


@app.post("/demo/api/mobile/confirm")
def mobile_confirm(lab5_mobile: Annotated[str | None, Cookie()] = None):
    run, label = mobile_binding(lab5_mobile)
    active_delivery(run, stand.app.state.nodes[label])
    return stand.operate_node(label, stand.Command(op="confirm", run_id=run["id"]))


app.mount("/demo/assets", StaticFiles(directory=WEB))
app.mount("/", stand.app)
