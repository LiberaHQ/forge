"""GPU memory: does a job fit next to serving, or does serving have to pause for it?

Each job's peak memory is measured while it runs (nvidia-smi on the machine, minus what was already in use when it
started) and kept in its result as gpu_peak_mib. The next job of the same kind and model is expected to need about
as much (plus a margin); kinds never measured yet use a cautious default. Serving keeps answering when the job fits
in the free memory with room to spare for serving's own requests. If a job that shared the GPU still runs out of
memory, it is refunded and queued again to run alone."""

from __future__ import annotations

import threading
import uuid

from sqlalchemy import select

from ancore_api.db import SessionLocal
from ancore_api.estimate import model_billions
from ancore_api.models import CreditEntry, Run, RunKind, RunStatus
from ancore_api.services import log

from .provider import Provider, ProviderError

# MiB a job of this kind needs for a model of about 0.6B parameters, before anything was measured: cautious
DEFAULT_MIB = {
    RunKind.sft: 3000,
    RunKind.distill: 3000,
    RunKind.decision: 3000,
    RunKind.opsd: 5000,
    RunKind.grpo: 6500,
    RunKind.eval: 3000,
    RunKind.promote: 2500,
}
SERVING_HEADROOM_MIB = 1200  # serving's own memory grows while it answers long requests
MARGIN = 1.15
NO_GPU = {RunKind.grade, RunKind.judge, RunKind.pipeline, RunKind.hf_deploy}


def memory(p: Provider) -> tuple[int, int] | None:
    """(total, used) MiB of the machine's GPU, or None when it can't be read."""
    try:
        out = p.sh("nvidia-smi --query-gpu=memory.total,memory.used --format=csv,noheader,nounits", timeout=30)
    except ProviderError:
        return None
    try:
        total, used = (int(x.strip()) for x in out.strip().splitlines()[-1].split(","))
    except ValueError:
        return None
    return total, used


def need_mib(kind: RunKind, spec: dict) -> int:
    """How much memory this job will probably take: measured on earlier runs of the same kind and model, else the
    default for the kind scaled by model size."""
    model = spec.get("model") or ""
    with SessionLocal() as db:
        peaks = []
        for r in db.scalars(
            select(Run)
            .where(Run.kind == kind, Run.status == RunStatus.succeeded)
            .order_by(Run.created_at.desc())
            .limit(40)
        ):
            peak = (r.result or {}).get("gpu_peak_mib")
            if peak and (r.spec or {}).get("model") == model:
                peaks.append(int(peak))
            if len(peaks) >= 5:
                break
    if peaks:
        return int(max(peaks) * MARGIN + 300)
    scale = max(1.0, model_billions(model) / 0.6) if model else 1.0
    return int(DEFAULT_MIB.get(kind, 4000) * scale)


def fits_next_to_serving(p: Provider, kind: RunKind, spec: dict) -> tuple[bool, str]:
    """(fits, why) for a job about to start on a machine that is serving."""
    if kind in NO_GPU:
        return True, "doesn't use the GPU"
    if spec.get("exclusive"):
        return False, "it runs alone on the GPU (it ran out of memory next to serving before)"
    mem = memory(p)
    if mem is None:
        return False, "the GPU's free memory couldn't be read"
    total, used = mem
    need = need_mib(kind, spec)
    free = total - used
    if free - SERVING_HEADROOM_MIB >= need:
        return True, f"needs about {need} MiB, {free} MiB free"
    return False, f"needs about {need} MiB and only {free} MiB of {total} MiB is free next to serving"


class PeakSampler:
    """Watches GPU memory while a job runs; .stop() returns the job's own peak in MiB (above what was in use when
    it started), or None if it couldn't be read."""

    def __init__(self, p: Provider, every: float = 10.0):
        self.p, self.every = p, every
        start = memory(p)
        self.base = start[1] if start else None
        self.peak = self.base
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)
        if self.base is not None:
            self._t.start()

    def _run(self) -> None:
        while not self._stop.wait(self.every):
            m = memory(self.p)
            if m is not None and (self.peak is None or m[1] > self.peak):
                self.peak = m[1]

    def stop(self) -> int | None:
        self._stop.set()
        if self.base is None or self.peak is None:
            return None
        return max(0, self.peak - self.base)


def record_peak(rid: uuid.UUID, peak: int | None) -> None:
    if not peak:
        return
    with SessionLocal() as db:
        run = db.get(Run, rid)
        if run is not None:
            run.result = {**(run.result or {}), "gpu_peak_mib": peak}
            db.commit()


def out_of_memory(text: str | None) -> bool:
    t = (text or "").lower()
    return "out of memory" in t or "outofmemory" in t or "cuda oom" in t


def retry_alone(rid: uuid.UUID) -> uuid.UUID | None:
    """A job that shared the GPU with serving ran out of memory: refund it and queue it again to run alone (serving
    pauses for it). Keeps its place in the queue. Returns the new run's id."""
    with SessionLocal() as db:
        run = db.get(Run, rid)
        if run is None or run.status != RunStatus.failed or not out_of_memory(run.error):
            return None
        if (run.spec or {}).get("exclusive") or (run.result or {}).get("retried_as"):
            return None
        charges = db.scalars(select(CreditEntry).where(CreditEntry.run_id == rid, CreditEntry.kind == "charge"))
        charged = sum(-e.cents for e in charges)
        refunded = db.scalar(select(CreditEntry).where(CreditEntry.run_id == rid, CreditEntry.kind == "refund"))
        if charged > 0 and refunded is None and run.user_id is not None:
            db.add(
                CreditEntry(
                    user_id=run.user_id,
                    cents=charged,
                    kind="refund",
                    run_id=rid,
                    note=f"refund: {run.kind.value} run {str(rid)[:8]} ran out of GPU memory next to serving",
                )
            )
        spec = {**(run.spec or {}), "exclusive": True, "retry_of": str(rid)}
        if spec.get("auto_compute"):
            spec.pop("compute", None)
        new = Run(
            project_id=run.project_id,
            kind=run.kind,
            spec=spec,
            user_id=run.user_id,
            tags=run.tags,
            created_at=run.created_at,  # keeps its place in the queue
        )
        db.add(new)
        db.flush()
        run.result = {**(run.result or {}), "retried_as": str(new.id)}
        log(
            db,
            run,
            f"ran out of GPU memory while sharing the GPU with serving; queued again as run {str(new.id)[:8]} to "
            "run alone (serving pauses for it). This attempt is refunded.",
            "warning",
        )
        db.commit()
        return new.id
