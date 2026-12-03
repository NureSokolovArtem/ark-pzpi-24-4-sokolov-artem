from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from psycopg.errors import ForeignKeyViolation, UniqueViolation
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models as m
from app import schemas as s
from app.db import get_session

Db = Annotated[Session, Depends(get_session)]
router = APIRouter(tags=["Довідники та вузли"])


def get_or_404(db: Session, model, record_id: int, *, lock_key: bool = False):
    lock = {"read": True, "key_share": True} if lock_key else None
    record = db.get(model, record_id, with_for_update=lock)
    if record is None:
        raise HTTPException(404, "Запис не знайдено.")
    return record


def commit(db: Session):
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if isinstance(exc.orig, (ForeignKeyViolation, UniqueViolation)):
            raise HTTPException(409, "Запис дублюється або має залежні дані.") from exc
        raise


def update(record, payload, db: Session):
    for field, value in payload.model_dump().items():
        setattr(record, field, value)
    commit(db)
    return record


@router.get("/users", response_model=list[s.UserRead])
def list_users(db: Db):
    return db.scalars(select(m.User).order_by(m.User.id)).all()


@router.get("/users/{user_id}", response_model=s.UserRead)
def get_user(user_id: int, db: Db):
    return get_or_404(db, m.User, user_id)


@router.post("/users", response_model=s.UserRead, status_code=201)
def create_user(payload: s.UserInput, db: Db):
    user = m.User(**payload.model_dump())
    db.add(user)
    commit(db)
    return user


@router.put("/users/{user_id}", response_model=s.UserRead)
def change_user(user_id: int, payload: s.UserInput, db: Db):
    return update(get_or_404(db, m.User, user_id), payload, db)


@router.delete("/users/{user_id}", status_code=204)
def delete_user(user_id: int, db: Db):
    db.delete(get_or_404(db, m.User, user_id))
    commit(db)


@router.get("/nodes", response_model=list[s.NodeRead])
def list_nodes(db: Db):
    return db.scalars(select(m.Node).order_by(m.Node.id)).all()


@router.get("/nodes/{node_id}", response_model=s.NodeRead)
def get_node(node_id: int, db: Db):
    return get_or_404(db, m.Node, node_id)


@router.post("/nodes", response_model=s.NodeRead, status_code=201)
def create_node(payload: s.NodeInput, db: Db):
    node = m.Node(**payload.model_dump())
    db.add(node)
    commit(db)
    return node


@router.put("/nodes/{node_id}", response_model=s.NodeRead)
def change_node(node_id: int, payload: s.NodeInput, db: Db):
    return update(get_or_404(db, m.Node, node_id), payload, db)


@router.delete("/nodes/{node_id}", status_code=204)
def delete_node(node_id: int, db: Db):
    db.delete(get_or_404(db, m.Node, node_id))
    commit(db)


@router.post("/nodes/{node_id}/heartbeats", response_model=s.HeartbeatRead, status_code=201)
def register_heartbeat(node_id: int, db: Db):
    get_or_404(db, m.Node, node_id)
    heartbeat = m.Heartbeat(node_id=node_id)
    db.add(heartbeat)
    commit(db)
    return heartbeat


@router.get("/nodes/{node_id}/status", response_model=s.NodeStatus)
def node_status(node_id: int, db: Db):
    node = get_or_404(db, m.Node, node_id)
    seen = db.scalar(select(func.max(m.Heartbeat.ingested_at)).where(m.Heartbeat.node_id == node_id))
    threshold = datetime.now(timezone.utc) - timedelta(seconds=3 * node.heartbeat_interval_seconds)
    status = "unknown" if seen is None else "online" if seen > threshold else "offline"
    return s.NodeStatus(node_id=node_id, last_seen_at=seen, status=status)


@router.get("/scenarios", response_model=list[s.ScenarioRead])
def list_scenarios(db: Db):
    return db.scalars(select(m.Scenario).order_by(m.Scenario.id)).all()


@router.get("/scenarios/{scenario_id}", response_model=s.ScenarioRead)
def get_scenario(scenario_id: int, db: Db):
    return get_or_404(db, m.Scenario, scenario_id)


@router.post("/scenarios", response_model=s.ScenarioRead, status_code=201)
def create_scenario(payload: s.ScenarioInput, db: Db):
    scenario = m.Scenario(**payload.model_dump())
    db.add(scenario)
    commit(db)
    return scenario


@router.put("/scenarios/{scenario_id}", response_model=s.ScenarioRead)
def change_scenario(scenario_id: int, payload: s.ScenarioInput, db: Db):
    return update(get_or_404(db, m.Scenario, scenario_id), payload, db)


@router.delete("/scenarios/{scenario_id}", status_code=204)
def delete_scenario(scenario_id: int, db: Db):
    db.delete(get_or_404(db, m.Scenario, scenario_id))
    commit(db)


@router.get("/scenarios/{scenario_id}/versions", response_model=list[s.VersionRead])
def list_versions(scenario_id: int, db: Db):
    get_or_404(db, m.Scenario, scenario_id)
    return db.scalars(select(m.ScenarioVersion).where(m.ScenarioVersion.scenario_id == scenario_id)
                      .order_by(m.ScenarioVersion.version)).all()


@router.post("/scenarios/{scenario_id}/versions", response_model=s.VersionRead, status_code=201)
def create_version(scenario_id: int, payload: s.VersionInput, db: Db):
    scenario = db.scalar(select(m.Scenario).where(m.Scenario.id == scenario_id).with_for_update())
    if scenario is None:
        raise HTTPException(404, "Сценарій не знайдено.")

    last = db.scalar(select(func.max(m.ScenarioVersion.version))
                     .where(m.ScenarioVersion.scenario_id == scenario_id))
    version = m.ScenarioVersion(scenario_id=scenario_id, version=(last or 0) + 1,
                                **payload.model_dump())
    db.add(version)
    commit(db)
    return version
