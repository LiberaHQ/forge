"""The serving switch: the console's Start/Stop for the GPU model server. The worker reads it."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Run, RunStatus, ServingNode, User
from ..security import current_user, require_full_key

router = APIRouter(prefix="/v1", tags=["serving"])
NODE = "default"
STALE = 60


class ServingIn(BaseModel):
    base_model: str | None = None


def _node(db: Session, user: User | None = None) -> ServingNode:
    """The model server this person's workspace uses: its own rented GPU's, or the shared one."""
    from ..serving_switch import node, node_for_org

    n = node_for_org(db, user.org_id) if user is not None else node(db)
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


def _status(db: Session, n: ServingNode, user: User) -> dict:
    """The serving state as this person's workspace sees it: their own switch, the shared model server."""
    from ..models import Deployment, DeploymentStatus, Project
    from ..queue import typical_seconds
    from ..serving_switch import switch
    from ..settings import get_settings

    now = datetime.now(UTC)
    sw = switch(db, user.org_id)
    on = bool(sw and sw.desired)
    age = (now - n.heartbeat_at).total_seconds() if n.heartbeat_at else None
    live = bool(n.healthy and age is not None and age < STALE)
    from ..models import MachineStatus

    # a job matters only if it's on the machine serving was given (the pool moves serving to a free one)
    ms = db.get(MachineStatus, n.machine) if n.machine else None
    busy = db.get(Run, ms.busy_run_id) if ms is not None and ms.busy_run_id else None
    if busy is not None and busy.status not in (RunStatus.provisioning, RunStatus.running):
        busy = None
    since = (now - sw.changed_at).total_seconds() if sw and sw.changed_at else None
    typical = round(n.start_seconds) if n.start_seconds else TYPICAL_START
    busy_left = None
    if busy is not None:
        ran = (now - (busy.started_at or busy.created_at)).total_seconds()
        busy_left = max(30, round(typical_seconds(db).get(busy.kind, 300) - ran))

    # the server may already be up for other workspaces: then only this workspace's models still have to load.
    # Only this workspace's own deployments count, and only while none of them is serving yet: a new model added
    # later shows as provisioning on its own card, it doesn't make serving look like it's starting again.
    def mine(status: DeploymentStatus) -> bool:
        return (
            db.scalar(
                select(Deployment.id)
                .join(Project, Project.id == Deployment.project_id)
                .where(Project.org_id == user.org_id, Deployment.status == status)
                .limit(1)
            )
            is not None
        )

    loading_mine = live and on and mine(DeploymentStatus.provisioning) and not mine(DeploymentStatus.ready)
    if on and live and not loading_mine:
        state = "serving"
    elif on:
        state = "starting"
    else:
        state = "off"  # switching off is immediate for your workspace: the gateway stops answering at once
    phase = None
    eta = None
    if state == "starting":
        phase = "loading" if live else _phase(n, busy)
        left = 30 if live else max(15, typical - round(since or 0))
        eta = left + ((busy_left or 0) if phase == "waiting_gpu" else 0)
    return {
        "state": state,
        "phase": phase,
        "desired": on,
        "base_model": n.base_model,
        "healthy": live,
        "shared": live and not on and n.id == "default",  # the GPU is serving other workspaces right now
        "own_gpu": n.id != "default",  # served from this workspace's rented GPU
        "heartbeat_seconds_ago": round(age, 1) if age is not None else None,
        "message": n.message if on else None,
        "machine": n.machine if on else None,
        "changed_at": sw.changed_at if sw else None,
        "seconds_since_change": round(since) if since is not None else None,
        "typical_start_seconds": typical,
        "stop_seconds": STOP_SECONDS,
        "eta_seconds": eta,
        "busy_seconds_left": busy_left,
        # serving on your own rented GPU is included in the GPU's price
        "price_per_hour_usd": get_settings().credit_serving_hour_usd
        if get_settings().credits_enabled and n.id == "default"
        else None,
        "gpu_busy_with": {"id": str(busy.id), "kind": busy.kind.value} if busy else None,
    }


@router.get("/serving")
def status(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """serving | starting | paused (the GPU is busy with a job) | off."""
    from ..models import Project, Run
    from .deps import can_see

    out = _status(db, _node(db, user), user)
    busy = out.get("gpu_busy_with")
    if busy:  # whose job it is stays private unless you can see that project
        run = db.get(Run, uuid.UUID(busy["id"]))
        if run is None or not can_see(user, db.get(Project, run.project_id)):
            out["gpu_busy_with"] = {"id": None, "kind": "another job"}
    return out


@router.post("/serving/start")
def start(body: ServingIn | None = None, user: User = Depends(require_full_key), db: Session = Depends(get_db)) -> dict:
    """Serve this workspace's deployments. The model server starts if nobody else's is running; it pauses for jobs
    that need the GPU and resumes after. Only this workspace is switched on, and pays for its serving time."""
    from .. import credits
    from ..serving_switch import orgs_on, set_on

    ok, why = credits.can_use(db, user)
    if not ok:
        raise HTTPException(402, why)
    n = _node(db, user)
    if body and body.base_model and body.base_model != n.base_model:
        if orgs_on(db, n.id) - {user.org_id}:
            raise HTTPException(
                409,
                f"the GPU pool is serving {n.base_model} for other workspaces right now; deploy on that base model, "
                "or switch base models when nobody else is serving",
            )
        n.base_model = body.base_model
    set_on(db, user.org_id, user.id, True)
    db.commit()
    return _status(db, n, user)


@router.post("/serving/stop")
def stop(user: User = Depends(require_full_key), db: Session = Depends(get_db)) -> dict:
    """Stop serving this workspace's deployments. The model server itself stops once no workspace needs it."""
    from ..serving_switch import set_on

    n = _node(db, user)
    set_on(db, user.org_id, None, False)
    db.commit()
    return _status(db, n, user)
