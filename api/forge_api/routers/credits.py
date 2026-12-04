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
from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import chains, notify
from ..credits import balance, exempt
from ..db import get_db
from ..models import CreditEntry, Deposit, User, Wallet
from ..security import current_user, is_limited
from ..settings import get_settings

router = APIRouter(prefix="/v1", tags=["credits"])
ADDRESS = re.compile(r"^0x[0-9a-fA-F]{40}$")
TX = re.compile(r"^(0x[0-9a-fA-F]{64}|[1-9A-HJ-NP-Za-km-z]{60,100})$")  # EVM hash or Solana signature
NODE_STALE_SECONDS = 60


def _entry(
    e: CreditEntry,
    run_status: dict | None = None,
    serving_live: bool = False,
    gpus_live=(),
    inference_live: bool = False,
) -> dict:
    """status: the run's state for run charges; live: the amount is still growing (a run in progress, the serving
    machine up today, or a deployment that can still accept requests today)."""
    today = date.today().isoformat()
    ref = e.ref or ""
    live = (
        ref.startswith("training:")
        or (ref.startswith("serving:") and ref.endswith(today) and serving_live)
        or (ref.startswith("inference:") and ref.endswith(today) and inference_live)
        or ref in gpus_live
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
    from ..models import Deployment, DeploymentStatus, Project, Run, ServingNode
    from ..serving_switch import deployment_on, node_id_for_deployment

    ids = {e.run_id for e in rows if e.run_id}
    statuses = {r.id: r.status.value for r in db.scalars(select(Run).where(Run.id.in_(ids)))} if ids else {}
    node = db.get(ServingNode, "default")
    serving = bool(node and node.desired and node.healthy)
    from ..models import GpuRental

    gpus = {f"gpu:{i}" for i in db.scalars(select(GpuRental.id).where(GpuRental.status.in_(("ready", "stopping"))))}
    today = date.today().isoformat()
    inference_refs = {
        e.ref
        for e in rows
        if e.kind == "inference" and e.ref and e.ref.startswith("inference:") and e.ref.endswith(today)
    }
    deployment_ids = set()
    for ref in inference_refs:
        parts = ref.split(":")
        if len(parts) != 3:
            continue
        try:
            deployment_ids.add(uuid.UUID(parts[1]))
        except ValueError:
            continue

    inference_live: set[str] = set()
    if deployment_ids:
        now = datetime.now(UTC)
        deployments = db.execute(
            select(Deployment, Project)
            .join(Project, Project.id == Deployment.project_id)
            .where(Deployment.id.in_(deployment_ids))
        )
        for deployment, project in deployments:
            if (
                deployment.status != DeploymentStatus.ready
                or not deployment_on(db, deployment)
            ):
                continue
            node_id = node_id_for_deployment(db, deployment, project.org_id)
            model_node = db.get(ServingNode, node_id)
            if (
                model_node is None
                or not model_node.healthy
                or not model_node.url
                or model_node.heartbeat_at is None
            ):
                continue
            heartbeat = model_node.heartbeat_at
            heartbeat = heartbeat.replace(tzinfo=UTC) if heartbeat.tzinfo is None else heartbeat.astimezone(UTC)
            if (now - heartbeat).total_seconds() <= NODE_STALE_SECONDS:
                inference_live.add(f"inference:{deployment.id}:{today}")

    return [_entry(e, statuses, serving, gpus, e.ref in inference_live) for e in rows]


def _dep(d: Deposit) -> dict:
    c = chains.for_deposit(d)
    return {
        "id": str(d.id),
        "tx_hash": d.tx_hash,
        "from": d.from_address,
        "amount": d.amount_units / 10 ** c["decimals"],
        "usdc": d.amount_units / 10 ** c["decimals"],  # older name for amount
        "symbol": c["symbol"],
        "chain": d.chain,
        "chain_name": c["name"],
        "status": d.status,
        "block": d.block,
        "network": d.network,
        "created_at": d.created_at,
        "url": chains.tx_url(c, d.tx_hash),
    }


def _chain_out(c: dict) -> dict:
    return {
        "key": c["key"],
        "kind": c["kind"],
        "name": c["name"],
        "symbol": c["symbol"],
        "token": c["token"],
        "decimals": c["decimals"],
        "chain_id": c.get("chain_id"),
        "deposit_address": c["deposit_address"],
        "confirmations": c.get("confirmations"),
        "explorer": c["explorer"],
        "cluster": c.get("cluster"),
        # what a browser wallet needs to add the network (public RPC, never this server's private one)
        "public_rpc": chains.CHAINS[chains.network()][c["key"]]["rpc"],
    }


def _gpu_prices(db: Session) -> list[float]:
    """What the GPUs in the pool cost per hour (the default machine and every compute target), lowest first."""
    from ..models import ComputeTarget

    prices = {get_settings().gpu_hourly_usd, *db.scalars(select(ComputeTarget.hourly_usd))}
    return sorted(p for p in prices if p and p > 0)


@router.get("/credits")
def my_credits(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    s = get_settings()
    on = chains.chains()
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
            "training": f"GPU cost per hour + {round((s.credit_markup - 1) * 100, 1):g}% platform fee",
            "platform_fee_pct": round((s.credit_markup - 1) * 100, 1),
            "gpu_hourly_usd": _gpu_prices(db),
            "min_run_usd": s.credit_min_run_usd,
            "deploy_usd": s.credit_deploy_usd,
            "per_mtok_usd": s.credit_per_mtok_usd,
            "serving_hour_usd": s.credit_serving_hour_usd,
        },
        "network": chains.network(),
        "default_chain": on[0]["key"] if on else None,
        "chains": [_chain_out(c) for c in on],
        "wallets": [{"address": w.address, "kind": w.kind} for w in wallets],
        "deposits": [_dep(d) for d in deps],
        "entries": _entries(db, list(rows)),
    }


# --- linking a wallet ---------------------------------------------------------------------------------


def _mac(data: str) -> str:
    key = hashlib.sha256(b"forge-wallet-link:" + get_settings().master_key.encode()).digest()
    return base64.urlsafe_b64encode(hmac.new(key, data.encode(), hashlib.sha256).digest()).decode().rstrip("=")


class ChallengeIn(BaseModel):
    address: str = Field(min_length=32, max_length=64)
    kind: str = Field(default="evm", pattern=r"^(evm|solana)$")  # an EVM wallet works on every EVM chain


@router.post("/credits/wallets/challenge")
def challenge(body: ChallengeIn, user: User = Depends(current_user)) -> dict:
    """The message to sign with the wallet (personal_sign on EVM, signMessage on Solana). Valid for 10 minutes."""
    if body.kind == "evm" and not ADDRESS.match(body.address):
        raise HTTPException(422, "not an EVM address (0x followed by 40 hex characters)")
    if body.kind == "solana" and not chains.is_solana_address(body.address):
        raise HTTPException(422, "not a Solana address")
    addr = chains.wallet_key(body.kind, body.address)
    if addr in (chains.evm_address(), chains.solana_address()):
        raise HTTPException(
            422,
            "that's Ancore's deposit address, not yours: link the wallet you send from (switch account in your wallet)",
        )
    issued = int(time.time())
    message = chains.link_message(user.email, addr, issued)
    data = {"u": str(user.id), "a": addr, "k": body.kind, "t": issued}
    token = base64.urlsafe_b64encode(json.dumps(data).encode()).decode()
    return {"message": message, "token": f"{token}.{_mac(token)}"}


class LinkIn(BaseModel):
    token: str
    message: str
    signature: str = Field(min_length=64, max_length=200)  # 0x hex (EVM), or hex/base58 ed25519 (Solana)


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
    kind = data.get("k", "evm")
    if kind == "solana":
        if not chains.verify_solana(addr, body.message, body.signature):
            raise HTTPException(422, "the signature isn't from that wallet")
    else:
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
        db.add(Wallet(user_id=user.id, address=addr, kind=kind))
    n = chains.link_wallet_credits(db, user.id, addr)
    db.commit()
    if n:
        for d in db.scalars(select(Deposit).where(Deposit.from_address == addr, Deposit.status == "pending")):
            chains._credit(db, d)  # they were already settled when the watcher saw them
        db.commit()
    return {"address": addr, "kind": kind, "earlier_deposits_found": n}


@router.delete("/credits/wallets/{address}", status_code=204)
def unlink_wallet(address: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    w = db.scalar(select(Wallet).where(Wallet.address.in_([address, address.lower()]), Wallet.user_id == user.id))
    if w is None:
        raise HTTPException(404, "wallet not found")
    db.delete(w)
    db.commit()
    return Response(status_code=204)


# --- deposits ---------------------------------------------------------------------------------------


class ClaimIn(BaseModel):
    tx_hash: str = Field(pattern=TX.pattern)
    chain: str | None = None  # robinhood, ethereum, base or solana; left out: the default chain (or Solana)


@router.post("/credits/deposits")
def claim_deposit(body: ClaimIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    """Point at your transaction; it's read from the chain and credited once the chain has settled it."""
    on = chains.chains()
    if not on:
        raise HTTPException(503, "deposits aren't set up on this server")
    try:
        deps = chains.claim(db, body.chain, body.tx_hash)
    except chains.ChainError as e:
        raise HTTPException(422, str(e)) from e
    for d in deps:
        if d.user_id not in (None, user.id):
            raise HTTPException(409, "that transfer belongs to another account")
    out = [_dep(d) for d in deps]
    loose = next((d for d in deps if d.status == "unmatched"), None)
    if loose is not None:
        c = chains.for_deposit(loose)
        raise HTTPException(
            409,
            f"found {loose.amount_units / 10 ** c['decimals']:g} {c['symbol']} on {c['name']}, sent from "
            f"{loose.from_address}, a wallet that isn't linked to your account. Link that wallet (connect it and "
            "sign) and it's credited right away.",
        )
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
    chains._credit(db, d)  # it was already settled when the watcher saw it
    db.commit()
    return _dep(d)
