"""Credits: training needs credit and is charged, runs stop when it runs out, card and crypto purchases through a
fake Alchemy Pay with real signatures, idempotent webhooks, admin grants, owners exempt."""

import json
import time
from urllib.parse import parse_qs, urlparse

import pytest
from test_worker import CHAT, SETTINGS, FakeGPU  # noqa: F401

from forge_api import alchemy, db
from forge_api.models import Run
from forge_api.routers import access
from forge_api.settings import get_settings
from forge_worker.runner import Runner, claim_next


@pytest.fixture
def credits_on(monkeypatch):
    s = get_settings()
    for k, v in {
        "credits_enabled": True,
        "credit_markup": 2.0,
        "credit_min_start_usd": 1.0,
        "public_url": "http://testserver",
        "alchemy_ramp_app_id": "ramp-app",
        "alchemy_ramp_secret": "ramp-secret",
        "alchemy_wallet_address": "TWallet123",
        "alchemy_wallet_network": "TRX",
        "alchemy_crypto_app_id": "cp-app",
        "alchemy_crypto_secret": "cp-secret",
    }.items():
        monkeypatch.setattr(s, k, v)
    monkeypatch.setattr(access, "_limited", lambda request, per_hour=5: False)
    return s


def _customer(client, make_user):
    admin = make_user("boss@example.com", org=get_settings().default_org)
    req = client.post("/v1/access-requests", json={"email": "cus@example.com"}).json()
    k = client.post(
        f"/v1/org/access-requests/{req['id']}/approve", json={"workspace": "own", "issue_key": True}, headers=admin
    ).json()["key"]
    h = {"Authorization": f"Bearer {k}"}
    pid = client.post("/v1/projects", json={"name": "c"}, headers=h).json()["id"]
    d = client.post(f"/v1/projects/{pid}/datasets", json={"name": "wp", "kind": "train"}, headers=h).json()
    client.put(
        client.post(f"/v1/datasets/{d['id']}/upload", headers=h).json()["url"],
        content=(json.dumps(CHAT) + "\n").encode(),
    )
    client.post(f"/v1/datasets/{d['id']}/finalize", headers=h)
    me = client.get("/v1/me", headers=h).json()
    return admin, h, pid, me["user_id"]


def test_training_needs_credit_and_is_charged(client, make_user, credits_on, tmp_path):
    admin, h, pid, uid = _customer(client, make_user)
    spec = {"kind": "sft", "spec": {"model": "m", "dataset": "wp"}}
    r = client.post(f"/v1/projects/{pid}/runs", json=spec, headers=h)
    assert r.status_code == 402 and "buy credit" in r.json()["detail"]
    assert client.get("/v1/credits", headers=h).json()["balance_usd"] == 0

    assert (
        client.post(
            "/v1/org/credits/grant", json={"user_id": uid, "usd": 5, "note": "trial"}, headers=admin
        ).status_code
        == 200
    )
    run = client.post(f"/v1/projects/{pid}/runs", json=spec, headers=h).json()
    assert (
        Runner(FakeGPU(tmp_path / "g"), SETTINGS.model_copy(update={"hourly_usd": 60.0}), sleep=lambda s: None)
        .execute(claim_next())
        .value
        == "succeeded"
    )
    with db.SessionLocal() as s:
        cost = s.get(Run, run["id"]).cost_estimate_usd
    c = client.get("/v1/credits", headers=h).json()
    charge = next(e for e in c["entries"] if e["kind"] == "charge")
    assert charge["usd"] == pytest.approx(-round(cost * 2, 2), abs=0.011) and c["balance_usd"] == pytest.approx(
        5 + charge["usd"]
    )
    # owners of the main org don't pay
    own_pid = client.post("/v1/projects", json={"name": "mine"}, headers=admin).json()["id"]
    assert (
        client.post(
            f"/v1/projects/{own_pid}/runs", json={"kind": "sft", "spec": {"model": "m", "dataset": "x"}}, headers=admin
        ).status_code
        == 201
    )


def test_run_stops_when_credit_runs_out(client, make_user, credits_on, tmp_path):
    admin, h, pid, uid = _customer(client, make_user)
    client.post("/v1/org/credits/grant", json={"user_id": uid, "usd": 1.0}, headers=admin)
    run = client.post(
        f"/v1/projects/{pid}/runs", json={"kind": "sft", "spec": {"model": "m", "dataset": "wp"}}, headers=h
    ).json()
    gpu = FakeGPU(tmp_path / "g", polls=50)
    pricey = SETTINGS.model_copy(update={"hourly_usd": 1_000_000.0})  # any time at all costs more than $1
    assert Runner(gpu, pricey, sleep=lambda s: time.sleep(0.01)).execute(claim_next()).value == "failed"
    got = client.get(f"/v1/runs/{run['id']}", headers=h).json()
    assert "out of credit" in got["error"] and gpu.killed


def test_crypto_purchase(client, make_user, credits_on, monkeypatch):
    admin, h, pid, uid = _customer(client, make_user)
    orders = {}

    def fake_create(order_no, amount, email, callback, redirect, transport=None):
        orders[order_no] = {
            "orderStatus": "PROCESSING",
            "orderAmount": str(int(amount * 100)),
            "merchantOrderNo": order_no,
        }
        assert callback == "http://testserver/v1/payments/alchemy/crypto"
        return {"orderNo": "AP" + order_no, "webUrl": f"https://crypto-payment.alchemypay.org?orderNum={order_no}"}

    monkeypatch.setattr(alchemy, "crypto_create", fake_create)
    monkeypatch.setattr(alchemy, "crypto_query", lambda order_no, transport=None: orders[order_no])
    assert client.post("/v1/credits/checkout", json={"amount_usd": 2, "method": "crypto"}, headers=h).status_code == 422
    p = client.post("/v1/credits/checkout", json={"amount_usd": 20, "method": "crypto"}, headers=h).json()
    assert p["status"] == "pending" and p["checkout_url"].startswith("https://crypto-payment")
    order_no = next(iter(orders))

    hook = {"merchantOrderNo": order_no, "orderStatus": "COMPLETED", "orderAmount": "2000", "payCryptoCurrency": "USDT"}
    hook["sign"] = alchemy.crypto_sign(hook, "cp-secret")
    assert client.post("/v1/payments/alchemy/crypto", json={**hook, "sign": "BAD"}).status_code == 401
    r = client.post("/v1/payments/alchemy/crypto", json=hook)  # signed, but Alchemy Pay's API still says PROCESSING
    assert r.text == "success" and client.get("/v1/credits", headers=h).json()["balance_usd"] == 0
    orders[order_no]["orderStatus"] = "COMPLETED"
    for _ in range(2):  # repeated webhooks credit once
        client.post("/v1/payments/alchemy/crypto", json=hook)
    c = client.get("/v1/credits", headers=h).json()
    assert c["balance_usd"] == 20 and [e["kind"] for e in c["entries"]] == ["purchase"]
    assert client.get("/v1/credits/payments", headers=h).json()[0]["status"] == "paid"


def test_card_purchase_via_ramp(client, make_user, credits_on):
    admin, h, pid, uid = _customer(client, make_user)
    p = client.post("/v1/credits/checkout", json={"amount_usd": 25, "method": "card"}, headers=h).json()
    url = urlparse(p["checkout_url"])
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert url.netloc == "ramptest.alchemypay.org" and url.path == "/index/rampPageBuy"
    assert (
        q["address"] == "TWallet123"
        and q["fiatAmount"] == "25.00"
        and q["crypto"] == "USDT"
        and q["appId"] == "ramp-app"
    )
    # the URL signature matches Alchemy Pay's rule
    params = {k: v for k, v in q.items() if k != "sign"}
    query = "&".join(f"{k}={params[k]}" for k in sorted(params))
    assert q["sign"] == alchemy._hmac_b64("ramp-secret", params["timestamp"] + "GET" + alchemy.RAMP_PATH + "?" + query)

    def signed(body, ts="1727431167633"):
        content = (
            ts
            + "POST"
            + "/v1/payments/alchemy/ramp"
            + json.dumps({k: v for k, v in body.items() if v not in (None, "")}, sort_keys=True, separators=(",", ":"))
        )
        return {**body, "newSignature": alchemy._hmac_b64("ramp-secret", content)}, {"timestamp": ts}

    body = {
        "merchantOrderNo": q["merchantOrderNo"],
        "status": "PAY_SUCCESS",
        "crypto": "USDT",
        "address": "TWallet123",
        "cryptoQuantity": "24.1",
        "orderNo": "R1",
    }
    b, hd = signed(body)
    assert client.post("/v1/payments/alchemy/ramp", json={**b, "cryptoQuantity": "999"}, headers=hd).status_code == 401
    client.post("/v1/payments/alchemy/ramp", json=b, headers=hd)
    assert client.get("/v1/credits", headers=h).json()["balance_usd"] == 0  # paid, but not delivered yet
    b, hd = signed({**body, "status": "FINISHED"})
    client.post("/v1/payments/alchemy/ramp", json=b, headers=hd)
    client.post("/v1/payments/alchemy/ramp", json=b, headers=hd)
    assert client.get("/v1/credits", headers=h).json()["balance_usd"] == 24.1  # what reached the wallet, once
    elsewhere, hd = signed({**body, "merchantOrderNo": "x", "status": "FINISHED", "address": "TSomeoneElse"})
    assert client.post("/v1/payments/alchemy/ramp", json=elsewhere, headers=hd).text == "success"
    people = client.get("/v1/org/credits", headers=admin).json()
    assert any(p["email"] == "cus@example.com" and p["balance_usd"] == 24.1 for p in people["people"])
    assert client.get("/v1/org/credits", headers=h).status_code == 403
