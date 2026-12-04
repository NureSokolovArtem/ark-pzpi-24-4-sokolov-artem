from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        sa.CheckConstraint("role IN ('admin', 'operator', 'participant', 'observer')", name="ck_user_role"),
    )

    id: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(sa.String(100))
    email: Mapped[str] = mapped_column(sa.String(254), unique=True)
    role: Mapped[str] = mapped_column(sa.String(16), server_default="observer")
    password_hash: Mapped[str | None] = mapped_column(sa.String(96))


class Node(Base):
    __tablename__ = "nodes"
    __table_args__ = (
        sa.CheckConstraint("heartbeat_interval_seconds BETWEEN 1 AND 3600", name="ck_node_interval"),
    )

    id: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(), primary_key=True)
    code: Mapped[str] = mapped_column(sa.String(32), unique=True)
    name: Mapped[str] = mapped_column(sa.String(100))
    heartbeat_interval_seconds: Mapped[int] = mapped_column(server_default="10")
    key_hash: Mapped[str | None] = mapped_column(sa.String(64))


class Scenario(Base):
    __tablename__ = "scenarios"

    id: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(), primary_key=True)
    title: Mapped[str] = mapped_column(sa.String(120), unique=True)


class ScenarioVersion(Base):
    __tablename__ = "scenario_versions"
    __table_args__ = (
        sa.UniqueConstraint("scenario_id", "version", name="uq_scenario_version"),
        sa.CheckConstraint("version >= 1", name="ck_scenario_version"),
        sa.CheckConstraint("timeout_seconds BETWEEN 1 AND 86400", name="ck_version_timeout"),
    )

    id: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(), primary_key=True)
    scenario_id: Mapped[int] = mapped_column(
        sa.ForeignKey("scenarios.id", ondelete="CASCADE")
    )
    version: Mapped[int]
    message: Mapped[str] = mapped_column(sa.Text)
    timeout_seconds: Mapped[int]


class Run(Base):
    __tablename__ = "runs"
    __table_args__ = (
        sa.CheckConstraint("deadline_at > started_at", name="ck_run_deadline"),
        sa.CheckConstraint(
            "(finished_at IS NULL AND finish_reason IS NULL) OR "
            "(finished_at BETWEEN started_at AND deadline_at AND "
            "finish_reason IS NOT NULL AND finish_reason IN ('criteria_met', 'timeout'))",
            name="ck_run_finish",
        ),
    )

    id: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(), primary_key=True)
    scenario_version_id: Mapped[int] = mapped_column(
        sa.ForeignKey("scenario_versions.id"), index=True
    )
    operator_id: Mapped[int] = mapped_column(sa.ForeignKey("users.id"), index=True)
    started_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    deadline_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True))
    finish_reason: Mapped[str | None] = mapped_column(sa.String(16))


class Delivery(Base):
    __tablename__ = "deliveries"

    run_id: Mapped[int] = mapped_column(sa.ForeignKey("runs.id"), primary_key=True)
    node_id: Mapped[int] = mapped_column(sa.ForeignKey("nodes.id"), primary_key=True, index=True)
    simulated_offline: Mapped[bool] = mapped_column(server_default=sa.false())


class DeliveryEvent(Base):
    __tablename__ = "delivery_events"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["run_id", "node_id"], ["deliveries.run_id", "deliveries.node_id"],
            name="fk_event_delivery",
        ),
        sa.UniqueConstraint("node_id", "event_id", name="uq_node_event_id"),
        sa.UniqueConstraint("run_id", "node_id", "kind", name="uq_delivery_event_kind"),
        sa.CheckConstraint("kind IN ('received', 'confirmed')", name="ck_event_kind"),
    )

    id: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(), primary_key=True)
    run_id: Mapped[int] = mapped_column(sa.BigInteger)
    node_id: Mapped[int] = mapped_column(sa.BigInteger)
    event_id: Mapped[UUID] = mapped_column(sa.Uuid)
    kind: Mapped[str] = mapped_column(sa.String(12))
    occurred_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    ingested_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.clock_timestamp()
    )
    late: Mapped[bool] = mapped_column(server_default=sa.false())


class Heartbeat(Base):
    __tablename__ = "heartbeats"
    __table_args__ = (sa.Index("ix_heartbeat_node_time", "node_id", "ingested_at"),)

    id: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(), primary_key=True)
    node_id: Mapped[int] = mapped_column(sa.ForeignKey("nodes.id", ondelete="CASCADE"))
    ingested_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.clock_timestamp()
    )


class AuditEntry(Base):
    __tablename__ = "audit_entries"
    __table_args__ = (sa.Index("ix_audit_target", "target_type", "target_id", "id"),)

    id: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(), primary_key=True)
    actor_id: Mapped[int] = mapped_column(sa.BigInteger)
    actor_role: Mapped[str] = mapped_column(sa.String(16))
    action: Mapped[str] = mapped_column(sa.String(40))
    target_type: Mapped[str] = mapped_column(sa.String(20))
    target_id: Mapped[int] = mapped_column(sa.BigInteger)
    details: Mapped[dict] = mapped_column(sa.JSON)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.clock_timestamp()
    )
