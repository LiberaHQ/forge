"""Where a queued run stands: how many runs are ahead of it and roughly when it starts.

Every worker (one per GPU machine) takes one run at a time, oldest first. So the wait is simulated: each healthy
machine is free when its current run should end (the median length of that kind of run, minus how long it has
already run), and the runs ahead of yours take the first free machine in turn."""

from __future__ import annotations

import heapq
import statistics
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import MachineStatus, Run, RunKind, RunStatus

DEFAULT_SECONDS = 300.0
SETUP_SECONDS = 60.0  # claiming, syncing code, loading the model before a run counts as running


def typical_seconds(db: Session) -> dict[RunKind, float]:
    """Median length of recent finished runs, per kind."""
    rows = db.scalars(
        select(Run)
        .where(Run.status == RunStatus.succeeded, Run.started_at.is_not(None), Run.finished_at.is_not(None))
        .order_by(Run.created_at.desc())
        .limit(300)
    )
    by: dict[RunKind, list[float]] = {}
    for r in rows:
        by.setdefault(r.kind, []).append((r.finished_at - r.started_at).total_seconds())
    return {k: statistics.median(v) + SETUP_SECONDS for k, v in by.items() if v}


def machines_up(db: Session) -> int:
    now = datetime.now(UTC)
    return sum(
        1
        for m in db.scalars(select(MachineStatus))
        if m.healthy and m.checked_at is not None and now - m.checked_at < timedelta(seconds=150)
    )


def positions(db: Session) -> dict:
    """{run_id: {"position", "ahead", "wait_seconds"}} for every queued run, plus how many machines are up."""
    now = datetime.now(UTC)
    typical = typical_seconds(db)
    length = lambda k: typical.get(k, DEFAULT_SECONDS)  # noqa: E731
    up = machines_up(db)
    active = db.scalars(select(Run).where(Run.status.in_([RunStatus.provisioning, RunStatus.running]))).all()
    queued = db.scalars(select(Run).where(Run.status == RunStatus.queued).order_by(Run.created_at)).all()
    free_at = []
    for r in active[:up] if up else []:
        ran = (now - (r.started_at or r.created_at)).total_seconds()
        free_at.append(max(30.0, length(r.kind) - ran))
    free_at += [0.0] * max(0, up - len(free_at))
    heapq.heapify(free_at)
    out = {}
    for i, r in enumerate(queued):
        if free_at:
            start = heapq.heappop(free_at)
            heapq.heappush(free_at, start + length(r.kind))
        else:
            start = None  # no machine is up: no estimate
        out[str(r.id)] = {"position": i + 1, "ahead": i, "wait_seconds": round(start) if start is not None else None}
    return {"machines_up": up, "running": len(active), "runs": out}
