from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import TERMINAL, TRANSITIONS, Checkpoint, Run, RunEvent, RunKind, RunStatus, User
from ..schemas import CheckpointIn, CheckpointOut, EventIn, EventOut, RunIn, RunOut, RunStatusIn
from ..security import current_user
from .deps import project_for, run_for

router = APIRouter(prefix="/v1", tags=["runs"])


@router.post("/projects/{project_id}/runs", response_model=RunOut, status_code=201)
def create_run(project_id: uuid.UUID, body: RunIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project_for(db, user, project_id)
    if body.kind in (RunKind.sft, RunKind.grpo) and not body.spec.get("model"):
        raise HTTPException(422, "spec.model is required for training runs")
    run = Run(project_id=project_id, kind=body.kind, spec=body.spec, cost_estimate_usd=body.cost_estimate_usd)
    db.add(run)
    db.flush()
    db.add(RunEvent(run_id=run.id, message=f"{body.kind.value} run queued"))
    db.commit()
    db.refresh(run)
    return run


@router.get("/projects/{project_id}/runs", response_model=list[RunOut])
def list_runs(
    project_id: uuid.UUID,
    status: RunStatus | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    project_for(db, user, project_id)
    q = select(Run).where(Run.project_id == project_id)
    if status:
        q = q.where(Run.status == status)
    return db.scalars(q.order_by(Run.created_at.desc())).all()


@router.get("/runs/{run_id}", response_model=RunOut)
def get_run(run_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return run_for(db, user, run_id)


def _move(db: Session, run: Run, new: RunStatus, error: str | None = None) -> Run:
    if new not in TRANSITIONS.get(run.status, set()):
        raise HTTPException(409, f"cannot move run from {run.status.value} to {new.value}")
    now = datetime.now(UTC)
    if new == RunStatus.running and run.started_at is None:
        run.started_at = now
    if new in TERMINAL:
        run.finished_at = now
    run.status = new
    run.error = error or run.error
    db.add(
        RunEvent(
            run_id=run.id,
            level="error" if new == RunStatus.failed else "info",
            message=f"status -> {new.value}" + (f": {error}" if error else ""),
        )
    )
    db.commit()
    db.refresh(run)
    return run


@router.post("/runs/{run_id}/status", response_model=RunOut)
def set_status(run_id: uuid.UUID, body: RunStatusIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Used by the worker and trainer to report progress."""
    return _move(db, run_for(db, user, run_id), body.status, body.error)


@router.post("/runs/{run_id}/cancel", response_model=RunOut)
def cancel_run(run_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _move(db, run_for(db, user, run_id), RunStatus.cancelled)


@router.post("/runs/{run_id}/checkpoints", response_model=CheckpointOut, status_code=201)
def add_checkpoint(
    run_id: uuid.UUID, body: CheckpointIn, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    run_for(db, user, run_id)
    c = Checkpoint(run_id=run_id, step=body.step, r2_prefix=body.r2_prefix, metrics=body.metrics)
    db.add(c)
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(409, f"checkpoint for step {body.step} already exists") from e
    db.refresh(c)
    return c


@router.get("/runs/{run_id}/checkpoints", response_model=list[CheckpointOut])
def list_checkpoints(run_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    run_for(db, user, run_id)
    return db.scalars(select(Checkpoint).where(Checkpoint.run_id == run_id).order_by(Checkpoint.step)).all()


@router.post("/runs/{run_id}/events", response_model=EventOut, status_code=201)
def add_event(run_id: uuid.UUID, body: EventIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    run_for(db, user, run_id)
    e = RunEvent(run_id=run_id, level=body.level, message=body.message)
    db.add(e)
    db.commit()
    db.refresh(e)
    return e


@router.get("/runs/{run_id}/events", response_model=list[EventOut])
def list_events(
    run_id: uuid.UUID,
    after_id: int = 0,
    limit: int = 500,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """after_id lets a client poll for only the new events."""
    run_for(db, user, run_id)
    q = (
        select(RunEvent)
        .where(RunEvent.run_id == run_id, RunEvent.id > after_id)
        .order_by(RunEvent.id)
        .limit(min(limit, 1000))
    )
    return db.scalars(q).all()
