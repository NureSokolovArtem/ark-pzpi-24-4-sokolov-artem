from collections import defaultdict
from datetime import datetime

from sqlalchemy import func, select

from app import models as m
from app import schemas as s
from app.security import Db


def clock(db: Db) -> datetime:
    return db.scalar(select(func.clock_timestamp()))


def run_data(db: Db, run_id: int):
    destinations = db.execute(
        select(m.Delivery, m.Node.code).join(m.Node, m.Node.id == m.Delivery.node_id)
        .where(m.Delivery.run_id == run_id).order_by(m.Delivery.node_id)
    ).all()
    by_node = defaultdict(list)
    for event in db.scalars(select(m.DeliveryEvent).where(m.DeliveryEvent.run_id == run_id)
                            .order_by(m.DeliveryEvent.ingested_at, m.DeliveryEvent.id)):
        by_node[event.node_id].append(event)
    return [(delivery, code, by_node[delivery.node_id]) for delivery, code in destinations]


def accepted_events(events, cutoff: datetime) -> dict[str, m.DeliveryEvent]:
    return {event.kind: event for event in events if not event.late and event.ingested_at <= cutoff}


def finalize_run(run: m.Run, rows, now: datetime) -> None:
    if run.finished_at is not None:
        return
    accepted = [accepted_events(events, run.deadline_at) for _, _, events in rows]
    required = {"received", "confirmed"}
    if len(accepted) == 2 and all(required <= stages.keys() for stages in accepted):
        run.finished_at = max(
            event.ingested_at for stages in accepted for event in stages.values()
        )
        run.finish_reason = "criteria_met"
    elif now >= run.deadline_at:
        run.finished_at = run.deadline_at
        run.finish_reason = "timeout"


def describe_delivery(run: m.Run, delivery: m.Delivery, code: str, events) -> s.DeliveryRead:
    effective = accepted_events(events, run.finished_at or run.deadline_at)
    received = effective.get("received")
    confirmed = "confirmed" in effective
    if received and confirmed:
        status = "confirmed"
    elif run.finished_at is not None:
        status = "unconfirmed" if received else "expired"
    else:
        status = "received" if received else "waiting"

    return s.DeliveryRead(
        node_id=delivery.node_id, node_code=code, status=status,
        received=received is not None, confirmed=confirmed,
        received_latency_ms=(
            round((received.ingested_at - run.started_at).total_seconds() * 1000) if received else None
        ),
        simulated_offline=delivery.simulated_offline,
        events=[s.EventRead.model_validate(event) for event in events],
    )


def describe_run(run: m.Run, rows) -> s.RunDetail:
    deliveries = [describe_delivery(run, *row) for row in rows]
    target_count = len(deliveries)
    received_count = sum(delivery.received for delivery in deliveries)
    confirmed_count = sum(delivery.confirmed for delivery in deliveries)
    late_events = sum(event.late for item in deliveries for event in item.events)
    percent_per_node = 100 / target_count if target_count else 0
    return s.RunDetail(
        **s.RunRead.model_validate(run).model_dump(),
        deliveries=deliveries, target_count=target_count,
        received_count=received_count, confirmed_count=confirmed_count,
        received_percent=round(percent_per_node * received_count, 2),
        confirmed_percent=round(percent_per_node * confirmed_count, 2),
        late_event_count=late_events,
    )


def anonymous_summary(detail: s.RunDetail) -> s.RunSummary:
    findings = []
    if detail.finish_reason == "timeout":
        findings.append("Сплив строк приймання подій.")
    if detail.received_count < detail.target_count:
        findings.append(f"Отримання зараховано на {detail.received_count} з {detail.target_count} вузлів.")
    if detail.confirmed_count < detail.target_count:
        findings.append(f"Підтвердження зараховано на {detail.confirmed_count} з {detail.target_count} вузлів.")
    if detail.late_event_count:
        findings.append(f"Запізнілих подій у журналі: {detail.late_event_count}.")
    if not findings:
        findings.append("Усі цільові вузли виконали критерій прогону.")
    return s.RunSummary(
        **detail.model_dump(include=set(s.RunSummary.model_fields) - {"findings"}), findings=findings
    )
