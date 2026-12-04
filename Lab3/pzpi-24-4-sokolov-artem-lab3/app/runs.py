from datetime import timedelta

from fastapi import APIRouter, HTTPException, Response
from sqlalchemy import exists, func, select
from sqlalchemy.dialects.postgresql import insert

from app import models as m
from app import schemas as s
from app.audit import record_action
from app.business import anonymous_summary, clock, describe_run, finalize_run, run_data
from app.catalog import get_or_404
from app.security import Actor, Db, Device, Operator

router = APIRouter(tags=["Бізнес-логіка прогонів"])


@router.post("/runs", response_model=s.RunDetail, status_code=201)
def start_run(payload: s.RunInput, db: Db, actor: Operator) -> s.RunDetail:
    if len(set(payload.node_ids)) != 2:
        raise HTTPException(422, "Оберіть два різні вузли.")
    if payload.operator_id is not None and payload.operator_id != actor.id:
        raise HTTPException(403, "Прогін реєструється від імені поточного користувача.")
    version = get_or_404(db, m.ScenarioVersion, payload.scenario_version_id, lock_key=True)
    get_or_404(db, m.User, actor.id, lock_key=True)
    for node_id in sorted(payload.node_ids):
        get_or_404(db, m.Node, node_id, lock_key=True)

    now = clock(db)
    duration = payload.timeout_seconds or version.timeout_seconds
    run = m.Run(scenario_version_id=version.id, operator_id=actor.id,
                started_at=now, deadline_at=now + timedelta(seconds=duration))
    db.add(run)
    db.flush()
    db.add_all([m.Delivery(run_id=run.id, node_id=node_id) for node_id in payload.node_ids])
    record_action(db, actor, "run.start", "run", run.id,
                  scenario_version_id=version.id, timeout_seconds=duration)
    db.flush()
    report = describe_run(run, run_data(db, run.id))
    db.commit()
    return report


@router.get("/runs", response_model=list[s.RunRead])
def list_runs(db: Db, actor: Actor):
    overdue = db.scalars(select(m.Run).where(m.Run.finished_at.is_(None), m.Run.deadline_at <= func.clock_timestamp())
                         .order_by(m.Run.id).with_for_update()).all()
    if overdue:
        now = clock(db)
        for run in overdue:
            finalize_run(run, run_data(db, run.id), now)
        db.commit()
    return db.scalars(select(m.Run).order_by(m.Run.id.desc())).all()


def settled_detail(run_id: int, db: Db) -> s.RunDetail:
    run = get_or_404(db, m.Run, run_id, lock=True)
    rows = run_data(db, run_id)
    finalize_run(run, rows, clock(db))
    detail = describe_run(run, rows)
    db.commit()
    return detail


@router.get("/runs/{run_id}", response_model=s.RunDetail)
def get_run(run_id: int, db: Db, actor: Actor):
    return settled_detail(run_id, db)


@router.get("/runs/{run_id}/summary", response_model=s.RunSummary)
def get_summary(run_id: int, db: Db, actor: Actor):
    return anonymous_summary(settled_detail(run_id, db))


def find_delivery(db: Db, run_id: int, node_id: int) -> m.Delivery:
    delivery = db.get(m.Delivery, (run_id, node_id))
    if delivery is None:
        raise HTTPException(404, "Вузол не належить до цього прогону.")
    return delivery


@router.put("/runs/{run_id}/nodes/{node_id}/connection", response_model=s.ConnectionRead)
def set_connection(run_id: int, node_id: int, payload: s.ConnectionInput, db: Db, actor: Operator):
    get_or_404(db, m.Run, run_id, lock=True)
    delivery = find_delivery(db, run_id, node_id)
    if delivery.simulated_offline != payload.offline:
        delivery.simulated_offline = payload.offline
        record_action(db, actor, "run.connection.update", "run", run_id, node_id=node_id, offline=payload.offline)
    db.commit()
    return s.ConnectionRead(run_id=run_id, node_id=node_id, offline=payload.offline)


@router.get("/nodes/{node_id}/messages", response_model=list[s.Message])
def pending_messages(node_id: int, db: Db, node: Device):
    received = exists().where(
        m.DeliveryEvent.run_id == m.Delivery.run_id,
        m.DeliveryEvent.node_id == m.Delivery.node_id,
        m.DeliveryEvent.kind == "received",
    )
    results = db.execute(
        select(m.Run.id.label("run_id"), m.Delivery.node_id, m.ScenarioVersion.message, m.Run.deadline_at)
        .join(m.Delivery, m.Run.id == m.Delivery.run_id)
        .join(m.ScenarioVersion, m.ScenarioVersion.id == m.Run.scenario_version_id)
        .where(m.Delivery.node_id == node.id, m.Run.finished_at.is_(None),
               m.Run.deadline_at > func.clock_timestamp(), m.Delivery.simulated_offline.is_(False), ~received)
        .order_by(m.Run.id)
    ).mappings()
    return [s.Message.model_validate(item) for item in results]


@router.post(
    "/runs/{run_id}/nodes/{node_id}/events", response_model=s.EventRead, status_code=201,
    responses={200: {"model": s.EventRead, "description": "Повтор раніше прийнятої події"},
               404: {"description": "Запис доставки відсутній"},
               409: {"description": "Конфлікт ідентифікатора або типу події"},
               503: {"description": "Для вузла ввімкнено імітацію збою"}},
)
def ingest_event(run_id: int, node_id: int, payload: s.EventInput, response: Response, db: Db, node: Device):
    run = get_or_404(db, m.Run, run_id, lock=True)
    delivery = find_delivery(db, run_id, node.id)
    if delivery.simulated_offline:
        raise HTTPException(503, "Для цього вузла тимчасово ввімкнено імітацію збою.")

    now = clock(db)
    if run.finished_at is None and now >= run.deadline_at:
        finalize_run(run, run_data(db, run_id), now)
    statement = (
        insert(m.DeliveryEvent)
        .values(run_id=run_id, node_id=node.id, ingested_at=now,
                late=run.finished_at is not None, **payload.model_dump())
        .on_conflict_do_nothing()
        .returning(m.DeliveryEvent)
    )
    event = db.scalars(statement).one_or_none()
    if event is not None:
        if run.finished_at is None:
            finalize_run(run, run_data(db, run.id), now)
        db.commit()
        return event

    previous = db.scalar(select(m.DeliveryEvent)
                         .where(m.DeliveryEvent.node_id == node.id, m.DeliveryEvent.event_id == payload.event_id))
    if (
        previous is not None and previous.run_id == run_id
        and previous.kind == payload.kind and previous.occurred_at == payload.occurred_at
    ):
        response.status_code = 200
        db.commit()
        return previous
    raise HTTPException(409, "Ідентифікатор або етап доставки вже зареєстровано.")
