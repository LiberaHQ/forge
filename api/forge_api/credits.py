"""Credits: a balance per person in USD cents. Training (and any run kind in FORGE_CREDIT_KINDS) needs credit to
start, is charged GPU cost x FORGE_CREDIT_MARKUP when it ends, and is stopped if it runs out mid-way.
Owners and admins of the main org never pay."""

from __future__ import annotations

import math
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import CreditEntry, Run, RunKind, User
from .settings import get_settings


def kinds() -> set[str]:
    return {k.strip() for k in get_settings().credit_kinds.split(",") if k.strip()}


def exempt(user: User | None) -> bool:
    if user is None:
        return True  # made by the platform itself
    return user.org.name == get_settings().default_org and user.role in ("owner", "admin")


def applies(db: Session, run: Run) -> bool:
    if not get_settings().credits_enabled or run.kind.value not in kinds() or run.user_id is None:
        return False
    return not exempt(db.get(User, run.user_id))


def balance(db: Session, user_id: uuid.UUID) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(CreditEntry.cents), 0)).where(CreditEntry.user_id == user_id)))


def cost_cents(run: Run) -> int:
    """What the run costs in credit so far: its GPU cost estimate x markup, rounded up to a cent."""
    return math.ceil((run.cost_estimate_usd or 0.0) * get_settings().credit_markup * 100)


def can_start(db: Session, user: User, kind: RunKind) -> tuple[bool, str]:
    s = get_settings()
    if not s.credits_enabled or kind.value not in kinds() or exempt(user):
        return True, ""
    have = balance(db, user.id)
    need = int(s.credit_min_start_usd * 100)
    if have < need:
        return False, f"not enough credit: ${have / 100:.2f} left, ${need / 100:.2f} needed to start; buy credit first"
    return True, ""


def settle(db: Session, run: Run) -> None:
    """Charge a finished run once (no commit here; the caller commits)."""
    if not applies(db, run):
        return
    if db.scalar(select(CreditEntry).where(CreditEntry.run_id == run.id, CreditEntry.kind == "charge")):
        return
    cents = cost_cents(run)
    if cents > 0:
        db.add(
            CreditEntry(
                user_id=run.user_id,
                cents=-cents,
                kind="charge",
                run_id=run.id,
                note=f"{run.kind.value} run {str(run.id)[:8]} ({run.status.value})",
            )
        )


def over_budget(db: Session, run: Run) -> bool:
    """True when a running job has used more credit than its owner has."""
    return applies(db, run) and cost_cents(run) > balance(db, run.user_id)
