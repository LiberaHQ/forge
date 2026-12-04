"""Request and response shapes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .models import DatasetKind, DatasetStatus, RunKind, RunStatus

NAME = r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,99}$"


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class MeOut(Out):
    user_id: uuid.UUID
    email: str
    org_id: uuid.UUID
    org_name: str


class ProjectIn(BaseModel):
    name: str = Field(pattern=NAME)


class ProjectOut(Out):
    id: uuid.UUID
    name: str
    created_at: datetime


class SecretIn(BaseModel):
    value: str = Field(min_length=1, max_length=10_000)


class SecretOut(Out):
    """Values never leave the API; only names and dates."""

    key: str
    created_at: datetime
    updated_at: datetime


class DatasetIn(BaseModel):
    name: str = Field(pattern=NAME)
    kind: DatasetKind


class DatasetOut(Out):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    kind: DatasetKind
    status: DatasetStatus
    row_count: int | None
    r2_key: str | None
    error: str | None
    created_at: datetime


class RunIn(BaseModel):
    kind: RunKind
    spec: dict[str, Any]
    cost_estimate_usd: float | None = None
    tags: list[str] | None = None


class RunOut(Out):
    id: uuid.UUID
    project_id: uuid.UUID
    kind: RunKind
    spec: dict[str, Any]
    status: RunStatus
    cost_estimate_usd: float | None
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    result: dict[str, Any] | None = None
    tags: list[str] | None = None


class RunStatusIn(BaseModel):
    status: RunStatus
    error: str | None = None


class CheckpointIn(BaseModel):
    step: int = Field(ge=0)
    r2_prefix: str
    metrics: dict[str, Any] = {}


class CheckpointOut(Out):
    id: uuid.UUID
    run_id: uuid.UUID
    step: int
    r2_prefix: str
    metrics: dict[str, Any]
    promoted: bool
    promotion_status: str = "none"
    promotion_error: str | None = None
    created_at: datetime


class EventIn(BaseModel):
    level: str = Field(default="info", pattern=r"^(debug|info|warning|error)$")
    message: str = Field(max_length=20_000)


class EventOut(Out):
    id: int
    time: datetime
    level: str
    message: str


class LinkOut(BaseModel):
    url: str
    method: str
    expires_in: int
