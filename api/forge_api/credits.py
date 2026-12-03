"""Credits: a balance per person in USD cents. Training (and any run kind in FORGE_CREDIT_KINDS) needs credit to
start, is charged GPU cost x FORGE_CREDIT_MARKUP when it ends, and is stopped if it runs out mid-way.
Creating a deployment costs FORGE_CREDIT_DEPLOY_USD, gateway requests are metered per token, and the serving
machine is charged per hour to whoever started it. With FORGE_CREDIT_EXEMPT_ADMINS, owners and admins of the main
org never pay."""

from __future__ import annotations

import math
import uuid
from datetime import UTC, date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import notify
from .models import CreditEntry, Run, RunKind, RunStatus, User
from .settings import get_settings


def kinds() -> set[str]:
    return {k.strip() for k in get_settings().credit_kinds.split(",") if k.strip()}


def exempt(user: User | None) -> bool:
    if user is None:
        return True  # made by the platform itself
    s = get_settings()
    return s.credit_exempt_admins and user.org.name == s.default_org and user.role in ("owner", "admin")


def charges(user: User | None) -> bool:
    """Whether this person pays for what they use."""
    return get_settings().credits_enabled and not exempt(user)


def applies(db: Session, run: Run) -> bool:
    if not get_settings().credits_enabled or run.kind.value not in kinds() or run.user_id is None:
        return False
    return not exempt(db.get(User, run.user_id))


def balance(db: Session, user_id: uuid.UUID) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(CreditEntry.cents), 0)).where(CreditEntry.user_id == user_id)))


GPU_KINDS = {"sft", "grpo", "distill", "opsd", "decision", "eval", "promote"}


def gpu_usd(db: Session | None, run: Run) -> float:
    """The run's GPU cost so far: the worker's estimate, or (for jobs that don't report one, like promotions)
    the time since it started x the machine's hourly price."""
    if run.cost_estimate_usd:
        return run.cost_estimate_usd
    if db is None or run.started_at is None or run.kind.value not in GPU_KINDS:
        return 0.0
    from .estimate import hourly

    end = run.finished_at or datetime.now(UTC)
    return max(0.0, (end - run.started_at).total_seconds()) / 3600 * hourly(db, run.spec or {})


def on_rented_gpu(db: Session | None, run: Run) -> bool:
    """Ran on the workspace's own rented GPU: the rental is billed by the hour, so the run itself costs nothing."""
    name = (run.spec or {}).get("compute")
    if db is None or not name or not str(name).startswith("gpu-"):
        return False
    from .models import GpuRental

    return db.scalar(select(GpuRental.id).where(GpuRental.target_name == name)) is not None


def cost_cents(run: Run, db: Session | None = None) -> int:
    """What the run costs in credit so far: GPU cost x markup, rounded up to a cent, and at least
    FORGE_CREDIT_MIN_RUN_USD once it has started on a GPU. Nothing on a rented GPU (that's billed by the hour)."""
    s = get_settings()
    if on_rented_gpu(db, run):
        return 0
    cents = math.ceil(gpu_usd(db, run) * s.credit_markup * 100)
    if run.started_at is not None and run.kind.value in GPU_KINDS:
        cents = max(cents, math.ceil(s.credit_min_run_usd * 100))
    return cents


def can_start(db: Session, user: User, kind: RunKind) -> tuple[bool, str]:
    s = get_settings()
    if not s.credits_enabled or kind.value not in kinds() or exempt(user):
        return True, ""
    have = balance(db, user.id)
    need = int(s.credit_min_start_usd * 100)
    if have < need:
        return False, f"not enough credit: ${have / 100:.2f} left, ${need / 100:.2f} needed to start; buy credit first"
    return True, ""


def meter_training(db: Session, run: Run) -> None:
    """Upsert a live ledger row reflecting the run's current GPU cost (kind "training", or "eval"/"promote").
    Called while the run is in progress so the balance shown stays current. No commit here; the caller commits."""
    from .models import TERMINAL

    if not applies(db, run) or run.status in TERMINAL:
        return
    if db.scalar(select(CreditEntry).where(CreditEntry.run_id == run.id, CreditEntry.kind == "charge")):
        return
    cents = cost_cents(run, db)
    if cents <= 0:
        return
    ref = f"training:{run.id}"
    row = db.scalar(select(CreditEntry).where(CreditEntry.ref == ref).with_for_update())
    if row is None:
        row = CreditEntry(
            user_id=run.user_id,
            kind=run.kind.value if run.kind.value in ("eval", "promote") else "training",
            ref=ref,
            run_id=run.id,
            note=f"{run.kind.value} run {str(run.id)[:8]}",
            qty=0,
            cents=0,
        )
        db.add(row)
    row.cents = -cents


def settle(db: Session, run: Run) -> None:
    """Charge a finished run once (no commit here; the caller commits). Replaces any live 'training' row."""
    if not applies(db, run):
        return
    if db.scalar(select(CreditEntry).where(CreditEntry.run_id == run.id, CreditEntry.kind == "charge")):
        return
    # Remove the in-progress meter row so the final charge doesn't double-count.
    live = db.scalar(select(CreditEntry).where(CreditEntry.ref == f"training:{run.id}"))
    if live is not None:
        db.delete(live)
    cents = cost_cents(run, db)
    short = f"{run.kind.value} run {str(run.id)[:8]}"
    if cents > 0:
        db.add(
            CreditEntry(
                user_id=run.user_id, cents=-cents, kind="charge", run_id=run.id, note=f"{short} ({run.status.value})"
            )
        )
    user = db.get(User, run.user_id)
    if run.status == RunStatus.failed and (run.result or {}).get("platform_failure") and cents > 0:
        # The GPU machine or the worker failed, not the person's code: they don't pay for it.
        db.add(
            CreditEntry(
                user_id=run.user_id,
                cents=cents,
                kind="refund",
                run_id=run.id,
                note=f"refund: {short} failed on our side",
            )
        )
        notify.alert(
            user,
            "run_refunded",
            f"Ancore: {short} failed and was refunded",
            f"Your {short} failed because of a problem on our side ({run.error}). "
            f"The ${cents / 100:.2f} it used has been refunded to your credit.",
            run_id=str(run.id),
        )
    err = run.error or ""
    if run.status == RunStatus.failed and ("out of credit" in err or "not enough credit" in err):
        notify.alert(
            user,
            "run_stopped_no_credit",
            f"Ancore: {short} stopped, out of credit",
            f"Your {short} was stopped: {err}. Add credit on the Credits page, then continue the run.",
            run_id=str(run.id),
        )


def over_budget(db: Session, run: Run) -> bool:
    """True when a running job has used more credit than its owner has. The balance already includes the run's
    live 'training' row (meter_training), so that row is added back before comparing."""
    if not applies(db, run):
        return False
    live = db.scalar(select(CreditEntry.cents).where(CreditEntry.ref == f"training:{run.id}")) or 0
    return cost_cents(run, db) > balance(db, run.user_id) - live


# --- deployments, inference and serving -----------------------------------------------------------------------------


def deploy_fee_cents() -> int:
    return math.ceil(get_settings().credit_deploy_usd * 100)


def can_deploy(db: Session, user: User) -> tuple[bool, str]:
    fee = deploy_fee_cents()
    if not charges(user) or fee <= 0:
        return True, ""
    have = balance(db, user.id)
    if have < fee:
        return False, f"not enough credit: a deployment costs ${fee / 100:.2f}, you have ${have / 100:.2f}"
    return True, ""


def charge_deploy(db: Session, user: User, name: str) -> None:
    """No commit here; the caller commits with the deployment."""
    fee = deploy_fee_cents()
    if charges(user) and fee > 0:
        db.add(CreditEntry(user_id=user.id, cents=-fee, kind="deploy", note=f"deployment {name}"))


def can_use(db: Session, user: User) -> tuple[bool, str]:
    """Metered use (gateway requests, serving) needs a positive balance."""
    if not charges(user):
        return True, ""
    if balance(db, user.id) <= 0:
        return False, "out of credit: add credit on the Credits page to keep using deployments"
    return True, ""


def meter(db: Session, user_id: uuid.UUID, kind: str, ref: str, note: str, add: int, cents_for) -> None:
    """Add `add` units to this person's running row for `ref` and re-price it (no commit)."""
    row = db.scalar(select(CreditEntry).where(CreditEntry.user_id == user_id, CreditEntry.ref == ref).with_for_update())
    if row is None:
        row = CreditEntry(user_id=user_id, kind=kind, ref=ref, note=note, qty=0, cents=0)
        db.add(row)
    row.qty = (row.qty or 0) + add
    row.cents = -cents_for(row.qty)


def charge_tokens(db: Session, user_id: uuid.UUID, deployment_id: uuid.UUID, name: str, tokens: int) -> None:
    rate = get_settings().credit_per_mtok_usd
    if tokens <= 0 or rate <= 0:
        return
    user = db.get(User, user_id)
    if not charges(user):
        return
    day = date.today().isoformat()
    meter(
        db,
        user_id,
        "inference",
        f"inference:{deployment_id}:{day}",
        f"{name} requests on {day}",
        tokens,
        lambda q: math.ceil(q * rate / 1e6 * 100),
    )


def bill_serving(db: Session, node) -> str | None:
    """Charge serving time since the last call to each workspace that has serving on (the person who switched it
    on pays). A workspace whose payer runs out of credit is switched off. Returns a message when that happened.
    Commits."""
    from .models import ServingSwitch
    from .serving_switch import sync

    now = datetime.now(UTC)
    rate = get_settings().credit_serving_hour_usd
    stopped = []
    from .serving_switch import NODE, nodes_for_org

    for sw in db.scalars(select(ServingSwitch).where(ServingSwitch.desired.is_(True))):
        user = db.get(User, sw.started_by) if sw.started_by else None
        if NODE not in nodes_for_org(db, sw.org_id):  # all served on its own rented GPUs: included in their price
            sw.billed_at = None
            continue
        if not node.healthy or user is None or not charges(user) or rate <= 0:
            sw.billed_at = now if node.healthy else None
            continue
        secs = int((now - sw.billed_at).total_seconds()) if sw.billed_at else 0
        sw.billed_at = now
        if secs > 0:
            day = date.today().isoformat()
            meter(
                db,
                user.id,
                "serving",
                f"serving:{sw.org_id}:{day}",
                f"serving on {day}",
                secs,
                lambda q: math.ceil(q / 3600 * rate * 100),
            )
        db.flush()
        if balance(db, user.id) <= 0:
            sw.desired, sw.started_by, sw.changed_at = False, None, now
            stopped.append(user.email)
            notify.alert(
                user,
                "serving_stopped_no_credit",
                "Ancore: serving stopped, out of credit",
                "Serving for your workspace was stopped because your credit ran out. Your deployments answer 503 "
                "until serving is started again; add credit on the Credits page first.",
            )
    if stopped:
        db.flush()
        sync(db)
    db.commit()
    return f"stopped serving for {', '.join(stopped)}: out of credit" if stopped else None


def low_balance_sweep(db: Session) -> int:
    """Alert people whose balance dropped under FORGE_CREDIT_LOW_USD, at most once a day; re-arm once they're back
    above it. Looks only at people with ledger activity in the last two hours. Commits."""
    from datetime import timedelta

    s = get_settings()
    if not s.credits_enabled:
        return 0
    now = datetime.now(UTC)
    ids = set(db.scalars(select(CreditEntry.user_id).where(CreditEntry.created_at >= now - timedelta(hours=2))))
    ids |= set(db.scalars(select(User.id).where(User.credit_alert_at.is_not(None))))
    sent = 0
    low = int(s.credit_low_usd * 100)
    for uid in ids:
        user = db.get(User, uid)
        if user is None or not charges(user):
            continue
        have = balance(db, uid)
        if have >= low:
            user.credit_alert_at = None
            continue
        if user.credit_alert_at and now - user.credit_alert_at < timedelta(days=1):
            continue
        user.credit_alert_at = now
        notify.alert(
            user,
            "credit_low",
            f"Ancore: your credit is low (${have / 100:.2f})",
            f"Your Ancore credit is ${have / 100:.2f}. Runs, requests and serving stop at $0; "
            "add credit with USDC on the Credits page.",
            balance_usd=have / 100,
        )
        sent += 1
    db.commit()
    return sent
