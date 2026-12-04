"""Run state changes shared by the API and the worker."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy.orm import Session

from .models import TERMINAL, TRANSITIONS, Run, RunEvent, RunStatus


class BadTransition(HTTPException):
    def __init__(self, old: RunStatus, new: RunStatus):
        super().__init__(409, f"cannot move run from {old.value} to {new.value}")


def transition(db: Session, run: Run, new: RunStatus, error: str | None = None) -> Run:
    if new not in TRANSITIONS.get(run.status, set()):
        raise BadTransition(run.status, new)
    now = datetime.now(UTC)
    if new == RunStatus.running and run.started_at is None:
        run.started_at = now
    run.status = new
    run.error = error or run.error
    if new in TERMINAL:
        run.finished_at = now
        from .credits import settle

        settle(db, run)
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


def log(db: Session, run: Run, message: str, level: str = "info") -> None:
    db.add(RunEvent(run_id=run.id, level=level, message=message))
    db.commit()
