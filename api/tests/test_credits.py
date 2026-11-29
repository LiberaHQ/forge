"""Credits paid in USDC on Base: a fake Base node, real wallet signatures. Training needs credit and is charged,
runs stop when credit runs out, deposits are credited once and only to the wallet's owner."""

import json
import time

import httpx
import pytest
from eth_account import Account
from eth_account.messages import encode_defunct
from test_worker import CHAT, SETTINGS, FakeGPU  # noqa: F401

from forge_api import base_chain, db
from forge_api.models import Run
from forge_api.routers import access
from forge_api.settings import get_settings
from forge_worker.runner import Runner, claim_next

US = "0x" + "ab" * 20
USDC = base_chain.NETWORKS["mainnet"]["usdc"]


class FakeBase:
    """Just enough of a Base JSON-RPC node: blocks, receipts, logs."""

    def __init__(self):
        self.head = 1000
        self.txs: dict[str, dict] = {}

    def send(self, frm: str, usdc: float, to: str = US, block: int | None = None, token: str = USDC) -> str:
        tx = "0x" + f"{len(self.txs) + 1:064x}"
        log = {
            "address": token,
            "transactionHash": tx,
            "logIndex": "0x0",
            "blockNumber": hex(block or self.head),
            "topics": [base_chain.TRANSFER, "0x" + "0" * 24 + frm[2:].lower(), "0x" + "0" * 24 + to[2:].lower()],
            "data": hex(int(round(usdc * 10**6))),
        }
        self.txs[tx] = {"status": "0x1", "logs": [log], "blockNumber": log["blockNumber"]}
        return tx

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        m, p = body["method"], body["params"]
        if m == "eth_blockNumber":
            res = hex(self.head)
        elif m == "eth_getTransactionReceipt":
            res = self.txs.get(p[0])
        elif m == "eth_getLogs":
            f = p[0]
            lo, hi = int(f["fromBlock"], 16), int(f["toBlock"], 16)
            res = [
                lg
                for t in self.txs.values()
                for lg in t["logs"]
                if lo <= int(lg["blockNumber"], 16) <= hi
                and lg["address"] == f["address"]
                and lg["topics"][2] == f["topics"][2]
            ]
        else:
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "error": {"message": "unsupported"}})
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": res})


@pytest.fixture
def chain(monkeypatch):
    s = get_settings()
    for k, v in {
        "credits_enabled": True,
        "credit_exempt_admins": True,
        "credit_min_run_usd": 0.0,
        "credit_markup": 2.0,
        "credit_min_start_usd": 1.0,
        "credit_min_purchase_usd": 1.0,
        "usdc_deposit_address": US,
        "base_network": "mainnet",
        "base_confirmations": 10,
    }.items():
        monkeypatch.setattr(s, k, v)
    monkeypatch.setattr(access, "_limited", lambda request, per_hour=5: False)
    node = FakeBase()
    monkeypatch.setattr(base_chain, "_transport", httpx.MockTransport(node.handler))
    return node


def _customer(client, make_user, email="cus@example.com"):
    admin = make_user("boss@example.com", org=get_settings().default_org) if email == "cus@example.com" else None
    req = client.post("/v1/access-requests", json={"email": email}).json()
    boss = admin or {"Authorization": client.headers.get("x-boss", "")}
    k = client.post(
        f"/v1/org/access-requests/{req['id']}/approve", json={"workspace": "own", "issue_key": True}, headers=boss
    ).json()["key"]
    return admin, {"Authorization": f"Bearer {k}"}


def _link(client, h, acct) -> dict:
    ch = client.post("/v1/credits/wallets/challenge", json={"address": acct.address}, headers=h).json()
    sig = acct.sign_message(encode_defunct(text=ch["message"])).signature.hex()
    return client.post(
        "/v1/credits/wallets",
        json={"token": ch["token"], "message": ch["message"], "signature": "0x" + sig.removeprefix("0x")},
        headers=h,
    )


def test_link_wallet_deposit_and_credit(client, make_user, chain):
    admin, h = _customer(client, make_user)
    me = Account.create()
    info = client.get("/v1/credits", headers=h).json()
    assert info["usdc"]["deposit_address"] == US and info["usdc"]["chain_id"] == 8453 and info["balance_usd"] == 0

    # someone else can't link my wallet with their own signature
    other = Account.create()
    ch = client.post("/v1/credits/wallets/challenge", json={"address": me.address}, headers=h).json()
    bad = other.sign_message(encode_defunct(text=ch["message"])).signature.hex()
    assert (
        client.post(
            "/v1/credits/wallets", json={**ch, "signature": "0x" + bad.removeprefix("0x")}, headers=h
        ).status_code
        == 422
    )
    assert _link(client, h, me).status_code == 201

    tx = chain.send(me.address, 25.5)
    r = client.post("/v1/credits/deposits", json={"tx_hash": tx}, headers=h).json()
    assert r[0]["status"] == "pending" and r[0]["usdc"] == 25.5  # not enough confirmations yet
    assert client.get("/v1/credits", headers=h).json()["balance_usd"] == 0
    chain.head += 10
    with db.SessionLocal() as s:
        base_chain.scan(s)
        base_chain.scan(s)  # again: nothing new, nothing credited twice
    c = client.get("/v1/credits", headers=h).json()
    assert c["balance_usd"] == 25.5 and [e["kind"] for e in c["entries"]] == ["purchase"]
    assert client.post("/v1/credits/deposits", json={"tx_hash": tx}, headers=h).json()[0]["status"] == "credited"

    # the watcher finds deposits nobody claimed; wrong token or address is ignored
    chain.send(me.address, 4.0)
    chain.send(me.address, 99.0, token="0x" + "cd" * 20)
    chain.send(me.address, 99.0, to="0x" + "ef" * 20)
    chain.head += 10
    with db.SessionLocal() as s:
        assert base_chain.scan(s) == 1
    assert client.get("/v1/credits", headers=h).json()["balance_usd"] == 29.5


def test_unlinked_wallets_and_admin(client, make_user, chain):
    admin, h = _customer(client, make_user)
    stranger = Account.create()
    tx = chain.send(stranger.address, 10)
    chain.head += 20
    r = client.post("/v1/credits/deposits", json={"tx_hash": tx}, headers=h)
    assert r.status_code == 409 and "haven't linked" in r.json()["detail"]
    assert client.get("/v1/credits", headers=h).json()["balance_usd"] == 0
    assert _link(client, h, stranger).json()["earlier_deposits_found"] == 1  # proving it's yours credits it
    assert client.get("/v1/credits", headers=h).json()["balance_usd"] == 10

    third = Account.create()
    tx2 = chain.send(third.address, 7)
    chain.head += 20
    with db.SessionLocal() as s:
        base_chain.scan(s)
    deps = client.get("/v1/org/credits", headers=admin).json()["deposits"]
    unmatched = next(d for d in deps if d["tx_hash"] == tx2)
    assert unmatched["status"] == "unmatched" and unmatched["email"] is None
    uid = client.get("/v1/me", headers=h).json()["user_id"]
    client.post(f"/v1/org/credits/deposits/{unmatched['id']}/assign", json={"user_id": uid}, headers=admin)
    assert client.get("/v1/credits", headers=h).json()["balance_usd"] == 17
    small = chain.send(third.address, 0.5)
    _link(client, h, third)
    chain.head += 20
    r = client.post("/v1/credits/deposits", json={"tx_hash": small}, headers=h).json()
    assert r[0]["status"] == "too_small"
    assert client.post("/v1/credits/deposits", json={"tx_hash": "0x" + "9" * 64}, headers=h).status_code == 422
    assert client.get("/v1/org/credits", headers=h).status_code == 403


def test_training_needs_credit_and_is_charged(client, make_user, chain, tmp_path):
    admin, h = _customer(client, make_user)
    pid = client.post("/v1/projects", json={"name": "c"}, headers=h).json()["id"]
    d = client.post(f"/v1/projects/{pid}/datasets", json={"name": "wp", "kind": "train"}, headers=h).json()
    client.put(
        client.post(f"/v1/datasets/{d['id']}/upload", headers=h).json()["url"],
        content=(json.dumps(CHAT) + "\n").encode(),
    )
    client.post(f"/v1/datasets/{d['id']}/finalize", headers=h)
    uid = client.get("/v1/me", headers=h).json()["user_id"]
    spec = {"kind": "sft", "spec": {"model": "m", "dataset": "wp"}}
    assert client.post(f"/v1/projects/{pid}/runs", json=spec, headers=h).status_code == 402

    client.post("/v1/org/credits/grant", json={"user_id": uid, "usd": 5}, headers=admin)
    run = client.post(f"/v1/projects/{pid}/runs", json=spec, headers=h).json()
    pricey = SETTINGS.model_copy(update={"hourly_usd": 60.0})
    assert Runner(FakeGPU(tmp_path / "g"), pricey, sleep=lambda s: None).execute(claim_next()).value == "succeeded"
    with db.SessionLocal() as s:
        cost = s.get(Run, run["id"]).cost_estimate_usd
    c = client.get("/v1/credits", headers=h).json()
    charge = next(e for e in c["entries"] if e["kind"] == "charge")
    assert charge["usd"] == pytest.approx(-round(cost * 2, 2), abs=0.011)
    assert "(succeeded)" in charge["note"]
    assert not any(e["kind"] == "training" and e["run_id"] == run["id"] for e in c["entries"])
    with db.SessionLocal() as s:
        from forge_api.credits import meter_training

        meter_training(s, s.get(Run, run["id"]))
        s.commit()
    assert not any(
        e["kind"] == "training" and e["run_id"] == run["id"]
        for e in client.get("/v1/credits", headers=h).json()["entries"]
    )

    client.post("/v1/org/credits/grant", json={"user_id": uid, "usd": 1}, headers=admin)
    client.post(f"/v1/projects/{pid}/runs", json=spec, headers=h)
    gpu = FakeGPU(tmp_path / "g2", polls=50)
    broke = SETTINGS.model_copy(update={"hourly_usd": 1_000_000.0})
    assert Runner(gpu, broke, sleep=lambda s: time.sleep(0.01)).execute(claim_next()).value == "failed"
    assert gpu.killed
    own = client.post("/v1/projects", json={"name": "mine"}, headers=admin).json()["id"]  # owners don't pay
    assert (
        client.post(
            f"/v1/projects/{own}/runs", json={"kind": "sft", "spec": {"model": "m", "dataset": "x"}}, headers=admin
        ).status_code
        == 201
    )


def test_estimate_block_refund_and_alerts(client, make_user, chain, tmp_path, monkeypatch):
    from forge_api import credits, notify
    from forge_worker.provider import ProviderError

    sent = []
    monkeypatch.setattr(notify, "channels", lambda: ["webhook"])
    monkeypatch.setattr(notify, "_send", lambda *a: sent.append(a))
    monkeypatch.setattr(
        notify.threading, "Thread", lambda target, args, daemon: type("T", (), {"start": lambda self: target(*args)})()
    )
    s = get_settings()
    monkeypatch.setattr(s, "credit_exempt_admins", False)
    monkeypatch.setattr(s, "gpu_hourly_usd", 3.6)  # $0.001 a second

    admin, h = _customer(client, make_user)
    pid = client.post("/v1/projects", json={"name": "e"}, headers=h).json()["id"]
    d = client.post(f"/v1/projects/{pid}/datasets", json={"name": "wp", "kind": "train"}, headers=h).json()
    client.put(
        client.post(f"/v1/datasets/{d['id']}/upload", headers=h).json()["url"],
        content=("\n".join(json.dumps(CHAT) for _ in range(160)) + "\n").encode(),
    )
    client.post(f"/v1/datasets/{d['id']}/finalize", headers=h)
    uid = client.get("/v1/me", headers=h).json()["user_id"]
    client.post("/v1/org/credits/grant", json={"user_id": uid, "usd": 1.5}, headers=admin)

    # 160 rows / (2 x 8) = 10 steps; no history for model "m-1B": 40 s/step guess -> 490 s -> $0.49 GPU -> $0.98 credit
    spec = {"model": "m-1B", "dataset": "wp"}
    e = client.post(f"/v1/projects/{pid}/runs/estimate", json={"kind": "sft", "spec": spec}, headers=h).json()
    assert e["charged"] and e["estimate"]["steps"] == 10 and e["estimate"]["credit_usd"] == pytest.approx(0.98)
    assert e["blocked"] is None and "rough guess" in e["estimate"]["basis"]
    big = {**spec, "epochs": 4}  # 90 s + 40 x 40 s = $1.69 GPU, $3.38 credit; 75% of it > $1.50
    e = client.post(f"/v1/projects/{pid}/runs/estimate", json={"kind": "sft", "spec": big}, headers=h).json()
    assert e["blocked"] and "estimated at $3.38" in e["blocked"]
    r = client.post(f"/v1/projects/{pid}/runs", json={"kind": "sft", "spec": big}, headers=h)
    assert r.status_code == 402 and "estimated" in r.json()["detail"]

    # the GPU machine drops off mid-run: the person is charged and refunded in full
    class Flaky(FakeGPU):
        def is_alive(self, pid):
            if self.n >= 1:
                raise ProviderError("ssh connection failed: no route to host")
            time.sleep(0.1)  # some GPU time passes, so there is something to charge
            return super().is_alive(pid)

    run = client.post(f"/v1/projects/{pid}/runs", json={"kind": "sft", "spec": spec}, headers=h).json()
    pricey = SETTINGS.model_copy(update={"hourly_usd": 3600.0})
    assert Runner(Flaky(tmp_path / "f"), pricey, sleep=lambda s: None).execute(claim_next()).value == "failed"
    entries = [x for x in client.get("/v1/credits", headers=h).json()["entries"] if x["run_id"] == run["id"]]
    charge = next(x for x in entries if x["kind"] == "charge")
    refund = next(x for x in entries if x["kind"] == "refund")
    assert refund["usd"] == -charge["usd"] > 0
    assert any(a[0] == "run_refunded" for a in sent)

    # balance under $2 -> one low-credit alert, not a second one the same day
    with db.SessionLocal() as ses:
        assert credits.low_balance_sweep(ses) == 1
        assert credits.low_balance_sweep(ses) == 0
    assert any(a[0] == "credit_low" and a[1] == "cus@example.com" for a in sent)
    banner = client.get("/v1/credits", headers=h).json()
    assert banner["low_usd"] == 2.0 and banner["balance_usd"] < 2.0 and banner["alerts"] == ["webhook"]


def test_every_gpu_run_is_charged_and_history_is_live(client, make_user, chain, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from forge_api import credits
    from forge_api.models import RunKind, RunStatus
    from forge_api.services import transition

    s = get_settings()
    monkeypatch.setattr(s, "credit_min_run_usd", 0.05)
    monkeypatch.setattr(s, "gpu_hourly_usd", 3.6)  # $0.001 a second
    admin, h = _customer(client, make_user)
    uid = client.get("/v1/me", headers=h).json()["user_id"]
    pid = client.post("/v1/projects", json={"name": "gpu"}, headers=h).json()["id"]
    client.post("/v1/org/credits/grant", json={"user_id": uid, "usd": 5}, headers=admin)
    assert {"eval", "promote"} <= credits.kinds() and "grade" not in credits.kinds()

    now = datetime.now(UTC)
    with db.SessionLocal() as ses:
        # an eval in progress: its live row shows in the history as it runs
        ev = Run(
            project_id=pid,
            kind=RunKind.eval,
            spec={"model": "m"},
            user_id=uid,
            status=RunStatus.running,
            started_at=now - timedelta(seconds=30),
            cost_estimate_usd=0.2,
        )
        # a promotion reports no cost: 100 s on the GPU x $3.60/h = $0.10, x2 = $0.20
        pr = Run(
            project_id=pid,
            kind=RunKind.promote,
            spec={"model": "m"},
            user_id=uid,
            status=RunStatus.running,
            started_at=now - timedelta(seconds=100),
        )
        # a short eval costs the minimum
        tiny = Run(
            project_id=pid,
            kind=RunKind.eval,
            spec={"model": "m"},
            user_id=uid,
            status=RunStatus.running,
            started_at=now,
            cost_estimate_usd=0.0001,
        )
        ses.add_all([ev, pr, tiny])
        ses.flush()
        credits.meter_training(ses, ev)
        ses.commit()
        ev_id, pr_id, tiny_id = ev.id, pr.id, tiny.id

    hist = client.get("/v1/credits", headers=h).json()["entries"]
    live = next(e for e in hist if e["run_id"] == str(ev_id))
    assert live["kind"] == "eval" and live["live"] is True and live["status"] == "running" and live["usd"] == -0.4

    with db.SessionLocal() as ses:
        for rid in (ev_id, pr_id, tiny_id):
            transition(ses, ses.get(Run, rid), RunStatus.succeeded)
            ses.commit()
    hist = client.get("/v1/credits", headers=h).json()["entries"]
    charges = {e["run_id"]: e for e in hist if e["kind"] == "charge"}
    assert charges[str(ev_id)]["usd"] == -0.4 and charges[str(ev_id)]["status"] == "succeeded"
    assert charges[str(pr_id)]["usd"] == pytest.approx(-0.2, abs=0.011)
    assert charges[str(tiny_id)]["usd"] == -0.05
    assert not any(e["live"] for e in hist if e["run_id"] == str(ev_id))
