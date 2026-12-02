from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException, Response
from sqlalchemy import exists, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app import models as m
from app import schemas as s
from app.catalog import Db, get_or_404

router = APIRouter(tags=["Прогони та доставка"])


@router.post("/runs", response_model=s.RunDetail, status_code=201)
def start_run(payload: s.RunInput, db: Db) -> s.RunDetail:
    if len(set(payload.node_ids)) != 2:
        raise HTTPException(422, "Оберіть два різні вузли.")
    version = get_or_404(db, m.ScenarioVersion, payload.scenario_version_id, lock_key=True)
    get_or_404(db, m.User, payload.operator_id, lock_key=True)
    for node_id in sorted(payload.node_ids):
        get_or_404(db, m.Node, node_id, lock_key=True)

    now = datetime.now(timezone.utc)
    duration = payload.timeout_seconds or version.timeout_seconds
    run = m.Run(scenario_version_id=version.id, operator_id=payload.operator_id,
                started_at=now, deadline_at=now + timedelta(seconds=duration))
    db.add(run)
    db.flush()
    db.add_all([m.Delivery(run_id=run.id, node_id=node_id) for node_id in payload.node_ids])
    db.commit()
    return read_run(run, db)


@router.get("/runs", response_model=list[s.RunRead])
def list_runs(db: Db):
    return db.scalars(select(m.Run).order_by(m.Run.id.desc())).all()


@router.get("/runs/{run_id}", response_model=s.RunDetail)
def get_run(run_id: int, db: Db) -> s.RunDetail:
    return read_run(get_or_404(db, m.Run, run_id), db)


def read_run(run: m.Run, db: Session) -> s.RunDetail:
    node_rows = db.execute(
        select(m.Delivery.node_id, m.Node.code).join(m.Node, m.Node.id == m.Delivery.node_id)
        .where(m.Delivery.run_id == run.id).order_by(m.Node.code)
    ).all()
    events = db.scalars(
        select(m.DeliveryEvent).where(m.DeliveryEvent.run_id == run.id)
        .order_by(m.DeliveryEvent.ingested_at, m.DeliveryEvent.id)
    ).all()
    expired = datetime.now(timezone.utc) >= run.deadline_at
    deliveries = []
    for node_id, code in node_rows:
        node_events = [event for event in events if event.node_id == node_id]
        on_time = {event.kind: event for event in node_events if event.ingested_at <= run.deadline_at}
        received = on_time.get("received")
        confirmed = "confirmed" in on_time
        if confirmed:
            status = "confirmed"
        elif received:
            status = "received"
        else:
            status = "expired" if expired else "waiting"
        deliveries.append(s.DeliveryRead(
            node_id=node_id, node_code=code, status=status,
            received=received is not None, confirmed=confirmed,
            received_latency_ms=(
                round((received.ingested_at - run.started_at).total_seconds() * 1000)
                if received else None
            ),
            events=[s.EventRead.model_validate(event) for event in node_events],
        ))
    return s.RunDetail(
        **s.RunRead.model_validate(run).model_dump(),
        deliveries=deliveries, target_count=len(deliveries),
        received_count=sum(delivery.received for delivery in deliveries),
        confirmed_count=sum(delivery.confirmed for delivery in deliveries),
    )


@router.get("/nodes/{node_id}/messages", response_model=list[s.Message])
def pending_messages(node_id: int, db: Db):
    get_or_404(db, m.Node, node_id)
    received = exists().where(
        m.DeliveryEvent.run_id == m.Delivery.run_id,
        m.DeliveryEvent.node_id == m.Delivery.node_id,
        m.DeliveryEvent.kind == "received",
    )
    results = db.execute(
        select(m.Run.id.label("run_id"), m.Delivery.node_id,
               m.ScenarioVersion.message, m.Run.deadline_at)
        .join(m.Delivery, m.Delivery.run_id == m.Run.id)
        .join(m.ScenarioVersion, m.ScenarioVersion.id == m.Run.scenario_version_id)
        .where(m.Delivery.node_id == node_id, m.Run.deadline_at > datetime.now(timezone.utc),
               ~received)
        .order_by(m.Run.id)
    ).mappings()
    return [s.Message.model_validate(item) for item in results]


@router.post("/runs/{run_id}/nodes/{node_id}/events", response_model=s.EventRead, status_code=201,
             responses={200: {"model": s.EventRead, "description": "Повтор раніше прийнятої події"},
                        404: {"description": "Запис доставки відсутній"},
                        409: {"description": "Конфлікт ідентифікатора або типу події"}})
def ingest_event(
    run_id: int, node_id: int, payload: s.EventInput, response: Response, db: Db
):
    if db.get(m.Delivery, (run_id, node_id)) is None:
        raise HTTPException(404, "Вузол не належить до цього прогону.")

    statement = (
        insert(m.DeliveryEvent)
        .values(run_id=run_id, node_id=node_id, **payload.model_dump())
        .on_conflict_do_nothing()
        .returning(m.DeliveryEvent)
    )
    event = db.scalars(statement).one_or_none()
    if event is not None:
        db.commit()
        return event

    previous = db.scalar(select(m.DeliveryEvent).where(
        m.DeliveryEvent.node_id == node_id,
        m.DeliveryEvent.event_id == payload.event_id,
    ))
    if (
        previous is not None and previous.run_id == run_id
        and previous.kind == payload.kind and previous.occurred_at == payload.occurred_at
    ):
        response.status_code = 200
        return previous

    raise HTTPException(409, "Ідентифікатор або етап доставки вже зареєстровано.")
