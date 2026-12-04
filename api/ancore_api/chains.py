"""Stablecoin deposits on several chains, read straight from each chain over JSON-RPC (no keys, nothing to custody).

- Robinhood Chain: USDG (the default)
- Ethereum, Base: USDC
- Solana: USDC (SPL)

A deposit is a token transfer to the server's deposit address on that chain (ANCORE_EVM_DEPOSIT_ADDRESS for the EVM
chains, ANCORE_SOLANA_DEPOSIT_ADDRESS for Solana). It counts for whoever linked the sending wallet (they proved it's
theirs by signing a message), is credited once, and only after the chain has settled it: enough blocks on EVM chains,
"finalized" on Solana. 1 token = $1 of credit.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import ChainCursor, CreditEntry, Deposit, Wallet
from .settings import get_settings

TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"  # Transfer(address,address,uint256)
_transport: httpx.BaseTransport | None = None  # tests plug a fake node in here

# Per network mode. A chain with token None isn't available in that mode.
CHAINS: dict[str, dict[str, dict[str, Any]]] = {
    "mainnet": {
        "robinhood": {
            "kind": "evm",
            "name": "Robinhood Chain",
            "chain_id": 4663,
            "symbol": "USDG",
            "decimals": 6,
            "token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",  # docs.robinhood.com/chain/contracts
            "rpc": "https://rpc.mainnet.chain.robinhood.com",
            "explorer": "https://robinhoodchain.blockscout.com",
            "confirmations": 20,
        },
        "ethereum": {
            "kind": "evm",
            "name": "Ethereum",
            "chain_id": 1,
            "symbol": "USDC",
            "decimals": 6,
            "token": "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48",
            "rpc": "https://ethereum-rpc.publicnode.com",
            "explorer": "https://etherscan.io",
            "confirmations": 12,
        },
        "base": {
            "kind": "evm",
            "name": "Base",
            "chain_id": 8453,
            "symbol": "USDC",
            "decimals": 6,
            "token": "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913",
            "rpc": "https://base-rpc.publicnode.com",
            "explorer": "https://basescan.org",
            "confirmations": 10,
        },
        "solana": {
            "kind": "solana",
            "name": "Solana",
            "symbol": "USDC",
            "decimals": 6,
            "token": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
            "rpc": "https://api.mainnet-beta.solana.com",
            "explorer": "https://solscan.io",
            "cluster": "",
        },
    },
    "testnet": {
        "robinhood": {
            "kind": "evm",
            "name": "Robinhood Chain testnet",
            "chain_id": 46630,
            "symbol": "USDG",
            "decimals": 6,
            "token": None,  # Robinhood lists no testnet USDG
            "rpc": "https://rpc.testnet.chain.robinhood.com",
            "explorer": "https://explorer.testnet.chain.robinhood.com",
            "confirmations": 20,
        },
        "ethereum": {
            "kind": "evm",
            "name": "Ethereum Sepolia (testnet)",
            "chain_id": 11155111,
            "symbol": "USDC",
            "decimals": 6,
            "token": "0x1c7d4b196cb0c7b01d743fbc6116a902379c7238",
            "rpc": "https://ethereum-sepolia-rpc.publicnode.com",
            "explorer": "https://sepolia.etherscan.io",
            "confirmations": 12,
        },
        "base": {
            "kind": "evm",
            "name": "Base Sepolia (testnet)",
            "chain_id": 84532,
            "symbol": "USDC",
            "decimals": 6,
            "token": "0x036cbd53842c5426634e7929541ec2318f3dcf7e",
            "rpc": "https://sepolia.base.org",
            "explorer": "https://sepolia.basescan.org",
            "confirmations": 10,
        },
        "solana": {
            "kind": "solana",
            "name": "Solana devnet",
            "symbol": "USDC",
            "decimals": 6,
            "token": "4zMMC9srt5Ri5X14GAgXhaHii3GnPAEERYPJgZJDncDU",
            "rpc": "https://api.devnet.solana.com",
            "explorer": "https://solscan.io",
            "cluster": "devnet",
        },
    },
}
ORDER = ["robinhood", "ethereum", "base", "solana"]


class ChainError(RuntimeError):
    pass


# --- configuration ------------------------------------------------------------------------------------------------


def network() -> str:
    return "testnet" if get_settings().chain_network.lower() in ("testnet", "sepolia", "devnet") else "mainnet"


def evm_address() -> str:
    s = get_settings()
    return (s.evm_deposit_address or s.usdc_deposit_address).strip().lower()


def solana_address() -> str:
    return get_settings().solana_deposit_address.strip()


def chain(key: str, mode: str | None = None) -> dict | None:
    """A chain's settings (with this server's RPC override, confirmations and deposit address), or None."""
    base = CHAINS[mode or network()].get(key)
    if base is None:
        return None
    s = get_settings()
    c = {**base, "key": key}
    override = getattr(s, f"rpc_{key}", "") or (s.base_rpc_url if key == "base" else "")
    if override:
        c["rpc"] = override
    conf = getattr(s, f"{key}_confirmations", None)
    if conf and c["kind"] == "evm":
        c["confirmations"] = conf
    c["deposit_address"] = solana_address() if c["kind"] == "solana" else evm_address()
    return c


def _valid(c: dict) -> bool:
    a = c["deposit_address"]
    if not c.get("token") or not a:
        return False
    return (len(a) == 42 and a.startswith("0x")) if c["kind"] == "evm" else 32 <= len(a) <= 44


def chains() -> list[dict]:
    """The chains this server takes deposits on, in ANCORE_CREDIT_CHAINS order (the default first)."""
    s = get_settings()
    wanted = [k.strip().lower() for k in s.credit_chains.split(",") if k.strip()]
    out = [c for k in wanted if k in ORDER and (c := chain(k)) and _valid(c)]
    d = default_key()
    return sorted(out, key=lambda c: c["key"] != d)


def default_key() -> str:
    return get_settings().default_chain.strip().lower() or "robinhood"


def enabled() -> bool:
    return bool(chains())


def tx_url(c: dict, tx: str) -> str:
    if c["kind"] == "solana":
        return f"{c['explorer']}/tx/{tx}" + (f"?cluster={c['cluster']}" if c.get("cluster") else "")
    return f"{c['explorer']}/tx/{tx}"


def for_deposit(d: Deposit) -> dict:
    """The chain a stored deposit came from (older Base Sepolia deposits included)."""
    mode = "testnet" if d.network in ("testnet", "sepolia", "devnet") else "mainnet"
    return chain(d.chain or "base", mode) or chain("base", mode)


# --- JSON-RPC -----------------------------------------------------------------------------------------------------


def rpc(c: dict, method: str, params: list) -> Any:
    try:
        with httpx.Client(timeout=20, transport=_transport) as h:
            r = h.post(c["rpc"], json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
        data = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise ChainError(f"{c['name']} node unreachable: {e.__class__.__name__}") from e
    if "error" in data:
        err = data["error"]
        raise ChainError(f"{c['name']} node error: {err.get('message', err) if isinstance(err, dict) else err}")
    return data.get("result")


# --- saving and crediting -------------------------------------------------------------------------------------------


def _credit(db: Session, d: Deposit) -> None:
    if d.status == "credited" or d.user_id is None:
        return
    c = for_deposit(d)
    dec = c["decimals"]
    if d.amount_units < int(get_settings().credit_min_purchase_usd * 10**dec):
        d.status = "too_small"
        return
    cents = d.amount_units * 100 // 10**dec  # rounded down to a cent
    d.status, d.credited_at = "credited", datetime.now(UTC)
    db.add(
        CreditEntry(
            user_id=d.user_id,
            cents=cents,
            kind="purchase",
            deposit_id=d.id,
            note=f"{c['symbol']} on {c['name']}: {d.tx_hash[:10]}…",
        )
    )


def _settled(c: dict, d: Deposit, head: int | None) -> bool:
    if c["kind"] == "solana":
        return True  # only finalized transactions are read
    return head is not None and head - d.block + 1 >= c["confirmations"]


def record(db: Session, c: dict, t: dict, head: int | None) -> Deposit:
    """Save a transfer (once) and credit it when it's from a linked wallet and settled."""
    d = db.scalar(select(Deposit).where(Deposit.tx_hash == t["tx_hash"], Deposit.log_index == t["log_index"]))
    if d is None:
        w = db.scalar(select(Wallet).where(Wallet.address == t["from"], Wallet.kind == c["kind"]))
        d = Deposit(
            tx_hash=t["tx_hash"],
            log_index=t["log_index"],
            chain=c["key"],
            network=network(),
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
    if d.status == "pending" and _settled(c, d, head):
        _credit(db, d)
    return d


def link_wallet_credits(db: Session, user_id, address: str) -> int:
    """A newly linked wallet's earlier deposits (proved now to be this person's) are credited on the next pass."""
    n = 0
    for d in db.scalars(select(Deposit).where(Deposit.from_address == address, Deposit.status == "unmatched")):
        d.user_id, d.status = user_id, "pending"
        n += 1
    return n


# --- EVM chains -----------------------------------------------------------------------------------------------------


def _topic(addr: str) -> str:
    return "0x" + "0" * 24 + addr.lower().removeprefix("0x")


def evm_transfers(c: dict, logs: list[dict]) -> list[dict]:
    """Token transfers to our deposit address in a list of logs."""
    token, to = c["token"].lower(), _topic(c["deposit_address"])
    out = []
    for lg in logs:
        t = lg.get("topics") or []
        if lg.get("address", "").lower() != token or len(t) < 3 or t[0].lower() != TRANSFER or t[2].lower() != to:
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


def evm_head(c: dict) -> int:
    return int(rpc(c, "eth_blockNumber", []), 16)


def evm_claim(db: Session, c: dict, tx_hash: str) -> list[Deposit]:
    receipt = rpc(c, "eth_getTransactionReceipt", [tx_hash])
    if receipt is None:
        raise ChainError(f"transaction not found on {c['name']} yet; wait a few seconds and try again")
    if receipt.get("status") != "0x1":
        raise ChainError("that transaction failed on chain")
    found = evm_transfers(c, receipt.get("logs") or [])
    if not found:
        raise ChainError(f"no {c['symbol']} transfer to {c['deposit_address']} in that transaction")
    head = evm_head(c)
    out = [record(db, c, t, head) for t in found]
    db.commit()
    return out


def evm_scan(db: Session, c: dict, max_blocks: int = 200, max_calls: int = 20) -> int:
    head = evm_head(c)
    safe = head - c["confirmations"] + 1
    key = f"{c['key']}:{network()}:{c['token']}:{c['deposit_address']}"
    cur = db.get(ChainCursor, key)
    if cur is None:  # start near now; older deposits can still be claimed by transaction hash
        cur = ChainCursor(name=key, block=max(0, safe - 1000))
        db.add(cur)
        db.commit()
    n, start, calls = 0, cur.block + 1, 0
    while start <= safe and calls < max_calls:  # catch up a bit at a time; the next pass continues
        end = min(safe, start + max_blocks - 1)
        logs = rpc(
            c,
            "eth_getLogs",
            [
                {
                    "fromBlock": hex(start),
                    "toBlock": hex(end),
                    "address": c["token"],
                    "topics": [TRANSFER, None, _topic(c["deposit_address"])],
                }
            ],
        )
        for t in evm_transfers(c, logs or []):
            record(db, c, t, head)
            n += 1
        cur.block, start, calls = end, end + 1, calls + 1
        db.commit()
    for d in db.scalars(select(Deposit).where(Deposit.status == "pending", Deposit.chain == c["key"])):
        if _settled(c, d, head):
            _credit(db, d)
    db.commit()
    return n


# --- Solana -----------------------------------------------------------------------------------------------------------

B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def b58decode(s: str) -> bytes:
    n = 0
    for ch in s:
        i = B58.find(ch)
        if i < 0:
            raise ValueError("not base58")
        n = n * 58 + i
    body = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    return b"\0" * (len(s) - len(s.lstrip("1"))) + body


def is_solana_address(s: str) -> bool:
    try:
        return 32 <= len(s) <= 44 and len(b58decode(s)) == 32
    except ValueError:
        return False


def verify_solana(address: str, message: str, signature: str) -> bool:
    """An ed25519 signature (hex or base58) of message by this Solana wallet."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        sig = (
            bytes.fromhex(signature.removeprefix("0x"))
            if len(signature.removeprefix("0x")) == 128  # 64 bytes as hex; base58 is about 88 characters
            else b58decode(signature)
        )
        Ed25519PublicKey.from_public_bytes(b58decode(address)).verify(sig, message.encode())
        return True
    except (InvalidSignature, ValueError):
        return False


def sol_token_accounts(c: dict) -> list[str]:
    """Our deposit wallet's token accounts for this mint (people's wallets send to these)."""
    res = rpc(c, "getTokenAccountsByOwner", [c["deposit_address"], {"mint": c["token"]}, {"encoding": "jsonParsed"}])
    return [a["pubkey"] for a in (res or {}).get("value", [])]


def sol_transfer(c: dict, sig: str, tx: dict | None) -> dict | None:
    """What a finalized transaction moved into our deposit wallet: who sent it and how much (token units)."""
    if not tx or (tx.get("meta") or {}).get("err") is not None:
        return None
    meta = tx["meta"]
    change: dict[str, int] = {}
    for side, sign in (("preTokenBalances", -1), ("postTokenBalances", 1)):
        for b in meta.get(side) or []:
            if b.get("mint") != c["token"]:
                continue
            owner = b.get("owner") or ""
            change[owner] = change.get(owner, 0) + sign * int((b.get("uiTokenAmount") or {}).get("amount") or 0)
    got = change.get(c["deposit_address"], 0)
    if got <= 0:
        return None
    senders = sorted(((v, k) for k, v in change.items() if v < 0 and k != c["deposit_address"]))
    return {
        "tx_hash": sig,
        "log_index": 0,
        "block": int(tx.get("slot") or 0),
        "from": senders[0][1] if senders else "",
        "units": got,
    }


def _sol_tx(c: dict, sig: str) -> dict | None:
    return rpc(
        c,
        "getTransaction",
        [sig, {"encoding": "jsonParsed", "commitment": "finalized", "maxSupportedTransactionVersion": 0}],
    )


def sol_claim(db: Session, c: dict, sig: str) -> list[Deposit]:
    tx = _sol_tx(c, sig)
    if tx is None:
        raise ChainError("transaction not found or not finalized yet (about 15 seconds); try again shortly")
    t = sol_transfer(c, sig, tx)
    if t is None:
        raise ChainError(f"no {c['symbol']} transfer to {c['deposit_address']} in that transaction")
    d = record(db, c, t, None)
    db.commit()
    return [d]


def sol_scan(db: Session, c: dict) -> int:
    n = 0
    owner_key = f"solana:{network()}:{c['deposit_address']}"
    watch = db.get(ChainCursor, owner_key)
    if watch is None:  # the slot we started watching at; older deposits can still be claimed by signature
        watch = ChainCursor(name=owner_key, block=int(rpc(c, "getSlot", [{"commitment": "finalized"}]) or 0))
        db.add(watch)
        db.commit()
    for acct in sol_token_accounts(c):  # none until the wallet first receives USDC (the sender creates it)
        key = f"solana:{network()}:{acct}"
        cur = db.get(ChainCursor, key)
        if cur is None:
            cur = ChainCursor(name=key, block=watch.block)
            db.add(cur)
        sigs = rpc(c, "getSignaturesForAddress", [acct, {"limit": 100, "commitment": "finalized"}]) or []
        newest = cur.block
        for s in reversed(sigs):  # oldest first
            slot = s.get("slot") or 0
            if slot < cur.block or s.get("err") is not None:
                continue
            if db.scalar(select(Deposit.id).where(Deposit.tx_hash == s["signature"])):
                continue  # seen on an earlier pass
            t = sol_transfer(c, s["signature"], _sol_tx(c, s["signature"]))
            if t is not None:
                record(db, c, t, None)
                n += 1
            newest = max(newest, slot)
        cur.block = newest
        db.commit()
    for d in db.scalars(select(Deposit).where(Deposit.status == "pending", Deposit.chain == c["key"])):
        _credit(db, d)
    db.commit()
    return n


# --- what the API and worker call -----------------------------------------------------------------------------------


def claim(db: Session, key: str | None, tx: str) -> list[Deposit]:
    """Credit a transaction someone points at. The watcher may have recorded it already (on any chain); an EVM hash
    is looked up on the chain picked first, then on the other EVM chains, so picking the wrong tab doesn't matter."""
    on = chains()
    solana = not tx.startswith("0x")
    tx = tx if solana else tx.lower()
    seen = db.scalars(select(Deposit).where(Deposit.tx_hash == tx)).all()
    if seen:
        for d in seen:
            if d.status == "pending" and (c := for_deposit(d)) and c["kind"] == "solana":
                _credit(db, d)
        db.commit()
        return list(seen)
    if solana:
        c = next((x for x in on if x["kind"] == "solana"), None)
        if c is None:
            raise ChainError("Solana deposits aren't set up on this server")
        return sol_claim(db, c, tx)
    evm = [x for x in on if x["kind"] == "evm"]
    order = sorted(evm, key=lambda x: x["key"] != key)
    if not order:
        raise ChainError("EVM deposits aren't set up on this server")
    misses = []
    for c in order:
        try:
            return evm_claim(db, c, tx)
        except ChainError as e:
            misses.append((c, str(e)))
    names = ", ".join(c["name"] for c, _ in misses)
    unreachable = [m for _, m in misses if "unreachable" in m or "node error" in m]
    if unreachable:
        raise ChainError(f"couldn't find that transaction on {names} ({unreachable[0]}); try again in a minute")
    real = [m for _, m in misses if "not found" not in m]
    raise ChainError(real[0] if real else f"transaction not found on {names} yet; wait a few seconds and try again")


def scan(db: Session) -> dict[str, int | str]:
    """Read new deposits on every chain (the worker calls this). A chain that fails doesn't stop the others."""
    out: dict[str, int | str] = {}
    for c in chains():
        try:
            out[c["key"]] = sol_scan(db, c) if c["kind"] == "solana" else evm_scan(db, c)
        except ChainError as e:
            db.rollback()
            out[c["key"]] = str(e)
    return out


def wallet_key(kind: str, address: str) -> str:
    return address.lower() if kind == "evm" else address


def link_message(email: str, address: str, issued: int) -> str:
    return (
        f"Link this wallet to Ancore account {email}.\n"
        f"Wallet: {address}\nIssued: {issued}\n"
        "Signing is free and doesn't send a transaction."
    )
