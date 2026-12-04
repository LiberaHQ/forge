"""Renting a GPU for one workspace.

1. rent(): someone picks a Vast offer on the GPUs page. Needs credit for ANCORE_RENTAL_PREPAY_HOURS of the price.
   The platform's Vast account rents it; a GpuRental row (status "starting") tracks it.
2. tick() (the default worker, every pass): once Vast reports the machine running with an SSH address, it becomes a
   private compute target of that workspace (named target_name); the worker pool starts a worker for it, which
   installs the trainer on first use. When that worker sees the GPU answer, the rental is "ready": from then on the
   workspace's runs and its serving go there and nowhere else, and nobody else's do.
3. bill_rentals(): per minute from the renter's credit at price_hourly_usd (Vast's price x ANCORE_CREDIT_MARKUP),
   from ready until it ends. Runs on it cost nothing extra, and serving on it has no serving charge.
4. stop() (or credit running out, or Vast losing the machine): the machine is given back to Vast and its compute
   target removed; the workspace goes back to the shared GPU (runs queued for the rental go back to the shared queue).

A GPU that isn't reachable within ANCORE_RENTAL_START_TIMEOUT_MIN is given back and not charged.

GPUs come from two sources, Vast (vast.py: single machines) and RunPod (runpod.py: GPU kinds placed on demand). Both
answer in the same shapes, so one list mixes them (cheapest of each GPU kind wins) and the flow above is the same.

Everything people see (messages, errors, notifications) speaks of Ancore GPUs and never names the provider."""

from __future__ import annotations

import math
import secrets
import time
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import notify, runpod, vast
from .credits import balance, charges, meter
from .models import ComputeTarget, GpuRental, MachineStatus, Run, RunStatus, ServingNode, ServingSwitch, User
from .settings import get_settings

ACTIVE = ("starting", "ready", "stopping")
STALE = timedelta(seconds=150)


def offered(provider: str) -> bool:
    """People can rent from this source: its key is set and ANCORE_GPU_SOURCES lists it. (Rentals already made
    from a source keep being looked after while its key is set, even when it's no longer offered.)"""
    sources = {x.strip().lower() for x in get_settings().gpu_sources.split(",") if x.strip()}
    on = vast.enabled() if provider == "vast" else runpod.enabled()
    return on and provider in sources


def enabled() -> bool:
    """Renting is on once either source has a key."""
    return offered("vast") or offered("runpod")


def _source(provider: str):
    return runpod.client() if provider == "runpod" else vast.client()


def _provider_of(offer_id: object) -> str:
    return "runpod" if runpod.is_offer(offer_id) else "vast"


class RentalError(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status


def active(db: Session, org_id: uuid.UUID) -> GpuRental | None:
    return db.scalar(
        select(GpuRental)
        .where(GpuRental.org_id == org_id, GpuRental.status.in_(ACTIVE))
        .order_by(GpuRental.created_at.desc())
    )


MAX_PER_WORKSPACE = 8


def all_active(db: Session, org_id: uuid.UUID) -> list[GpuRental]:
    return list(
        db.scalars(
            select(GpuRental)
            .where(GpuRental.org_id == org_id, GpuRental.status.in_(ACTIVE))
            .order_by(GpuRental.created_at)
        )
    )


def set_default(db: Session, org_id: uuid.UUID, target: str | None) -> None:
    """Make this rented GPU the workspace's default (None: the shared GPU). No commit."""
    from .serving_switch import carry, placements

    before = placements(db, org_id)
    for r in all_active(db, org_id):
        r.is_default = r.target_name == target and r.status != "stopping"
    carry(db, org_id, before)  # what was being served keeps being served where it now goes


def private_targets(db: Session) -> dict[str, uuid.UUID]:
    """Compute target name -> workspace, for every rented GPU still in use."""
    return {r.target_name: r.org_id for r in db.scalars(select(GpuRental).where(GpuRental.status.in_(ACTIVE)))}


def is_rental_target(db: Session, name: str | None) -> bool:
    return bool(name) and db.scalar(select(GpuRental.id).where(GpuRental.target_name == name)) is not None


def offers(
    gpu: str | None = None,
    min_vram_gb: float | None = None,
    max_price: float | None = None,
) -> list[dict]:
    """Offers people can rent, at Ancore's price, cheapest first. Filters: GPU name, least VRAM, most per hour
    (Ancore's price). Filtered from the shared list, so filtering costs no searches at the sources."""
    items = [
        o
        for o in offers_raw_all()
        if (not gpu or o["gpu"] == gpu)
        and (min_vram_gb is None or o["vram_gb"] >= min_vram_gb)
        and (max_price is None or o["price_hourly_usd"] <= max_price)
    ]
    return sorted(items, key=lambda o: o["price_hourly_usd"])


def catalog() -> list[dict]:
    """Every kind of GPU free right now, one row each: its cheapest offer (the one you get when you rent it) and how
    many are free. Cheapest first."""
    items = offers_raw_all()
    best: dict[tuple, dict] = {}
    for o in items:
        key = (o["gpu"], round(o["vram_gb"]))
        if key not in best:
            best[key] = {**o, "available": 0}
        best[key]["available"] += 1
        if o["price_hourly_usd"] < best[key]["price_hourly_usd"]:
            best[key] = {**o, "available": best[key]["available"]}
    return sorted(best.values(), key=lambda o: (o["price_hourly_usd"], -o["vram_gb"]))


# Vast limits how many offer rows a day an account may search, so everyone shares one search every few minutes
# (renting tries the next machine of the same kind when one was taken meanwhile). When a source refuses, the last
# list found there is shown.
# (the quota is 20,000 rows a day: 150 rows every 15 minutes is 14,400 at most)
OFFERS_TTL = 900.0
OFFERS_ROWS = 150
_offers_cache: tuple[float, list[dict]] | None = None
_last_good: dict[str, list[dict]] = {}  # per source: the last list it gave


def _fetch(provider: str) -> list[dict]:
    s = get_settings()
    markup = s.credit_markup if s.credits_enabled else 1.0
    if provider == "runpod":
        raw = runpod.client().offers(float(s.vast_min_vram_gb), s.vast_max_hourly_usd)
        return [runpod.offer_out(o, markup) for o in raw]
    regions = [r.strip() for r in s.vast_regions.split(",") if r.strip()] or None
    raw = vast.client().offers(float(s.vast_min_vram_gb), s.vast_max_hourly_usd, regions=regions, limit=OFFERS_ROWS)
    return [vast.offer_out(o, markup) for o in raw if o.get("id") is not None]


def offers_raw_all(fresh: bool = False) -> list[dict]:
    """Every offer from every source, at Ancore's price. Raises VastError only when no source answers and none has
    answered before."""
    global _offers_cache
    now = time.monotonic()
    if not fresh and _offers_cache is not None and now - _offers_cache[0] < OFFERS_TTL:
        return _offers_cache[1]
    items: list[dict] = []
    failed: list[vast.VastError] = []
    answered = False
    for provider, on in (("vast", offered("vast")), ("runpod", offered("runpod"))):
        if not on:
            continue
        try:
            got = _fetch(provider)
            _last_good[provider] = got
            answered = True
        except vast.VastError as e:  # e.g. the daily search quota: keep showing the last list from there
            print(f"listing GPUs ({provider}): {e}", flush=True)
            failed.append(e)
            got = _last_good.get(provider, [])
        items += got
    if failed and not answered and not items:
        raise failed[0]
    # when a source refused, look again in 5 minutes rather than 15
    _offers_cache = (now - OFFERS_TTL + 300 if failed else now, items)
    return items


def rent(
    db: Session,
    user: User,
    offer_id: int | str,
    gpu: str | None = None,
    vram_gb: float | None = None,
    price: float | None = None,
) -> GpuRental:
    """Rent this offer for the user's workspace. Raises RentalError.

    The list people pick from is a minute old at most, and others rent too: when the exact offer is gone (or gets
    taken while renting), the same GPU from another machine is rented instead, as long as it costs no more than 10%
    above the price they saw."""
    s = get_settings()
    if not enabled():
        raise RentalError(503, "no GPUs are free right now; try again in a little while")
    if len(all_active(db, user.org_id)) >= MAX_PER_WORKSPACE:
        raise RentalError(409, f"a workspace can have up to {MAX_PER_WORKSPACE} GPUs; give one back first")
    free = offers_raw_all()
    exact = next((o for o in free if str(o["id"]) == str(offer_id)), None)
    if exact is not None:
        gpu, vram_gb, price = exact["gpu"], exact["vram_gb"], price or exact["price_hourly_usd"]
    candidates = [exact] if exact is not None else []
    if gpu and vram_gb and price:
        candidates += sorted(
            (
                o
                for o in free
                if o["gpu"] == gpu
                and round(o["vram_gb"]) == round(vram_gb)
                and o["price_hourly_usd"] <= price * 1.1
                and (exact is None or o["id"] != exact["id"])
            ),
            key=lambda o: o["price_hourly_usd"],
        )
    if not candidates:
        raise RentalError(404, f"every {gpu or 'GPU of that kind'} was just taken; pick another from the list")
    most = max(o["price_hourly_usd"] for o in candidates[:3])
    if charges(user):
        need = math.ceil(most * s.rental_prepay_hours * 100)
        have = balance(db, user.id)
        if have < need:
            raise RentalError(
                402,
                f"not enough credit: renting this GPU needs ${need / 100:.2f} ({s.rental_prepay_hours:g} hour) "
                f"and you have ${have / 100:.2f}; add credit first",
            )
    target = f"gpu-{secrets.token_hex(4)}"
    found, iid = None, None
    for o in candidates[:3]:  # a machine can be taken between listing and renting: try the next one like it
        try:
            if _provider_of(o["id"]) == "runpod":
                iid = runpod.client().rent(str(o["id"]), f"ancore {target}")
            else:
                iid = vast.client().rent(int(o["id"]), f"ancore {target}")
            found = o
            break
        except vast.VastError as e:
            print(f"rent {o['id']} for {user.email}: {e}", flush=True)  # the detail stays in the server log
    if found is None:
        raise RentalError(502, f"every {gpu} was just taken; pick another from the list")
    offer_id, price = found["id"], found["price_hourly_usd"]
    markup = s.credit_markup if s.credits_enabled else 1.0
    provider = _provider_of(offer_id)
    row = GpuRental(
        org_id=user.org_id,
        user_id=user.id,
        provider=provider,
        offer_id=int(offer_id) if provider == "vast" else 0,
        instance_id=iid if provider == "vast" else None,
        external_id=iid if provider == "runpod" else None,
        gpu=found["gpu"],
        vram_mib=found["vram_mib"],
        location=found["location"],
        cost_hourly_usd=round(price / markup, 4),
        price_hourly_usd=price,
        status="starting",
        message="setting up your GPU",
        target_name=target,
    )
    db.add(row)
    # the workspace's first GPU becomes its default (runs and deployments that name no GPU use it)
    row.is_default = not any(r.is_default for r in all_active(db, user.org_id) if r is not row)
    db.commit()
    return row


def stop(db: Session, r: GpuRental, why: str = "stopped") -> None:
    """Ask for the machine to be given back (tick() finishes it). No commit."""
    if r.status in ("ended", "failed"):
        return
    r.status = "stopping"
    r.message = why


def _end(db: Session, r: GpuRental, status: str, message: str) -> None:
    """Give the machine back to its source (if it still has it) and take it out of the pool."""
    if _ref(r):
        _source(r.provider).destroy(_ref(r))  # raises VastError (either source): tried again next pass
    if r.status == "ready" or r.billed_at is not None:
        _bill_one(db, r, datetime.now(UTC))
    from .serving_switch import carry, placements

    before = placements(db, r.org_id)
    r.status, r.message, r.ended_at = status, message, datetime.now(UTC)
    if r.is_default:  # the next of the workspace's GPUs becomes the default, else the shared GPU
        r.is_default = False
        nxt = next((x for x in all_active(db, r.org_id) if x.id != r.id and x.status != "stopping"), None)
        if nxt is not None:
            nxt.is_default = True
    c = db.scalar(select(ComputeTarget).where(ComputeTarget.name == r.target_name))
    if c is not None:
        db.delete(c)
    if (ms := db.get(MachineStatus, r.target_name)) is not None:
        db.delete(ms)
    if (n := db.get(ServingNode, r.target_name)) is not None:
        db.delete(n)
    # a job still on it can't finish there; runs waiting for it go back to the shared queue
    from .services import transition

    for run in db.scalars(select(Run).where(Run.status.in_((RunStatus.provisioning, RunStatus.running)))):
        if (run.spec or {}).get("compute") == r.target_name:
            transition(db, run, RunStatus.failed, f"your rented GPU was given back while this ran ({message})")
    for run in db.scalars(select(Run).where(Run.status == RunStatus.queued)):
        if (run.spec or {}).get("compute") == r.target_name:
            spec = {k: v for k, v in run.spec.items() if k not in ("compute", "auto_compute")}
            run.spec = spec
    # its deployments go to the workspace's default (or the shared GPU) and keep being served there
    carry(db, r.org_id, before)
    for sw in db.scalars(select(ServingSwitch).where(ServingSwitch.node_id == r.target_name)):
        db.delete(sw)  # (after carrying: it says which deployments were being served)
    db.flush()


def _ref(r: GpuRental):
    """The machine's id at its source."""
    return r.external_id if r.provider == "runpod" else r.instance_id


def tick(db: Session) -> list[str]:
    """Move every rental along. Returns what happened, for the worker's log. Commits."""
    s = get_settings()
    now = datetime.now(UTC)
    said: list[str] = []
    for r in list(db.scalars(select(GpuRental).where(GpuRental.status.in_(ACTIVE)))):
        try:
            if r.status == "stopping":
                _end(db, r, "ended", r.message or "stopped")
                said.append(f"{r.target_name}: given back")
                db.commit()
                continue
            if r.status != "stopping" and not (vast.enabled() if r.provider == "vast" else runpod.enabled()):
                continue  # that source's key was taken away: leave the rental as it is
            inst = _source(r.provider).instance(_ref(r)) if _ref(r) else None
            if inst is None:
                gone = "the GPU stopped answering and was released"
                _end(db, r, "failed" if r.status == "starting" else "ended", gone)
                said.append(f"{r.target_name}: gone at the provider")
                _tell(
                    db,
                    r,
                    "Your rented GPU is gone",
                    f"Your {r.gpu} stopped answering, so it was released and you're no longer charged for it. "
                    "Your runs and serving are back on the shared GPU.",
                )
                db.commit()
                continue
            if r.status == "starting":
                said += _starting(db, r, inst, now, s.rental_start_timeout_min)
            elif r.status == "ready" and inst.get("actual_status") not in ("running", None):
                r.message = "your GPU is restarting"
            db.commit()
        except vast.VastError as e:
            db.rollback()
            said.append(f"{r.target_name}: {e}")
    return said


def _starting(db: Session, r: GpuRental, inst: dict, now: datetime, timeout_min: int) -> list[str]:
    created = r.created_at if r.created_at.tzinfo else r.created_at.replace(tzinfo=UTC)
    if now - created > timedelta(minutes=timeout_min):
        _end(db, r, "failed", f"the GPU didn't come up within {timeout_min} minutes; given back, not charged")
        _tell(
            db,
            r,
            "Your GPU didn't start",
            f"The {r.gpu} you rented didn't come up within {timeout_min} minutes, "
            "so it was given back. You were not charged. Try another one on the GPUs page.",
        )
        return [f"{r.target_name}: start timed out"]
    if inst.get("dph_total"):
        r.cost_hourly_usd = round(float(inst["dph_total"]), 4)  # what the machine really costs us
    st = inst.get("actual_status") or inst.get("cur_state") or "starting"
    if st != "running":
        r.message = "downloading the software" if st == "loading" else "setting up the machine"
        return []
    addr = vast.ssh_address(inst)
    if addr is None:
        r.message = (
            "waiting for direct SSH for setup"
            if inst.get("ssh_proxy_available")
            else "running, waiting for its SSH address"
        )
        return []
    host, port = addr
    c = db.scalar(select(ComputeTarget).where(ComputeTarget.name == r.target_name))
    if c is None:
        c = ComputeTarget(
            org_id=r.org_id,
            name=r.target_name,
            ssh_host=host,
            ssh_port=port,
            ssh_user="root",
            gpu=f"{r.gpu} {round(r.vram_mib / 1024)}GB",
            hourly_usd=0.0,  # billed as a rental, not per run
            max_runtime_min=24 * 60,
            max_cost_usd=1000.0,
        )
        db.add(c)
        r.ssh_host, r.ssh_port = host, port
        r.message = "connecting to your GPU"
        return [f"{r.target_name}: running at {host}:{port}, added to the pool"]
    c.ssh_host, c.ssh_port = host, port
    r.ssh_host, r.ssh_port = host, port
    ms = db.get(MachineStatus, r.target_name)
    if ms is not None and ms.healthy and ms.checked_at is not None:
        checked = ms.checked_at if ms.checked_at.tzinfo else ms.checked_at.replace(tzinfo=UTC)
        if now - checked < STALE:
            from .serving_switch import carry, placements

            before = placements(db, r.org_id)
            r.status, r.ready_at, r.billed_at = "ready", now, now
            r.message = "ready: your runs and serving use this GPU"
            carry(db, r.org_id, before)  # served deployments that now belong on it keep being served
            _tell(
                db,
                r,
                "Your GPU is ready",
                f"Your {r.gpu} is ready. Your workspace's training, evals and serving "
                f"now run on it, billed at ${r.price_hourly_usd:.3f}/hour. Stop it on the GPUs page when you're done.",
            )
            return [f"{r.target_name}: ready"]
    r.message = "connecting to your GPU"  # (SSH errors name the host: they stay in the worker log)
    return []


def _tell(db: Session, r: GpuRental, subject: str, text: str) -> None:
    user = db.get(User, r.user_id) if r.user_id else None
    try:
        notify.alert(user, "gpu_rental", f"Ancore: {subject.lower()}", text)
    except Exception:  # noqa: BLE001 - a message that can't be sent never blocks the rental
        pass


def _bill_one(db: Session, r: GpuRental, now: datetime) -> None:
    if r.billed_at is None:
        r.billed_at = now
        return
    billed = r.billed_at if r.billed_at.tzinfo else r.billed_at.replace(tzinfo=UTC)
    secs = int((now - billed).total_seconds())
    r.billed_at = now
    user = db.get(User, r.user_id) if r.user_id else None
    if secs <= 0 or user is None or not charges(user):
        return
    rate = r.price_hourly_usd
    meter(db, user.id, "gpu", f"gpu:{r.id}", f"{r.gpu} rented GPU", secs, lambda q: math.ceil(q / 3600 * rate * 100))


def bill_rentals(db: Session) -> list[str]:
    """Charge ready rentals up to now; stop the ones whose payer ran out of credit. Commits."""
    now = datetime.now(UTC)
    said = []
    for r in db.scalars(select(GpuRental).where(GpuRental.status == "ready")):
        _bill_one(db, r, now)
        db.flush()
        user = db.get(User, r.user_id) if r.user_id else None
        if user is not None and charges(user) and balance(db, user.id) <= 0:
            stop(db, r, "stopped: out of credit")
            said.append(f"{r.target_name}: stopped, {user.email} is out of credit")
            _tell(
                db,
                r,
                "Your rented GPU was stopped",
                f"Your {r.gpu} was given back because your credit ran out. "
                "Your work is saved; runs and serving are back on the shared GPU. Add credit to rent again.",
            )
    db.commit()
    return said


def out(db: Session, r: GpuRental) -> dict:
    now = datetime.now(UTC)
    start = r.ready_at
    end = r.ended_at or now
    hours = (end - (start if start.tzinfo else start.replace(tzinfo=UTC))).total_seconds() / 3600 if start else 0.0
    ms = db.get(MachineStatus, r.target_name)
    return {
        "id": str(r.id),
        "gpu": r.gpu,
        "vram_gb": round(r.vram_mib / 1024, 1),
        "location": r.location,
        "price_hourly_usd": r.price_hourly_usd,
        "status": r.status,
        "message": r.message,
        "target": r.target_name,
        "is_default": r.is_default,
        "busy": bool(ms and ms.busy_run_id),
        "created_at": r.created_at,
        "ready_at": r.ready_at,
        "ended_at": r.ended_at,
        "hours": round(hours, 3),
        "cost_usd": round(hours * r.price_hourly_usd, 2),
    }
