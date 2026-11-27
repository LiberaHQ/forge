from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Checkpoint, Dataset, EvalScore, Run, RunEvent, RunKind, RunStatus, User
from ..schemas import CheckpointIn, CheckpointOut, EventIn, EventOut, RunIn, RunOut, RunStatusIn
from ..security import current_user
from ..services import transition
from .deps import project_for, run_for

router = APIRouter(prefix="/v1", tags=["runs"])


@router.post("/projects/{project_id}/runs", response_model=RunOut, status_code=201)
def create_run(project_id: uuid.UUID, body: RunIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project_for(db, user, project_id)
    if body.kind == RunKind.distill:
        t = body.spec.get("teacher") or {}
        if not (body.spec.get("model") and body.spec.get("dataset") and t.get("base_url") and t.get("model")):
            raise HTTPException(422, "distill spec needs model, dataset and teacher {base_url, model}")
    if body.kind in (RunKind.sft, RunKind.grpo) and not body.spec.get("model"):
        raise HTTPException(422, "spec.model is required for training runs")
    if body.kind == RunKind.eval:
        check_eval_spec(db, user, project_id, body.spec)
    if body.kind == RunKind.grade:
        src = body.spec.get("source_run")
        if not (src and body.spec.get("grader") and body.spec.get("bundle")):
            raise HTTPException(422, "grade spec needs source_run, grader and bundle")
        try:
            source = run_for(db, user, uuid.UUID(str(src)))
        except ValueError as e:
            raise HTTPException(422, "source_run is not a run id") from e
        if source.kind not in (RunKind.eval, RunKind.grade) or source.status != RunStatus.succeeded:
            raise HTTPException(422, "regrade needs a finished eval run")
    if body.kind == RunKind.promote:
        raise HTTPException(422, "promote checkpoints with POST /v1/checkpoints/{id}/promote")
    if body.kind == RunKind.grpo:
        missing = [k for k in ("env", "grader", "bundle", "dataset") if not body.spec.get(k)]
        if missing:
            raise HTTPException(422, f"GRPO spec needs: {', '.join(missing)} (your grader is the reward)")
    run = Run(project_id=project_id, kind=body.kind, spec=body.spec, cost_estimate_usd=body.cost_estimate_usd)
    db.add(run)
    db.flush()
    db.add(RunEvent(run_id=run.id, message=f"{body.kind.value} run queued"))
    db.commit()
    db.refresh(run)
    return run


def check_eval_spec(db: Session, user: User, project_id: uuid.UUID, spec: dict) -> None:
    """Fills spec.model from the checkpoint's run when only a checkpoint is given."""
    missing = [k for k in ("agent", "env", "grader", "dataset", "bundle") if not spec.get(k)]
    if missing:
        raise HTTPException(422, f"eval spec needs: {', '.join(missing)}")
    if not db.scalar(select(Dataset).where(Dataset.project_id == project_id, Dataset.name == spec["dataset"])):
        raise HTTPException(422, f"dataset '{spec['dataset']}' not found in this project")
    if spec.get("checkpoint_id"):
        try:
            ck = db.get(Checkpoint, uuid.UUID(str(spec["checkpoint_id"])))
        except ValueError:
            ck = None
        if ck is None:
            raise HTTPException(422, "checkpoint not found")
        source = run_for(db, user, ck.run_id)
        if not ck.r2_prefix.startswith("runs/"):
            raise HTTPException(422, "that checkpoint is still on the GPU machine; evaluate the run's final checkpoint")
        spec.setdefault("model", source.spec.get("model"))
    if not spec.get("model"):
        raise HTTPException(422, "give spec.model (a base model) or spec.checkpoint_id")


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


@router.post("/runs/{run_id}/status", response_model=RunOut)
def set_status(run_id: uuid.UUID, body: RunStatusIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Used by the worker and trainer to report progress."""
    return transition(db, run_for(db, user, run_id), body.status, body.error)


@router.post("/runs/{run_id}/cancel", response_model=RunOut)
def cancel_run(run_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return transition(db, run_for(db, user, run_id), RunStatus.cancelled)


@router.post("/runs/{run_id}/resume", response_model=RunOut, status_code=201)
def resume_eval(run_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Rerun only the tasks of an eval that failed or errored, as a child eval."""
    src = run_for(db, user, run_id)
    if src.kind != RunKind.eval or src.status not in (RunStatus.succeeded, RunStatus.failed, RunStatus.cancelled):
        raise HTTPException(409, "only a finished eval can be resumed")
    done = {s.task_id for s in db.scalars(select(EvalScore).where(EvalScore.run_id == run_id)) if not s.error}
    redo = [s.task_id for s in db.scalars(select(EvalScore).where(EvalScore.run_id == run_id)) if s.error]
    spec = {k: v for k, v in src.spec.items() if k not in ("task_ids", "from_run")}
    if redo:
        spec["task_ids"] = redo
    elif done:
        raise HTTPException(409, "nothing to resume: every task finished without errors")
    else:
        spec["skip_task_ids"] = []  # the eval never wrote scores: run everything again
    spec["from_run"] = str(src.id)
    child = Run(project_id=src.project_id, kind=RunKind.eval, spec=spec)
    db.add(child)
    db.flush()
    db.add(RunEvent(run_id=child.id, message=f"resuming {len(redo) or 'all'} task(s) of eval {str(src.id)[:8]}"))
    db.commit()
    db.refresh(child)
    return child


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
