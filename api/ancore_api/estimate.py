"""What a run will probably cost, before it starts.

steps    = max_steps, or epochs x dataset rows / rows per step (batch x grad accumulation; GRPO: / generations)
seconds  = setup + steps x seconds per step, where seconds per step comes from your finished runs of the same
           kind and model (median), or a rough guess from the model's size when there are none yet
cost     = hours x the GPU's hourly price (the compute target's, or ANCORE_GPU_HOURLY_USD)
credit   = cost x ANCORE_CREDIT_MARKUP"""

from __future__ import annotations

import math
import re
import statistics
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import ComputeTarget, Dataset, Run, RunKind, RunStatus
from .settings import get_settings

SETUP_SECONDS = 90  # syncing code and data, loading the model
# (per_device_batch_size, grad_accum_steps) the trainer uses when the spec leaves them out
DEFAULT_BATCH = {
    RunKind.sft: (2, 8),
    RunKind.grpo: (4, 1),
    RunKind.distill: (2, 4),
    RunKind.decision: (8, 1),
    RunKind.opsd: (2, 4),
}
ESTIMATED = set(DEFAULT_BATCH)


def model_billions(model: str) -> float:
    m = re.search(r"(\d+(?:\.\d+)?)\s*[bB]\b", model.replace("-", " ").replace("/", " "))
    return float(m.group(1)) if m else 1.0


def run_steps(db: Session, project_id: uuid.UUID, kind: RunKind, spec: dict) -> int | None:
    if int(spec.get("max_steps") or -1) > 0:
        return int(spec["max_steps"])
    names = [d.get("name") for d in spec.get("datasets") or []] or [spec.get("dataset")]
    rows = 0
    for n in names:
        d = db.scalar(select(Dataset).where(Dataset.project_id == project_id, Dataset.name == n)) if n else None
        if d is None or not d.row_count:
            return None
        rows += d.row_count
    if spec.get("mixture_total"):
        rows = int(spec["mixture_total"])
    bs, acc = DEFAULT_BATCH.get(kind, (2, 8))
    per_step = int(spec.get("per_device_batch_size") or bs) * int(spec.get("grad_accum_steps") or acc)
    if kind == RunKind.grpo:  # each prompt is answered num_generations times inside a batch
        per_step = max(1, per_step // int(spec.get("num_generations") or 4))
    return max(1, math.ceil(float(spec.get("epochs") or 1) * rows / max(1, per_step)))


def seconds_per_step(db: Session, kind: RunKind, model: str) -> tuple[float, int]:
    """(seconds, how many past runs it is based on)."""
    rates = []
    past = db.scalars(
        select(Run)
        .where(Run.kind == kind, Run.status == RunStatus.succeeded, Run.started_at.is_not(None))
        .order_by(Run.created_at.desc())
        .limit(40)
    )
    for r in past:
        if r.spec.get("model") != model or r.finished_at is None:
            continue
        steps = (r.result or {}).get("steps") or (
            r.spec.get("max_steps") if int(r.spec.get("max_steps") or -1) > 0 else None
        )
        if not steps:
            continue
        secs = (r.finished_at - r.started_at).total_seconds()
        rates.append(max(1.0, secs - SETUP_SECONDS) / int(steps))
    if rates:
        return statistics.median(rates), len(rates)
    return 40.0 * model_billions(model) * (3 if kind == RunKind.grpo else 1), 0


def hourly(db: Session, spec: dict) -> float:
    if spec.get("compute"):
        c = db.scalar(select(ComputeTarget).where(ComputeTarget.name == spec["compute"]))
        if c is not None:
            return c.hourly_usd
    return get_settings().gpu_hourly_usd


def estimate(db: Session, project_id: uuid.UUID, kind: RunKind, spec: dict) -> dict | None:
    """None when the kind isn't estimated or the dataset size is unknown."""
    if kind in WHOLE_RUN:
        return whole_run(db, kind, spec)
    if kind not in ESTIMATED or not spec.get("model"):
        return None
    steps = run_steps(db, project_id, kind, spec)
    if steps is None:
        return None
    sps, based_on = seconds_per_step(db, kind, spec["model"])
    secs = SETUP_SECONDS + steps * sps
    price = hourly(db, spec)
    gpu = secs / 3600 * price
    return {
        "steps": steps,
        "seconds": round(secs),
        "seconds_per_step": round(sps, 1),
        "hourly_usd": price,
        "gpu_usd": round(gpu, 4),
        "credit_usd": round(gpu * get_settings().credit_markup, 2),
        "based_on_runs": based_on,
        "basis": f"median of your last {based_on} {kind.value} runs of {spec['model']}"
        if based_on
        else f"rough guess for a {model_billions(spec['model']):g}B model (no finished runs to learn from yet)",
    }


# GPU jobs without steps: estimated from how long the same kind of job took before
WHOLE_RUN = {RunKind.eval: 600.0, RunKind.promote: 240.0}


def whole_run(db: Session, kind: RunKind, spec: dict) -> dict:
    from .queue import typical_seconds

    known = typical_seconds(db).get(kind)
    secs = known or WHOLE_RUN[kind]
    price = hourly(db, spec)
    gpu = secs / 3600 * price
    return {
        "steps": None,
        "seconds": round(secs),
        "seconds_per_step": None,
        "hourly_usd": price,
        "gpu_usd": round(gpu, 4),
        "credit_usd": round(gpu * get_settings().credit_markup, 2),
        "based_on_runs": 1 if known else 0,
        "basis": f"typical length of your recent {kind.value} runs"
        if known
        else f"rough guess for a {kind.value} run (none finished yet to learn from)",
    }
