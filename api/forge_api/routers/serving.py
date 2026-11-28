"""The serving switch: the console's Start/Stop for the GPU model server. The worker reads it."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Run, RunKind, RunStatus, ServingNode, User
from ..security import current_user, require_full_key

router = APIRouter(prefix="/v1", tags=["serving"])
NODE = "default"
STALE = 60


class ServingIn(BaseModel):
    base_model: str | None = None


def _node(db: Session) -> ServingNode:
    n = db.get(ServingNode, NODE)
    if n is None:
        n = ServingNode(id=NODE, base_model="Qwen/Qwen3-0.6B", healthy=False, desired=False)
        db.add(n)
        db.commit()
    return n


def _status(db: Session, n: ServingNode) -> dict:
    age = (datetime.now(UTC) - n.heartbeat_at).total_seconds() if n.heartbeat_at else None
    live = bool(n.healthy and age is not None and age < STALE)
    busy = db.scalar(
        select(Run).where(
            Run.status.in_([RunStatus.provisioning, RunStatus.running]),
            Run.kind.in_([RunKind.sft, RunKind.grpo, RunKind.eval, RunKind.promote]),
        )
    )
    if live:
        state = "serving"
    elif n.desired and busy is not None:
        state = "paused"
    elif n.desired:
        state = "starting"
    else:
        state = "off"
    return {
        "state": state,
        "desired": n.desired,
        "base_model": n.base_model,
        "healthy": live,
        "heartbeat_seconds_ago": round(age, 1) if age is not None else None,
        "message": n.message,
        "machine": n.machine,
        "gpu_busy_with": {"id": str(busy.id), "kind": busy.kind.value} if busy else None,
    }


@router.get("/serving")
def status(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """serving | starting | paused (the GPU is busy with a job) | off."""
    from ..models import Project, Run
    from .deps import can_see

    out = _status(db, _node(db))
    busy = out.get("gpu_busy_with")
    if busy:  # whose job it is stays private unless you can see that project
        run = db.get(Run, uuid.UUID(busy["id"]))
        if run is None or not can_see(user, db.get(Project, run.project_id)):
            out["gpu_busy_with"] = {"id": None, "kind": "another job"}
    return out


@router.post("/serving/start")
def start(body: ServingIn | None = None, user: User = Depends(require_full_key), db: Session = Depends(get_db)) -> dict:
    """Ask the worker to keep the model server running. It pauses for jobs that need the GPU and resumes after."""
    from .. import credits

    ok, why = credits.can_use(db, user)
    if not ok:
        raise HTTPException(402, why)
    n = _node(db)
    if not n.desired or n.started_by is None:
        n.started_by = user.id  # whoever turns it on pays for its uptime
    n.desired = True
    if body and body.base_model:
        n.base_model = body.base_model
    n.message = "start requested"
    db.commit()
    return _status(db, n)


@router.post("/serving/stop")
def stop(user: User = Depends(require_full_key), db: Session = Depends(get_db)) -> dict:
    n = _node(db)
    n.desired = False
    n.started_by = None
    n.message = "stop requested"
    db.commit()
    return _status(db, n)
