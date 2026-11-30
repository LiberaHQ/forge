"""Credits: balance, history, paying in USDC on Base, and admin grants.

Paying: link a wallet (sign a message with it), then send USDC on Base to the deposit address. The chain is the
receipt: the worker reads transfers to the address, and anyone can point at their transaction to be credited
sooner. Only transfers from wallets you linked count for you."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import base_chain, notify
from ..credits import balance, exempt
from ..db import get_db
from ..models import CreditEntry, Deposit, User, Wallet
from ..security import current_user, is_limited
from ..settings import get_settings

router = APIRouter(prefix="/v1", tags=["credits"])
ADDRESS = re.compile(r"^0x[0-9a-fA-F]{40}$")
TX = re.compile(r"^0x[0-9a-fA-F]{64}$")


def _entry(e: CreditEntry, run_status: dict | None = None, serving_live: bool = False) -> dict:
    """status: the run's state for run charges; live: the amount is still growing (a run in progress, the serving
    machine up today, today's requests)."""
    today = date.today().isoformat()
    ref = e.ref or ""
    live = (
        ref.startswith("training:")
        or (ref.startswith("serving:") and ref.endswith(today) and serving_live)
        or (ref.startswith("inference:") and ref.endswith(today))
    )
    return {
        "id": e.id,
        "usd": e.cents / 100,
        "kind": e.kind,
        "note": e.note,
        "run_id": str(e.run_id) if e.run_id else None,
        "status": (run_status or {}).get(e.run_id),
        "live": live,
        "updated": e.qty if live and not ref.startswith("training:") else None,
        "created_at": e.created_at,
    }


def _entries(db: Session, rows: list[CreditEntry]) -> list[dict]:
    from ..models import Run, ServingNode

    ids = {e.run_id for e in rows if e.run_id}
    statuses = {r.id: r.status.value for r in db.scalars(select(Run).where(Run.id.in_(ids)))} if ids else {}
    node = db.get(ServingNode, "default")
    serving = bool(node and node.desired and node.healthy)
    return [_entry(e, statuses, serving) for e in rows]


def _dep(d: Deposit) -> dict:
    return {
        "id": str(d.id),
        "tx_hash": d.tx_hash,
        "from": d.from_address,
        "usdc": d.amount_units / 10**6,
        "status": d.status,
        "block": d.block,
        "network": d.network,
        "created_at": d.created_at,
        "url": f"{base_chain.net()['explorer']}/tx/{d.tx_hash}",
    }


@router.get("/credits")
def my_credits(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    s = get_settings()
    n = base_chain.net()
    rows = db.scalars(
        select(CreditEntry).where(CreditEntry.user_id == user.id).order_by(CreditEntry.id.desc()).limit(100)
    )
    wallets = db.scalars(select(Wallet).where(Wallet.user_id == user.id).order_by(Wallet.created_at))
    deps = db.scalars(select(Deposit).where(Deposit.user_id == user.id).order_by(Deposit.created_at.desc()).limit(50))
    return {
        "enabled": s.credits_enabled,
        "exempt": exempt(user),
        "balance_usd": balance(db, user.id) / 100,
        "markup": s.credit_markup,
        "min_start_usd": s.credit_min_start_usd,
        "min_deposit_usd": s.credit_min_purchase_usd,
        "low_usd": s.credit_low_usd,
        "alerts": notify.channels(),
        "charged_kinds": sorted(k.strip() for k in s.credit_kinds.split(",") if k.strip()),
        "prices": {
            "training": f"GPU cost x {s.credit_markup:g}",
            "min_run_usd": s.credit_min_run_usd,
            "deploy_usd": s.credit_deploy_usd,
            "per_mtok_usd": s.credit_per_mtok_usd,
            "serving_hour_usd": s.credit_serving_hour_usd,
        },
        "usdc": {
            "enabled": base_chain.enabled(),
            "network": s.base_network,
            "network_name": n["name"],
            "chain_id": n["chain_id"],
            "token": n["usdc"],
            "deposit_address": base_chain.deposit_address() or None,
            "confirmations": s.base_confirmations,
            "explorer": n["explorer"],
        },
        "wallets": [w.address for w in wallets],
        "deposits": [_dep(d) for d in deps],
        "entries": _entries(db, list(rows)),
    }


# --- linking a wallet ---------------------------------------------------------------------------------


def _mac(data: str) -> str:
    key = hashlib.sha256(b"forge-wallet-link:" + get_settings().master_key.encode()).digest()
    return base64.urlsafe_b64encode(hmac.new(key, data.encode(), hashlib.sha256).digest()).decode().rstrip("=")


class ChallengeIn(BaseModel):
    address: str = Field(pattern=ADDRESS.pattern)


@router.post("/credits/wallets/challenge")
def challenge(body: ChallengeIn, user: User = Depends(current_user)) -> dict:
    """The message to sign with the wallet (personal_sign). Valid for 10 minutes."""
    addr = body.address.lower()
    issued = int(time.time())
    message = (
        f"Link this wallet to ancore account {user.email}.\n"
        f"Wallet: {addr}\nIssued: {issued}\n"
        "Signing is free and doesn't send a transaction."
    )
    token = base64.urlsafe_b64encode(json.dumps({"u": str(user.id), "a": addr, "t": issued}).encode()).decode()
    return {"message": message, "token": f"{token}.{_mac(token)}"}


class LinkIn(BaseModel):
    token: str
    message: str
    signature: str = Field(pattern=r"^0x[0-9a-fA-F]+$")


@router.post("/credits/wallets", status_code=201)
def link_wallet(body: LinkIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    from eth_account import Account
    from eth_account.messages import encode_defunct

    try:
        token, mac = body.token.rsplit(".", 1)
        data = json.loads(base64.urlsafe_b64decode(token + "==="))
    except (ValueError, json.JSONDecodeError) as e:
        raise HTTPException(422, "bad link token") from e
    if not hmac.compare_digest(mac, _mac(token)) or data["u"] != str(user.id):
        raise HTTPException(422, "bad link token")
    if time.time() - data["t"] > 600:
        raise HTTPException(422, "the link request expired; start again")
    addr = data["a"]
    if f"Wallet: {addr}\nIssued: {data['t']}" not in body.message or user.email not in body.message:
        raise HTTPException(422, "the signed message doesn't match the request")
    try:
        signer = Account.recover_message(encode_defunct(text=body.message), signature=body.signature).lower()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(422, "couldn't read the signature") from e
    if signer != addr:
        raise HTTPException(422, "the signature isn't from that wallet")
    taken = db.scalar(select(Wallet).where(Wallet.address == addr))
    if taken is not None and taken.user_id != user.id:
        raise HTTPException(409, "that wallet is linked to another account")
    if taken is None:
        db.add(Wallet(user_id=user.id, address=addr))
    n = base_chain.link_wallet_credits(db, user.id, addr)
    db.commit()
    if n and base_chain.enabled():
        try:
            base_chain.scan(db)
        except base_chain.ChainError:
            pass  # the worker will credit them on its next pass
    return {"address": addr, "earlier_deposits_found": n}


@router.delete("/credits/wallets/{address}", status_code=204)
def unlink_wallet(address: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    w = db.scalar(select(Wallet).where(Wallet.address == address.lower(), Wallet.user_id == user.id))
    if w is None:
        raise HTTPException(404, "wallet not found")
    db.delete(w)
    db.commit()
    return Response(status_code=204)


# --- deposits ---------------------------------------------------------------------------------------


class ClaimIn(BaseModel):
    tx_hash: str = Field(pattern=TX.pattern)


@router.post("/credits/deposits")
def claim_deposit(body: ClaimIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    """Point at your USDC transaction; it's read from the chain and credited once it has enough confirmations."""
    if not base_chain.enabled():
        raise HTTPException(503, "USDC deposits aren't set up on this server")
    try:
        deps = base_chain.claim(db, user, body.tx_hash.lower())
    except base_chain.ChainError as e:
        raise HTTPException(422, str(e)) from e
    for d in deps:
        if d.user_id not in (None, user.id):
            raise HTTPException(409, "that transfer belongs to another account")
    out = [_dep(d) for d in deps]
    if any(d.status == "unmatched" for d in deps):
        raise HTTPException(409, "sent from a wallet you haven't linked: link that wallet and it's credited")
    return out


# --- admins ---------------------------------------------------------------------------------------------


def _admin(user: User = Depends(current_user)) -> User:
    if is_limited(user) or user.role not in ("owner", "admin") or user.org.name != get_settings().default_org:
        raise HTTPException(403, "only owners and admins of the main org manage credits")
    return user


@router.get("/org/credits")
def all_credits(user: User = Depends(_admin), db: Session = Depends(get_db)) -> dict:
    from .access import _managed_users

    people = _managed_users(db, user)
    deps = db.scalars(select(Deposit).order_by(Deposit.created_at.desc()).limit(200))
    emails = {u.id: u.email for u in people.values()}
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
        "deposits": [{**_dep(d), "email": emails.get(d.user_id)} for d in deps],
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
    return {"user_id": str(target.id), "balance_usd": balance(db, target.id) / 100}


class AssignIn(BaseModel):
    user_id: uuid.UUID


@router.post("/org/credits/deposits/{deposit_id}/assign")
def assign(deposit_id: uuid.UUID, body: AssignIn, user: User = Depends(_admin), db: Session = Depends(get_db)) -> dict:
    """Credit a deposit from an unlinked wallet to someone (after you've checked it's theirs)."""
    from .access import _managed_users

    d = db.get(Deposit, deposit_id)
    target = _managed_users(db, user).get(body.user_id)
    if d is None or target is None:
        raise HTTPException(404, "deposit or person not found")
    if d.status != "unmatched":
        raise HTTPException(409, f"the deposit is {d.status}")
    d.user_id, d.status = target.id, "pending"
    base_chain._credit(db, d)  # it was already past the confirmations when the watcher saw it
    db.commit()
    return _dep(d)
