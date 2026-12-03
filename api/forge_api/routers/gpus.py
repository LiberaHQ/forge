"""Rent a GPU of your own (from Vast.ai, never named to people), see it, give it back.
While it's yours, your workspace's runs and serving use it
and nobody else's do. See forge_api/rentals.py."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import rentals, vast
from ..db import get_db
from ..models import GpuRental, User
from ..security import current_user, is_limited
from ..settings import get_settings

router = APIRouter(prefix="/v1/gpus", tags=["gpus"])


def _member(user: User) -> None:
    if is_limited(user):
        raise HTTPException(403, "your access is limited; ask an admin of your workspace")


@router.get("/offers")
def list_offers(
    gpu: str | None = None,
    min_vram_gb: float | None = None,
    max_price: float | None = None,
    user: User = Depends(current_user),
) -> dict:
    s = get_settings()
    if not vast.enabled():
        return {"enabled": False, "offers": [], "why": "no GPUs are free right now"}
    _member(user)
    try:
        items = (
            rentals.offers(gpu=gpu, min_vram_gb=min_vram_gb, max_price=max_price)
            if gpu or min_vram_gb or max_price
            else rentals.catalog()  # the console's list: every kind of GPU free now, cheapest offer of each
        )
    except vast.VastError as e:
        print(f"listing GPUs: {e}", flush=True)
        raise HTTPException(502, "couldn't list GPUs right now; try again in a minute") from e
    return {
        "enabled": True,
        "offers": items,
        "prepay_hours": s.rental_prepay_hours,
        "start_timeout_min": s.rental_start_timeout_min,
        "disk_gb": s.vast_disk_gb,
    }


class RentIn(BaseModel):
    offer_id: int
    # what the list showed: when that exact machine is gone, the same GPU from another one is rented instead
    gpu: str | None = None
    vram_gb: float | None = None
    price_hourly_usd: float | None = None
    replace: bool = False  # switch: give back the workspace's current GPU once this one is rented


@router.post("/rent", status_code=201)
def rent(body: RentIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    _member(user)
    try:
        r = rentals.rent(db, user, body.offer_id, body.gpu, body.vram_gb, body.price_hourly_usd, body.replace)
    except rentals.RentalError as e:
        raise HTTPException(e.status, str(e)) from e
    return rentals.out(db, r)


@router.get("/rentals")
def list_rentals(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    rows = db.scalars(
        select(GpuRental).where(GpuRental.org_id == user.org_id).order_by(GpuRental.created_at.desc()).limit(20)
    ).all()
    current = next((r for r in rows if r.status in rentals.ACTIVE), None)
    return {
        "enabled": vast.enabled(),
        "current": rentals.out(db, current) if current else None,
        "past": [rentals.out(db, r) for r in rows if r is not current],
    }


@router.post("/rentals/{rental_id}/stop")
def stop(rental_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    r = db.get(GpuRental, rental_id)
    if r is None or r.org_id != user.org_id:
        raise HTTPException(404, "rental not found")
    if r.user_id != user.id and user.role not in ("owner", "admin"):
        raise HTTPException(403, "only the person who rented it or a workspace admin can stop it")
    rentals.stop(db, r, f"stopped by {user.email}")
    db.commit()
    return rentals.out(db, r)
