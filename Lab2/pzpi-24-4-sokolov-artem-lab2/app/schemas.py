from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

ShortName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
NodeCode = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
EventKind = Literal["received", "confirmed"]
Timeout = Annotated[int, Field(ge=1, le=86400)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Output(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class UserInput(Input):
    name: ShortName
    email: Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, max_length=254,
                                            pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")]


class UserRead(UserInput, Output):
    id: int


class NodeInput(Input):
    code: NodeCode
    name: ShortName
    heartbeat_interval_seconds: int = Field(default=10, ge=1, le=3600)


class NodeRead(NodeInput, Output):
    id: int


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
    operator_id: int = Field(gt=0)
    node_ids: tuple[Annotated[int, Field(gt=0)], Annotated[int, Field(gt=0)]]
    timeout_seconds: Timeout | None = None


class RunRead(Output):
    id: int
    scenario_version_id: int
    operator_id: int
    started_at: datetime
    deadline_at: datetime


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


class DeliveryRead(BaseModel):
    node_id: int
    node_code: str
    status: Literal["waiting", "received", "confirmed", "expired"]
    received: bool
    confirmed: bool
    received_latency_ms: int | None
    events: list[EventRead]


class RunDetail(RunRead):
    deliveries: list[DeliveryRead]
    received_count: int
    confirmed_count: int
    target_count: int
