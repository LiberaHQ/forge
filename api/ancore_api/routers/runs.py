from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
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


def too_expensive(db: Session, user: User, project_id: uuid.UUID, kind: RunKind, spec: dict) -> str | None:
    """Refuse a run whose estimate clearly exceeds the balance (ANCORE_CREDIT_BLOCK_FACTOR of it already does)."""
    from .. import credits
    from ..estimate import estimate
    from ..settings import get_settings

    if not credits.charges(user) or kind.value not in credits.kinds():
        return None
    est = estimate(db, project_id, kind, spec)
    if est is None:
        return None
    have = credits.balance(db, user.id) / 100
    if est["credit_usd"] * get_settings().credit_block_factor > have:
        size = f"{est['steps']} steps, " if est.get("steps") else ""
        smaller = " or make the run smaller (max_steps)" if est.get("steps") else ""
        return (
            f"this run is estimated at ${est['credit_usd']:.2f} of credit ({size}about "
            f"{max(1, est['seconds'] // 60)} min) and you have ${have:.2f}; add credit{smaller}"
        )
    return None


class EstimateIn(BaseModel):
    kind: RunKind
    spec: dict


@router.post("/projects/{project_id}/runs/estimate")
def estimate_run(
    project_id: uuid.UUID, body: EstimateIn, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> dict:
    """What a run would probably cost, without queuing it."""
    from .. import credits
    from ..estimate import estimate

    project_for(db, user, project_id)
    spec = dict(body.spec)
    if body.kind in TRAINING_KINDS:
        check_training_spec(db, user, project_id, spec)
    est = estimate(db, project_id, body.kind, spec)
    charged = credits.charges(user) and body.kind.value in credits.kinds()
    return {
        "estimate": est,
        "charged": charged,
        "balance_usd": credits.balance(db, user.id) / 100,
        "blocked": too_expensive(db, user, project_id, body.kind, spec),
    }


@router.post("/projects/{project_id}/runs", response_model=RunOut, status_code=201)
def create_run(project_id: uuid.UUID, body: RunIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project_for(db, user, project_id)
    use_code_version(db, project_id, body.spec)  # bundle "version:latest" (console forms) -> the pushed code
    if body.kind == RunKind.distill:
        t = body.spec.get("teacher") or {}
        if not (body.spec.get("model") and body.spec.get("dataset") and t.get("base_url") and t.get("model")):
            raise HTTPException(422, "distill spec needs model, dataset and teacher {base_url, model}")
    if body.kind in (RunKind.sft, RunKind.grpo, RunKind.opsd, RunKind.decision) and not body.spec.get("model"):
        raise HTTPException(422, "spec.model is required for training runs")
    if body.kind in TRAINING_KINDS:
        check_training_spec(db, user, project_id, body.spec)
    if body.kind == RunKind.eval:
        check_eval_spec(db, user, project_id, body.spec)
    if body.kind in (RunKind.grade, RunKind.judge):
        src = body.spec.get("source_run")
        what = "grader" if body.kind == RunKind.grade else "judge"
        if not (src and body.spec.get(what) and body.spec.get("bundle")):
            raise HTTPException(422, f"{body.kind.value} spec needs source_run, {what} and bundle")
        try:
            source = run_for(db, user, uuid.UUID(str(src)))
        except ValueError as e:
            raise HTTPException(422, "source_run is not a run id") from e
        if source.kind not in (RunKind.eval, RunKind.grade) or source.status != RunStatus.succeeded:
            raise HTTPException(422, "regrade needs a finished eval run")
    if body.kind == RunKind.opsd:
        if body.spec.get("mode", "online") not in ("online", "one_step", "offline", "eval"):
            raise HTTPException(422, "OPSD mode must be online, one_step, offline or eval")
        if (body.spec.get("hinter") or body.spec.get("grader")) and not body.spec.get("bundle"):
            raise HTTPException(422, "a hinter or grader from ancore.yaml needs your code bundle")
    if body.kind == RunKind.pipeline:
        missing = [k for k in ("pipeline", "bundle", "output") if not body.spec.get(k)]
        if missing:
            raise HTTPException(422, f"pipeline spec needs: {', '.join(missing)}")
        if body.spec.get("output_kind", "train") not in ("train", "eval"):
            raise HTTPException(422, "output_kind must be train or eval")
    if body.kind == RunKind.promote:
        raise HTTPException(422, "promote checkpoints with POST /v1/checkpoints/{id}/promote")
    if body.kind == RunKind.grpo:
        need = ("bundle", "dataset") if body.spec.get("harness") else ("env", "grader", "bundle", "dataset")
        missing = [k for k in need if not body.spec.get(k)]
        if missing:
            raise HTTPException(422, f"GRPO spec needs: {', '.join(missing)} (your grader is the reward)")
    from ..credits import can_start

    ok, why = can_start(db, user, body.kind)
    if not ok:
        raise HTTPException(402, why)
    if body.kind not in (RunKind.grade, RunKind.judge, RunKind.pipeline):  # these need no GPU
        attach_compute(db, user, project_id, body.spec)
    why = too_expensive(db, user, project_id, body.kind, body.spec)
    if why:
        raise HTTPException(402, why)
    tags = body.tags or body.spec.get("tags")
    run = Run(
        project_id=project_id,
        kind=body.kind,
        spec=body.spec,
        cost_estimate_usd=body.cost_estimate_usd,
        tags=sorted(set(tags)) if tags else None,
        user_id=user.id,
    )
    db.add(run)
    db.flush()
    db.add(RunEvent(run_id=run.id, message=f"{body.kind.value} run queued"))
    db.commit()
    db.refresh(run)
    return run


def attach_compute(db: Session, user: User, project_id: uuid.UUID, spec: dict) -> None:
    """spec.compute: a named GPU machine (from the request, else the project's setting); none = the default one.
    spec.gpu (from the console's GPU picker): "shared" for the shared GPU, or one of the workspace's rented GPUs;
    none = the workspace's default GPU."""
    from ..models import ComputeTarget, Project
    from .deploy import check_gpu

    gpu = check_gpu(db, user.org_id, spec.pop("gpu", None))
    if gpu == "shared":
        spec["shared_gpu"] = True  # not to the workspace's default rented GPU
        spec.pop("compute", None)
        return
    if gpu:
        spec["compute"] = gpu  # a rented GPU: it waits for that one (even while it's still starting)
        return
    name = spec.get("compute") or ((db.get(Project, project_id).settings or {}).get("compute"))
    if not name:
        spec.pop("compute", None)
        return
    if not db.scalar(select(ComputeTarget).where(ComputeTarget.org_id == user.org_id, ComputeTarget.name == name)):
        raise HTTPException(422, f"no compute target '{name}'")
    spec["compute"] = name


TRAINING_KINDS = (RunKind.sft, RunKind.grpo, RunKind.distill, RunKind.opsd, RunKind.decision)


def check_training_spec(db: Session, user: User, project_id: uuid.UUID, spec: dict) -> None:
    """Datasets (one, or a mixture), warm start and LR schedule, checked before anything is queued."""
    names = [d.get("name") for d in spec.get("datasets") or []] or [spec.get("dataset")]
    if spec.get("datasets"):
        spec.setdefault("dataset", names[0])  # older code reads spec.dataset
        if spec.get("mixture", "configured") not in ("configured", "proportional"):
            raise HTTPException(422, "mixture must be configured or proportional")
    for n in names if spec.get("datasets") else []:  # a single dataset is checked by the worker
        if n and not db.scalar(select(Dataset).where(Dataset.project_id == project_id, Dataset.name == n)):
            raise HTTPException(422, f"dataset '{n}' not found in this project")
    if spec.get("from_checkpoint"):
        try:
            ck = db.get(Checkpoint, uuid.UUID(str(spec["from_checkpoint"])))
        except ValueError:
            ck = None
        if ck is None:
            raise HTTPException(422, "from_checkpoint: checkpoint not found")
        src = run_for(db, user, ck.run_id)
        if not ck.r2_prefix.startswith("runs/"):
            raise HTTPException(422, "from_checkpoint must be a stored checkpoint (a finished run's)")
        if spec.get("model") and src.spec.get("model") != spec["model"]:
            raise HTTPException(422, f"from_checkpoint was trained on {src.spec.get('model')}, not {spec['model']}")
        spec.setdefault("model", src.spec.get("model"))
    if spec.get("lr_scheduler", "cosine") not in ("cosine", "linear", "constant", "inverse_sqrt"):
        raise HTTPException(422, "lr_scheduler must be cosine, linear, constant or inverse_sqrt")


def use_code_version(db: Session, project_id: uuid.UUID, spec: dict) -> None:
    """spec.bundle "version:latest" or "version:3": the code pushed with ancore project push (what the console's
    New eval form sends). Checks the agent, env and grader names against that version."""
    from ..models import ProjectVersion

    if not str(spec.get("bundle", "")).startswith("version:"):
        return
    want = spec["bundle"].split(":", 1)[1]
    q = select(ProjectVersion).where(ProjectVersion.project_id == project_id)
    if want == "latest":
        q = q.order_by(ProjectVersion.version.desc())
    elif want.isdigit():
        q = q.where(ProjectVersion.version == int(want))
    else:
        raise HTTPException(422, "bundle must be version:latest or version:<number>")
    v = db.scalars(q).first()
    if v is None:
        raise HTTPException(422, f"no pushed code version {want}: push your code first (ancore project push)")
    comps = v.components or {}
    for kind, key in (("agents", "agent"), ("environments", "env"), ("graders", "grader"), ("harnesses", "harness")):
        name = spec.get(key)
        if name and name not in (comps.get(kind) or []):
            have = ", ".join(comps.get(kind) or []) or "none"
            raise HTTPException(422, f"code version {v.version} has no {key} '{name}' (it has: {have})")
    spec["bundle"] = v.bundle
    spec["code_version"] = v.version
    spec.setdefault("project_file", "ancore.yaml")


def check_eval_spec(db: Session, user: User, project_id: uuid.UUID, spec: dict) -> None:
    """Fills spec.model from the checkpoint's run when only a checkpoint is given, spec.checkpoint_id from
    spec.run_id (that training run's final stored checkpoint), and spec.bundle from a pushed code version."""
    use_code_version(db, project_id, spec)
    if spec.get("run_id") and not spec.get("checkpoint_id"):
        try:
            src = run_for(db, user, uuid.UUID(str(spec["run_id"])))
        except ValueError as e:
            raise HTTPException(422, "run_id is not a run id") from e
        last = db.scalars(
            select(Checkpoint)
            .where(Checkpoint.run_id == src.id, Checkpoint.r2_prefix.startswith("runs/"))
            .order_by(Checkpoint.step.desc())
        ).first()
        if last is None:
            raise HTTPException(422, f"run {str(src.id)[:8]} has no finished checkpoint yet")
        spec["checkpoint_id"] = str(last.id)
    sets = spec.get("sets") or [{}]
    if not isinstance(sets, list) or not all(isinstance(s, dict) for s in sets):
        raise HTTPException(422, "sets must be a list of {name, agent, env, grader, dataset, ...}")
    names = [s.get("name", "main") for s in sets]
    if len(set(names)) != len(names):
        raise HTTPException(422, "every eval set needs its own name")
    for s in sets:
        merged = {**spec, **s}
        need = ("dataset", "bundle") if merged.get("harness") else ("agent", "env", "grader", "dataset", "bundle")
        missing = [k for k in need if not merged.get(k)]
        if missing:
            raise HTTPException(
                422, f"eval spec{' set ' + s['name'] if s.get('name') else ''} needs: {', '.join(missing)}"
            )
        if not db.scalar(select(Dataset).where(Dataset.project_id == project_id, Dataset.name == merged["dataset"])):
            raise HTTPException(422, f"dataset '{merged['dataset']}' not found in this project")
        if merged.get("on_error", "record") not in ("record", "raise"):
            raise HTTPException(422, "on_error must be record or raise")
        if not 1 <= int(merged.get("num_samples", 1)) <= 64:
            raise HTTPException(422, "num_samples must be 1..64")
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


@router.get("/projects/{project_id}/queue")
def queue(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """This project's queued runs: place in the shared queue and the estimated wait. The queue is shared by every
    project, so runs ahead of yours are counted but not shown."""
    from ..queue import positions

    project_for(db, user, project_id)
    q = positions(db)
    mine = {
        str(r) for r in db.scalars(select(Run.id).where(Run.project_id == project_id, Run.status == RunStatus.queued))
    }
    return {**q, "runs": {k: v for k, v in q["runs"].items() if k in mine}}


@router.get("/projects/{project_id}/runs", response_model=list[RunOut])
def list_runs(
    project_id: uuid.UUID,
    status: RunStatus | None = None,
    tag: str | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    project_for(db, user, project_id)
    q = select(Run).where(Run.project_id == project_id)
    if status:
        q = q.where(Run.status == status)
    runs = db.scalars(q.order_by(Run.created_at.desc())).all()
    return [r for r in runs if tag in (r.tags or [])] if tag else runs


class TagsIn(BaseModel):
    add: list[str] = []
    remove: list[str] = []


@router.post("/runs/{run_id}/tags", response_model=RunOut)
def tag_run(run_id: uuid.UUID, body: TagsIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    r = run_for(db, user, run_id)
    r.tags = sorted((set(r.tags or []) | set(body.add)) - set(body.remove)) or None
    db.commit()
    db.refresh(r)
    return r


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
    child = Run(project_id=src.project_id, kind=RunKind.eval, spec=spec, user_id=user.id)
    db.add(child)
    db.flush()
    db.add(RunEvent(run_id=child.id, message=f"resuming {len(redo) or 'all'} task(s) of eval {str(src.id)[:8]}"))
    db.commit()
    db.refresh(child)
    return child


class ContinueIn(BaseModel):
    steps: int = Field(gt=0, le=100_000)
    checkpoint_id: uuid.UUID | None = None  # default: the run's final checkpoint


@router.post("/runs/{run_id}/continue", response_model=RunOut, status_code=201)
def continue_training(
    run_id: uuid.UUID, body: ContinueIn, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    """Train more steps from where a finished run ended (a new run with the same settings, warm-started)."""
    src = run_for(db, user, run_id)
    if src.kind not in TRAINING_KINDS or src.status != RunStatus.succeeded:
        raise HTTPException(409, "only a finished training run can be continued")
    ck = (
        db.get(Checkpoint, body.checkpoint_id)
        if body.checkpoint_id
        else next(
            (
                c
                for c in db.scalars(
                    select(Checkpoint).where(Checkpoint.run_id == src.id).order_by(Checkpoint.step.desc())
                )
                if c.r2_prefix.startswith("runs/")
            ),
            None,
        )
    )
    if ck is None or ck.run_id != src.id:
        raise HTTPException(409, "that run has no stored checkpoint to continue from")
    spec = {k: v for k, v in src.spec.items() if k not in ("from_hf", "workflow_id")}
    spec.update(from_checkpoint=str(ck.id), max_steps=body.steps, continued_from=str(src.id), warmup_steps=0)
    kind = RunKind.sft if src.kind == RunKind.distill else src.kind  # the teacher already wrote the data
    if src.kind == RunKind.distill:
        spec["dataset"] = src.spec.get("distilled_dataset") or src.spec.get("dataset")
    from ..credits import can_start

    ok, why = can_start(db, user, kind)
    if not ok:
        raise HTTPException(402, why)
    run = Run(project_id=src.project_id, kind=kind, spec=spec, user_id=user.id)
    db.add(run)
    db.flush()
    db.add(
        RunEvent(run_id=run.id, message=f"continues run {str(src.id)[:8]} from step {ck.step} for {body.steps} steps")
    )
    db.commit()
    db.refresh(run)
    return run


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
