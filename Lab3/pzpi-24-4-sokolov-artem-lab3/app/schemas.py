from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_validator

ShortName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
NodeCode = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
EventKind = Literal["received", "confirmed"]
Timeout = Annotated[int, Field(ge=1, le=86400)]
Role = Literal["admin", "operator", "participant", "observer"]
Password = Annotated[str, StringConstraints(min_length=10, max_length=128, pattern=r"^[ -~]+$")]
FinishReason = Literal["criteria_met", "timeout"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Output(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class UserInput(Input):
    name: ShortName
    email: Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, max_length=254,
                                            pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")]

    @field_validator("email")
    @classmethod
    def validate_login(cls, value: str) -> str:
        if not value.isascii() or ":" in value:
            raise ValueError("Для входу потрібна адреса ASCII без двокрапки.")
        return value


class UserRead(UserInput, Output):
    id: int
    role: Role


class UserCreate(UserInput):
    role: Role = "observer"
    password: Password


class UserUpdate(UserInput):
    role: Role | None = None
    password: Password | None = None


class NodeInput(Input):
    code: NodeCode
    name: ShortName
    heartbeat_interval_seconds: int = Field(default=10, ge=1, le=3600)


class NodeRead(NodeInput, Output):
    id: int


class NodeSettings(Input):
    heartbeat_interval_seconds: int = Field(ge=1, le=3600)


class NodeKey(BaseModel):
    node_id: int
    key: str


class NodeStatus(BaseModel):
    node_id: int
    last_seen_at: datetime | None
    status: Literal["online", "offline", "unknown"]


class HeartbeatRead(Output):
    id: int
    node_id: int
    ingested_at: datetime


class ScenarioInput(Input):
    title: Title


class ScenarioRead(ScenarioInput, Output):
    id: int


class VersionInput(Input):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    timeout_seconds: Timeout = 180


class VersionRead(VersionInput, Output):
    id: int
    scenario_id: int
    version: int


class RunInput(Input):
    scenario_version_id: int = Field(gt=0)
    operator_id: int | None = Field(default=None, gt=0)
    node_ids: tuple[Annotated[int, Field(gt=0)], Annotated[int, Field(gt=0)]]
    timeout_seconds: Timeout | None = None


class RunRead(Output):
    id: int
    scenario_version_id: int
    operator_id: int
    started_at: datetime
    deadline_at: datetime
    finished_at: datetime | None
    finish_reason: FinishReason | None


class Message(BaseModel):
    run_id: int
    node_id: int
    message: str
    deadline_at: datetime


class EventInput(Input):
    event_id: UUID
    kind: EventKind
    occurred_at: AwareDatetime


class EventRead(EventInput, Output):
    id: int
    run_id: int
    node_id: int
    ingested_at: datetime
    late: bool


class DeliveryRead(BaseModel):
    node_id: int
    node_code: str
    status: Literal["waiting", "received", "confirmed", "expired", "unconfirmed"]
    received: bool
    confirmed: bool
    received_latency_ms: int | None
    simulated_offline: bool
    events: list[EventRead]


class RunDetail(RunRead):
    deliveries: list[DeliveryRead]
    received_count: int
    confirmed_count: int
    target_count: int
    received_percent: float
    confirmed_percent: float
    late_event_count: int


class RunSummary(BaseModel):
    finish_reason: FinishReason | None
    target_count: int
    received_count: int
    confirmed_count: int
    received_percent: float
    confirmed_percent: float
    late_event_count: int
    findings: list[str]


class ConnectionInput(Input):
    offline: bool


class ConnectionRead(ConnectionInput):
    run_id: int
    node_id: int


class AuditRead(Output):
    id: int
    actor_id: int
    actor_role: Role
    action: str
    target_type: str
    target_id: int
    details: dict
    created_at: datetime
