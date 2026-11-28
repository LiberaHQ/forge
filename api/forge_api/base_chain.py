"""USDC on Base, read straight from the chain over JSON-RPC (no keys, nothing to custody).

Deposits are USDC Transfer events to FORGE_USDC_DEPOSIT_ADDRESS. A deposit counts for whoever linked the sending
wallet (they proved it's theirs by signing a message). It's credited once, after FORGE_BASE_CONFIRMATIONS blocks.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import ChainCursor, CreditEntry, Deposit, User, Wallet
from .settings import get_settings

NETWORKS = {
    "mainnet": {
        "chain_id": 8453,
        "rpc": "https://mainnet.base.org",
        "usdc": "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913",
        "explorer": "https://basescan.org",
        "name": "Base",
    },
    "sepolia": {
        "chain_id": 84532,
        "rpc": "https://sepolia.base.org",
        "usdc": "0x036cbd53842c5426634e7929541ec2318f3dcf7e",
        "explorer": "https://sepolia.basescan.org",
        "name": "Base Sepolia (testnet)",
    },
}
TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"  # Transfer(address,address,uint256)
USDC_DECIMALS = 6
_transport: httpx.BaseTransport | None = None  # tests plug a fake node in here


class ChainError(RuntimeError):
    pass


def net() -> dict:
    s = get_settings()
    n = dict(NETWORKS.get(s.base_network, NETWORKS["mainnet"]))
    if s.base_rpc_url:
        n["rpc"] = s.base_rpc_url
    return n


def deposit_address() -> str:
    return get_settings().usdc_deposit_address.lower()


def enabled() -> bool:
    a = deposit_address()
    return len(a) == 42 and a.startswith("0x")


def rpc(method: str, params: list) -> Any:
    try:
        with httpx.Client(timeout=20, transport=_transport) as c:
            r = c.post(net()["rpc"], json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
        data = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise ChainError(f"Base node unreachable: {e.__class__.__name__}") from e
    if "error" in data:
        raise ChainError(f"Base node error: {data['error'].get('message', data['error'])}")
    return data.get("result")


def _topic_address(addr: str) -> str:
    return "0x" + "0" * 24 + addr.lower().removeprefix("0x")


def transfers_to_us(logs: list[dict]) -> list[dict]:
    """USDC transfers to the deposit address in a list of logs."""
    usdc, to = net()["usdc"], _topic_address(deposit_address())
    out = []
    for lg in logs:
        t = lg.get("topics") or []
        if lg.get("address", "").lower() != usdc or len(t) < 3 or t[0].lower() != TRANSFER or t[2].lower() != to:
            continue
        out.append(
            {
                "tx_hash": lg["transactionHash"].lower(),
                "log_index": int(lg["logIndex"], 16),
                "block": int(lg["blockNumber"], 16),
                "from": "0x" + t[1][-40:].lower(),
                "units": int(lg.get("data") or "0x0", 16),
            }
        )
    return out


def latest_block() -> int:
    return int(rpc("eth_blockNumber", []), 16)


def _credit(db: Session, d: Deposit) -> None:
    if d.status == "credited" or d.user_id is None:
        return
    s = get_settings()
    if d.amount_units < int(s.credit_min_purchase_usd * 10**USDC_DECIMALS):
        d.status = "too_small"
        return
    cents = d.amount_units // 10**4  # 6 decimals -> cents (rounded down)
    d.status, d.credited_at = "credited", datetime.now(UTC)
    db.add(
        CreditEntry(
            user_id=d.user_id,
            cents=cents,
            kind="purchase",
            deposit_id=d.id,
            note=f"USDC on {net()['name']}: {d.tx_hash[:10]}…",
        )
    )


def record(db: Session, t: dict, head: int) -> Deposit:
    """Save a transfer (once) and credit it when it's from a linked wallet and deep enough."""
    d = db.scalar(select(Deposit).where(Deposit.tx_hash == t["tx_hash"], Deposit.log_index == t["log_index"]))
    if d is None:
        w = db.scalar(select(Wallet).where(Wallet.address == t["from"]))
        d = Deposit(
            tx_hash=t["tx_hash"],
            log_index=t["log_index"],
            network=get_settings().base_network,
            block=t["block"],
            from_address=t["from"],
            amount_units=t["units"],
            user_id=w.user_id if w else None,
            status="pending" if w else "unmatched",
        )
        db.add(d)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            return db.scalar(
                select(Deposit).where(Deposit.tx_hash == t["tx_hash"], Deposit.log_index == t["log_index"])
            )
    if d.status == "pending" and head - d.block + 1 >= get_settings().base_confirmations:
        _credit(db, d)
    return d


def claim(db: Session, user: User, tx_hash: str) -> list[Deposit]:
    """Someone points at a transaction they sent: read it from the chain and credit what's theirs."""
    receipt = rpc("eth_getTransactionReceipt", [tx_hash])
    if receipt is None:
        raise ChainError("transaction not found yet; wait a few seconds and try again")
    if receipt.get("status") != "0x1":
        raise ChainError("that transaction failed on chain")
    found = transfers_to_us(receipt.get("logs") or [])
    if not found:
        raise ChainError(f"no USDC transfer to {deposit_address()} in that transaction")
    head = latest_block()
    out = [record(db, t, head) for t in found]
    db.commit()
    return out


def scan(db: Session, max_blocks: int = 2000) -> int:
    """Read new USDC transfers to us from the chain (the worker calls this). Returns how many were found."""
    if not enabled():
        return 0
    s = get_settings()
    head = latest_block()
    safe = head - s.base_confirmations + 1
    key = f"usdc:{s.base_network}:{deposit_address()}"
    cur = db.get(ChainCursor, key)
    if cur is None:  # start near now; older deposits can still be claimed by tx hash
        cur = ChainCursor(name=key, block=max(0, safe - 1000))
        db.add(cur)
        db.commit()
    n = 0
    start = cur.block + 1
    while start <= safe:
        end = min(safe, start + max_blocks - 1)
        logs = rpc(
            "eth_getLogs",
            [
                {
                    "fromBlock": hex(start),
                    "toBlock": hex(end),
                    "address": net()["usdc"],
                    "topics": [TRANSFER, None, _topic_address(deposit_address())],
                }
            ],
        )
        for t in transfers_to_us(logs or []):
            record(db, t, head)
            n += 1
        cur.block = end
        db.commit()
        start = end + 1
    # pending ones (claimed early) that are now deep enough
    for d in db.scalars(select(Deposit).where(Deposit.status == "pending")):
        if head - d.block + 1 >= s.base_confirmations:
            _credit(db, d)
    db.commit()
    return n


def link_wallet_credits(db: Session, user_id, address: str) -> int:
    """A newly linked wallet's earlier deposits (proved now to be this person's) are credited."""
    n = 0
    for d in db.scalars(select(Deposit).where(Deposit.from_address == address, Deposit.status == "unmatched")):
        d.user_id, d.status = user_id, "pending"
        n += 1
    return n
