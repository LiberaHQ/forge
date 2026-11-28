"""Credits: balance, buying (card or crypto through Alchemy Pay), history, and admin grants.
Payment webhooks are public URLs; they're trusted only after their signature checks out (and, for crypto,
after the order is confirmed with Alchemy Pay's API). Crediting a payment happens once, however often a
webhook repeats."""

from __future__ import annotations

import secrets
import time
import uuid
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import alchemy
from ..credits import balance, exempt
from ..db import get_db
from ..models import CreditEntry, Payment, User
from ..security import current_user, is_limited
from ..settings import get_settings

router = APIRouter(prefix="/v1", tags=["credits"])


def _order_no() -> str:
    return f"{int(time.time() * 1000)}{secrets.randbelow(10**6):06d}"  # digits only (Alchemy Pay's rule)


def _methods() -> dict[str, bool]:
    s = get_settings()
    return {
        "card": bool(s.alchemy_ramp_app_id and s.alchemy_ramp_secret and s.alchemy_wallet_address),
        "crypto": bool(s.alchemy_crypto_app_id and s.alchemy_crypto_secret),
    }


def _entry(e: CreditEntry) -> dict:
    return {
        "id": e.id,
        "usd": e.cents / 100,
        "kind": e.kind,
        "note": e.note,
        "run_id": str(e.run_id) if e.run_id else None,
        "created_at": e.created_at,
    }


def _pay(p: Payment) -> dict:
    return {
        "id": str(p.id),
        "method": p.method,
        "usd": p.amount_cents / 100,
        "credited_usd": p.credited_cents / 100 if p.credited_cents is not None else None,
        "status": p.status,
        "checkout_url": p.checkout_url if p.status == "pending" else None,
        "created_at": p.created_at,
    }


@router.get("/credits")
def my_credits(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    s = get_settings()
    rows = db.scalars(
        select(CreditEntry).where(CreditEntry.user_id == user.id).order_by(CreditEntry.id.desc()).limit(100)
    )
    return {
        "enabled": s.credits_enabled,
        "exempt": exempt(user),
        "balance_usd": balance(db, user.id) / 100,
        "markup": s.credit_markup,
        "min_start_usd": s.credit_min_start_usd,
        "min_purchase_usd": s.credit_min_purchase_usd,
        "max_purchase_usd": s.credit_max_purchase_usd,
        "charged_kinds": sorted(k.strip() for k in s.credit_kinds.split(",") if k.strip()),
        "methods": _methods(),
        "entries": [_entry(e) for e in rows],
    }


class CheckoutIn(BaseModel):
    amount_usd: float = Field(gt=0)
    method: str = Field(pattern=r"^(card|crypto)$")


@router.post("/credits/checkout", status_code=201)
def checkout(body: CheckoutIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """Start a purchase: returns Alchemy Pay's page to pay on. Credit lands when they confirm the payment."""
    s = get_settings()
    if not _methods()[body.method]:
        raise HTTPException(503, f"paying by {body.method} isn't set up on this server yet")
    if not s.credit_min_purchase_usd <= body.amount_usd <= s.credit_max_purchase_usd:
        raise HTTPException(422, f"buy between ${s.credit_min_purchase_usd:.0f} and ${s.credit_max_purchase_usd:.0f}")
    amount = round(body.amount_usd, 2)
    order = _order_no()
    api = s.public_url.rstrip("/")
    redirect = f"{s.console_url.rstrip('/')}/credits?payment={order}"
    p = Payment(
        user_id=user.id,
        method=body.method,
        amount_cents=int(round(amount * 100)),
        merchant_order_no=order,
        provider="alchemy_ramp" if body.method == "card" else "alchemy_crypto",
    )
    if body.method == "card":
        p.checkout_url = alchemy.ramp_url(order, amount, user.email, f"{api}/v1/payments/alchemy/ramp", redirect)
    else:
        try:
            out = alchemy.crypto_create(order, amount, user.email, f"{api}/v1/payments/alchemy/crypto", redirect)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"couldn't start the crypto payment: {e}") from e
        p.provider_order_no, p.checkout_url = out.get("orderNo"), out.get("webUrl")
    db.add(p)
    db.commit()
    return _pay(p)


@router.get("/credits/payments")
def my_payments(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    rows = db.scalars(select(Payment).where(Payment.user_id == user.id).order_by(Payment.created_at.desc()).limit(100))
    return [_pay(p) for p in rows]


def _credit(db: Session, p: Payment, cents: int, detail: dict) -> None:
    """Mark paid and add credit, once."""
    p.detail = detail
    if p.status == "paid":
        return
    p.status, p.credited_cents = "paid", cents
    db.add(
        CreditEntry(
            user_id=p.user_id,
            cents=cents,
            kind="purchase",
            payment_id=p.id,
            note=f"{p.method} payment {p.merchant_order_no}",
        )
    )


@router.post("/credits/payments/{payment_id}/refresh")
def refresh(payment_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """Ask Alchemy Pay about a crypto payment (if its webhook didn't arrive)."""
    p = db.get(Payment, payment_id)
    if p is None or p.user_id != user.id:
        raise HTTPException(404, "payment not found")
    if p.method == "crypto" and p.status == "pending":
        _apply_crypto(db, p, alchemy.crypto_query(p.merchant_order_no))
        db.commit()
    return _pay(p)


# --- webhooks (public) ------------------------------------------------------------------------------


def _apply_crypto(db: Session, p: Payment, order: dict) -> None:
    status = str(order.get("orderStatus", ""))
    if status in ("COMPLETED", "DELAY_SUCCESS"):
        paid_cents = int(order.get("orderAmount") or 0)  # Alchemy Pay reports cents
        if paid_cents and paid_cents != p.amount_cents:
            p.status, p.detail = "failed", {**order, "forge_error": "amount mismatch"}
            return
        _credit(db, p, p.amount_cents, order)
    elif status in ("TIMEOUT", "FAILED", "DELAY_FAILED", "CLOSE") and p.status == "pending":
        p.status, p.detail = ("expired" if status == "TIMEOUT" else "failed"), order


@router.post("/payments/alchemy/crypto", response_class=PlainTextResponse)
async def crypto_webhook(request: Request, db: Session = Depends(get_db)) -> str:
    body = await request.json()
    if not alchemy.crypto_webhook_ok(body):
        raise HTTPException(401, "bad signature")
    p = db.scalar(
        select(Payment).where(
            Payment.provider == "alchemy_crypto", Payment.merchant_order_no == str(body.get("merchantOrderNo"))
        )
    )
    if p is None:
        return "success"  # not ours; stop retries
    try:
        order = alchemy.crypto_query(p.merchant_order_no)  # trust Alchemy Pay's API, not just the callback
    except Exception:  # noqa: BLE001
        raise HTTPException(502, "couldn't confirm the order; retry later") from None
    _apply_crypto(db, p, order)
    db.commit()
    return "success"


@router.post("/payments/alchemy/ramp", response_class=PlainTextResponse)
async def ramp_webhook(request: Request, db: Session = Depends(get_db)) -> str:
    body = await request.json()
    callback = f"{get_settings().public_url.rstrip('/')}/v1/payments/alchemy/ramp"
    if not alchemy.ramp_webhook_ok(request.headers.get("timestamp", ""), callback, body):
        raise HTTPException(401, "bad signature")
    p = db.scalar(
        select(Payment).where(
            Payment.provider == "alchemy_ramp", Payment.merchant_order_no == str(body.get("merchantOrderNo"))
        )
    )
    if p is None:
        return "success"
    s = get_settings()
    status = str(body.get("status", ""))
    p.provider_order_no = body.get("orderNo") or p.provider_order_no
    if status == "FINISHED":  # the USDT reached your wallet
        right_place = (
            str(body.get("address", "")).lower() == s.alchemy_wallet_address.lower()
            and str(body.get("crypto", "")).upper() == "USDT"
        )
        try:
            usdt = Decimal(str(body.get("cryptoQuantity", "0")))
        except InvalidOperation:
            usdt = Decimal(0)
        if not right_place or usdt <= 0:
            p.status, p.detail = "failed", {**body, "forge_error": "not delivered to the platform wallet"}
        else:
            _credit(db, p, int(usdt * 100), body)  # credit what arrived: 1 USDT = $1 of credit
    elif status == "PAY_FAIL" and p.status == "pending":
        p.status, p.detail = "failed", body
    else:
        p.detail = body
    db.commit()
    return "success"


# --- admins -------------------------------------------------------------------------------------------


def _admin(user: User = Depends(current_user)) -> User:
    if is_limited(user) or user.role not in ("owner", "admin") or user.org.name != get_settings().default_org:
        raise HTTPException(403, "only owners and admins of the main org manage credits")
    return user


@router.get("/org/credits")
def all_credits(user: User = Depends(_admin), db: Session = Depends(get_db)) -> dict:
    from .access import _managed_users

    people = _managed_users(db, user)
    rows = db.scalars(
        select(Payment).where(Payment.user_id.in_(list(people))).order_by(Payment.created_at.desc()).limit(200)
    )
    return {
        "people": [
            {
                "user_id": str(u.id),
                "email": u.email,
                "workspace": u.org.name,
                "exempt": exempt(u),
                "balance_usd": balance(db, u.id) / 100,
            }
            for u in people.values()
        ],
        "payments": [{**_pay(p), "email": people[p.user_id].email} for p in rows],
    }


class GrantIn(BaseModel):
    user_id: uuid.UUID
    usd: float = Field(ge=-100000, le=100000)
    note: str = Field(default="", max_length=500)


@router.post("/org/credits/grant")
def grant(body: GrantIn, user: User = Depends(_admin), db: Session = Depends(get_db)) -> dict:
    """Add credit (or take it away with a negative amount), e.g. a free trial or a refund."""
    from .access import _managed_users

    target = _managed_users(db, user).get(body.user_id)
    if target is None:
        raise HTTPException(404, "person not found")
    cents = int(round(body.usd * 100))
    if cents == 0:
        raise HTTPException(422, "amount must not be zero")
    db.add(
        CreditEntry(
            user_id=target.id,
            cents=cents,
            kind="grant" if cents > 0 else "adjust",
            note=body.note or ("granted" if cents > 0 else "adjusted"),
            created_by=user.email,
        )
    )
    db.commit()
    return {"user_id": str(target.id), "balance_usd": balance(db, target.id) / 100, "at": datetime.now(UTC)}
