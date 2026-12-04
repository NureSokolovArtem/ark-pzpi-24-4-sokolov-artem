from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from psycopg.errors import ForeignKeyViolation, UniqueViolation
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import models as m
from app import schemas as s
from app.audit import record_action
from app.security import Actor, Admin, Db, Device, hash_password, issue_device_key

router = APIRouter(tags=["Адміністрування та довідники"])


def get_or_404(db: Session, model, record_id: int, *, lock_key: bool = False, lock: bool = False):
    lock_mode = {"read": True, "key_share": True} if lock_key else True if lock else None
    record = db.get(model, record_id, with_for_update=lock_mode)
    if record is None:
        raise HTTPException(404, "Запис не знайдено.")
    return record


def audited_change(db: Session, actor: m.User, action: str, target: str, record, **details):
    try:
        db.flush()
        record_action(db, actor, action, target, record.id, **details)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if isinstance(exc.orig, (ForeignKeyViolation, UniqueViolation)):
            raise HTTPException(409, "Запис дублюється або має залежні дані.") from exc
        raise
    return record


def apply_fields(record, values: dict) -> None:
    for field, value in values.items():
        setattr(record, field, value)


def protect_admin(db: Session, actor: m.User, user_id: int, new_role: str | None) -> None:
    db.execute(select(func.pg_advisory_xact_lock(305026)))
    current_role = db.scalar(select(m.User.role).where(m.User.id == actor.id))
    if current_role != "admin":
        raise HTTPException(403, "Поточний обліковий запис утратив права адміністратора.")
    if actor.id == user_id and new_role != "admin":
        raise HTTPException(409, "Адміністратор не може вилучити власний запис або змінити власну роль.")


@router.get("/auth/me", response_model=s.UserRead)
def identity(actor: Actor):
    return actor


@router.get("/admin/audit", response_model=list[s.AuditRead])
def list_audit(
    db: Db, actor: Admin, target_type: str | None = None, target_id: int | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    query = select(m.AuditEntry)
    if target_type is not None:
        query = query.where(m.AuditEntry.target_type == target_type)
    if target_id is not None:
        query = query.where(m.AuditEntry.target_id == target_id)
    return db.scalars(query.order_by(m.AuditEntry.id.desc()).limit(limit)).all()


@router.get("/users", response_model=list[s.UserRead])
def list_users(db: Db, actor: Admin):
    return db.scalars(select(m.User).order_by(m.User.id)).all()


@router.get("/users/{user_id}", response_model=s.UserRead)
def get_user(user_id: int, db: Db, actor: Admin):
    return get_or_404(db, m.User, user_id)


@router.post("/users", response_model=s.UserRead, status_code=201)
def create_user(payload: s.UserCreate, db: Db, actor: Admin):
    user = m.User(**payload.model_dump(exclude={"password"}), password_hash=hash_password(payload.password))
    db.add(user)
    return audited_change(db, actor, "user.create", "user", user, role=user.role)


@router.put("/users/{user_id}", response_model=s.UserRead)
def change_user(user_id: int, payload: s.UserUpdate, db: Db, actor: Admin):
    protect_admin(db, actor, user_id, payload.role or actor.role)
    user = get_or_404(db, m.User, user_id, lock=True)
    before = user.role
    apply_fields(user, payload.model_dump(exclude={"password"}, exclude_none=True))
    if payload.password is not None:
        user.password_hash = hash_password(payload.password)
    return audited_change(db, actor, "user.update", "user", user,
                          previous_role=before, role=user.role, password_changed=payload.password is not None)


@router.delete("/users/{user_id}", status_code=204)
def delete_user(user_id: int, db: Db, actor: Admin):
    protect_admin(db, actor, user_id, None)
    record = get_or_404(db, m.User, user_id, lock=True)
    db.delete(record)
    audited_change(db, actor, "user.delete", "user", record)


@router.get("/nodes", response_model=list[s.NodeRead])
def list_nodes(db: Db, actor: Actor):
    return db.scalars(select(m.Node).order_by(m.Node.id)).all()


@router.get("/nodes/{node_id}", response_model=s.NodeRead)
def get_node(node_id: int, db: Db, actor: Actor):
    return get_or_404(db, m.Node, node_id)


@router.post("/nodes", response_model=s.NodeRead, status_code=201)
def create_node(payload: s.NodeInput, db: Db, actor: Admin):
    node = m.Node(**payload.model_dump())
    db.add(node)
    return audited_change(db, actor, "node.create", "node", node, code=node.code)


@router.put("/nodes/{node_id}", response_model=s.NodeRead)
def change_node(node_id: int, payload: s.NodeInput, db: Db, actor: Admin):
    node = get_or_404(db, m.Node, node_id, lock=True)
    before = s.NodeRead.model_validate(node).model_dump(exclude={"id"})
    after = payload.model_dump()
    apply_fields(node, after)
    return audited_change(db, actor, "node.update", "node", node, before=before, after=after)


@router.patch("/nodes/{node_id}/settings", response_model=s.NodeRead)
def change_node_settings(node_id: int, payload: s.NodeSettings, db: Db, actor: Admin):
    node = get_or_404(db, m.Node, node_id, lock=True)
    previous = node.heartbeat_interval_seconds
    node.heartbeat_interval_seconds = payload.heartbeat_interval_seconds
    record_action(
        db, actor, "node.settings.update", "node", node.id,
        previous_interval_seconds=previous,
        interval_seconds=node.heartbeat_interval_seconds,
    )
    db.commit()
    return node


@router.post("/nodes/{node_id}/key", response_model=s.NodeKey, status_code=201)
def rotate_node_key(node_id: int, db: Db, actor: Admin):
    node = get_or_404(db, m.Node, node_id, lock=True)
    key = issue_device_key(node)
    audited_change(db, actor, "node.key.rotate", "node", node)
    return s.NodeKey(node_id=node.id, key=key)


@router.delete("/nodes/{node_id}", status_code=204)
def delete_node(node_id: int, db: Db, actor: Admin):
    node = get_or_404(db, m.Node, node_id, lock=True)
    db.delete(node)
    audited_change(db, actor, "node.delete", "node", node)


@router.post("/nodes/{node_id}/heartbeats", response_model=s.HeartbeatRead, status_code=201)
def register_heartbeat(node_id: int, db: Db, node: Device):
    heartbeat = m.Heartbeat(node_id=node.id)
    db.add(heartbeat)
    db.commit()
    return heartbeat


@router.get("/nodes/{node_id}/status", response_model=s.NodeStatus)
def node_status(node_id: int, db: Db, actor: Actor):
    node = get_or_404(db, m.Node, node_id)
    seen = db.scalar(select(func.max(m.Heartbeat.ingested_at)).where(m.Heartbeat.node_id == node_id))
    now = db.scalar(select(func.clock_timestamp()))
    threshold = now - timedelta(seconds=3 * node.heartbeat_interval_seconds)
    status = "unknown" if seen is None else "online" if seen > threshold else "offline"
    return s.NodeStatus(node_id=node_id, last_seen_at=seen, status=status)


@router.get("/scenarios", response_model=list[s.ScenarioRead])
def list_scenarios(db: Db, actor: Actor):
    return db.scalars(select(m.Scenario).order_by(m.Scenario.id)).all()


@router.get("/scenarios/{scenario_id}", response_model=s.ScenarioRead)
def get_scenario(scenario_id: int, db: Db, actor: Actor):
    return get_or_404(db, m.Scenario, scenario_id)


@router.post("/scenarios", response_model=s.ScenarioRead, status_code=201)
def create_scenario(payload: s.ScenarioInput, db: Db, actor: Admin):
    scenario = m.Scenario(**payload.model_dump())
    db.add(scenario)
    return audited_change(db, actor, "scenario.create", "scenario", scenario)


@router.put("/scenarios/{scenario_id}", response_model=s.ScenarioRead)
def change_scenario(scenario_id: int, payload: s.ScenarioInput, db: Db, actor: Admin):
    scenario = get_or_404(db, m.Scenario, scenario_id, lock=True)
    apply_fields(scenario, payload.model_dump())
    return audited_change(db, actor, "scenario.update", "scenario", scenario)


@router.delete("/scenarios/{scenario_id}", status_code=204)
def delete_scenario(scenario_id: int, db: Db, actor: Admin):
    scenario = get_or_404(db, m.Scenario, scenario_id, lock=True)
    db.delete(scenario)
    audited_change(db, actor, "scenario.delete", "scenario", scenario)


@router.get("/scenarios/{scenario_id}/versions", response_model=list[s.VersionRead])
def list_versions(scenario_id: int, db: Db, actor: Actor):
    get_or_404(db, m.Scenario, scenario_id)
    return db.scalars(select(m.ScenarioVersion).where(m.ScenarioVersion.scenario_id == scenario_id)
                      .order_by(m.ScenarioVersion.version)).all()


@router.post("/scenarios/{scenario_id}/versions", response_model=s.VersionRead, status_code=201)
def create_version(scenario_id: int, payload: s.VersionInput, db: Db, actor: Admin):
    scenario = get_or_404(db, m.Scenario, scenario_id, lock=True)
    last = db.scalar(select(func.max(m.ScenarioVersion.version))
                     .where(m.ScenarioVersion.scenario_id == scenario_id))
    version = m.ScenarioVersion(scenario_id=scenario_id, version=(last or 0) + 1, **payload.model_dump())
    db.add(version)
    audited_change(db, actor, "scenario.version.create", "scenario", scenario, version=version.version)
    return version
