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


TYPICAL_START = 120  # seconds, until the first start has been measured
STOP_SECONDS = 30  # the worker checks the switch every few seconds, then unloads the model


def _phase(n: ServingNode, busy: Run | None) -> str:
    """Where a start is: waiting for a GPU (a job is using it, or no machine answers), preparing, loading."""
    msg = (n.message or "").lower()
    if busy is not None:
        return "waiting_gpu"
    if msg.startswith("waiting for a gpu"):
        return "waiting_gpu"
    if msg.startswith("preparing"):
        return "preparing"
    if msg.startswith(("loading", "starting")):
        return "loading"
    return "requested"


def _status(db: Session, n: ServingNode) -> dict:
    from ..queue import typical_seconds
    from ..settings import get_settings

    now = datetime.now(UTC)
    age = (now - n.heartbeat_at).total_seconds() if n.heartbeat_at else None
    live = bool(n.healthy and age is not None and age < STALE)
    busy = db.scalar(
        select(Run).where(
            Run.status.in_([RunStatus.provisioning, RunStatus.running]),
            Run.kind.in_([RunKind.sft, RunKind.grpo, RunKind.eval, RunKind.promote]),
        )
    )
    since = (now - n.changed_at).total_seconds() if n.changed_at else None
    typical = round(n.start_seconds) if n.start_seconds else TYPICAL_START
    busy_left = None
    if busy is not None:
        ran = (now - (busy.started_at or busy.created_at)).total_seconds()
        busy_left = max(30, round(typical_seconds(db).get(busy.kind, 300) - ran))
    if live and n.desired:
        state = "serving"
    elif live:
        state = "stopping"  # switched off; the worker hasn't unloaded the model yet
    elif n.desired:  # includes waiting for a job to finish with the GPU (phase waiting_gpu)
        state = "starting"
    else:
        state = "off"
    eta = None
    if state == "starting":
        eta = max(15, typical - round(since or 0)) + (busy_left or 0)
    elif state == "stopping":
        eta = max(5, STOP_SECONDS - round(since or 0))
    return {
        "state": state,
        "phase": _phase(n, busy) if state == "starting" else None,
        "desired": n.desired,
        "base_model": n.base_model,
        "healthy": live,
        "heartbeat_seconds_ago": round(age, 1) if age is not None else None,
        "message": n.message,
        "machine": n.machine,
        "changed_at": n.changed_at,
        "seconds_since_change": round(since) if since is not None else None,
        "typical_start_seconds": typical,
        "stop_seconds": STOP_SECONDS,
        "eta_seconds": eta,
        "busy_seconds_left": busy_left,
        "price_per_hour_usd": get_settings().credit_serving_hour_usd if get_settings().credits_enabled else None,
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
    if not n.desired:
        n.changed_at = datetime.now(UTC)
    n.desired = True
    if body and body.base_model:
        n.base_model = body.base_model
    n.message = "start requested"
    db.commit()
    return _status(db, n)


@router.post("/serving/stop")
def stop(user: User = Depends(require_full_key), db: Session = Depends(get_db)) -> dict:
    n = _node(db)
    if n.desired:
        n.changed_at = datetime.now(UTC)
    n.desired = False
    n.started_by = None
    n.message = "stop requested"
    db.commit()
    return _status(db, n)
