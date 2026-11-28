"""Alchemy Pay: On-Ramp for card payments (the card buys USDT sent to your wallet) and Crypto Payment for
crypto (USD-priced orders paid in USDT/USDC). Signing follows their docs:
  On-Ramp URL:      HMAC-SHA256(secret, timestamp + "GET" + "/index/rampPageBuy?" + sorted query), Base64
  On-Ramp webhook:  HMAC-SHA256(secret, timestamp + "POST" + callback path + sorted compact JSON body), Base64
  Crypto Payment:   SHA-512 of sorted "k=v&...&key=secret" (empty values left out), hex, upper case
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any
from urllib.parse import quote, urlencode, urlparse

import httpx

from .settings import get_settings

RAMP_PATH = "/index/rampPageBuy"


# --- On-Ramp (card) -------------------------------------------------------------------------------


def _hmac_b64(secret: str, content: str) -> str:
    return base64.b64encode(hmac.new(secret.encode(), content.encode(), hashlib.sha256).digest()).decode()


def ramp_url(merchant_order_no: str, amount_usd: float, email: str, callback_url: str, redirect_url: str) -> str:
    """The checkout page: the buyer pays amount_usd by card; USDT goes to your wallet address (locked)."""
    s = get_settings()
    params: dict[str, str] = {
        "appId": s.alchemy_ramp_app_id,
        "timestamp": str(int(time.time() * 1000)),
        "merchantOrderNo": merchant_order_no,
        "fiat": "USD",
        "fiatAmount": f"{amount_usd:.2f}",
        "crypto": "USDT",
        "network": s.alchemy_wallet_network,
        "address": s.alchemy_wallet_address,
        "email": email,
        "showTable": "buy",
        "callbackUrl": callback_url,
        "redirectUrl": redirect_url,
        "merchantName": "forge",
    }
    params = {k: v for k, v in params.items() if v}
    query = "&".join(f"{k}={params[k]}" for k in sorted(params))
    sign = _hmac_b64(s.alchemy_ramp_secret, params["timestamp"] + "GET" + RAMP_PATH + "?" + query)
    return f"{s.alchemy_ramp_url.rstrip('/')}{RAMP_PATH}?{urlencode(params)}&sign={quote(sign, safe='')}"


def ramp_webhook_ok(timestamp: str, callback_url: str, body: dict[str, Any]) -> bool:
    secret = get_settings().alchemy_ramp_secret
    if not secret or not timestamp:
        return False
    clean = {k: v for k, v in body.items() if k not in ("signature", "newSignature") and v not in (None, "")}
    content = (
        timestamp
        + "POST"
        + urlparse(callback_url).path
        + json.dumps(clean, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    )
    return hmac.compare_digest(_hmac_b64(secret, content), str(body.get("newSignature", "")))


# --- Crypto Payment (crypto) ----------------------------------------------------------------------


def crypto_sign(params: dict[str, Any], secret: str | None = None) -> str:
    secret = secret if secret is not None else get_settings().alchemy_crypto_secret
    items = sorted((k, v) for k, v in params.items() if k != "sign" and v not in (None, ""))
    text = "&".join(f"{k}={v}" for k, v in items) + f"&key={secret}"
    return hashlib.sha512(text.encode()).hexdigest().upper()


def crypto_webhook_ok(body: dict[str, Any]) -> bool:
    if not get_settings().alchemy_crypto_secret:
        return False
    return hmac.compare_digest(crypto_sign(body), str(body.get("sign", "")).upper())


def _crypto_post(path: str, body: dict[str, Any], transport: httpx.BaseTransport | None = None) -> dict:
    s = get_settings()
    body = {**body, "appId": s.alchemy_crypto_app_id}
    body["sign"] = crypto_sign(body)
    with httpx.Client(timeout=30, transport=transport) as c:
        r = c.post(f"{s.alchemy_crypto_url.rstrip('/')}{path}", json=body)
    data = r.json()
    if r.status_code >= 400 or not data.get("success", False):
        raise RuntimeError(f"Alchemy Pay: {data.get('msg') or data.get('error') or r.status_code}")
    return data.get("model") or {}


def crypto_create(
    merchant_order_no: str,
    amount_usd: float,
    email: str,
    callback_url: str,
    redirect_url: str,
    transport: httpx.BaseTransport | None = None,
) -> dict:
    """A USD-priced order the buyer pays in USDT/USDC. Returns {"orderNo", "webUrl"}."""
    s = get_settings()
    return _crypto_post(
        "/open/api/payment/V2",
        {
            "merchantOrderNo": merchant_order_no,
            "orderAmount": f"{amount_usd:.2f}",
            "payCurrency": "USD",
            "userId": email,
            "paymentTokens": s.alchemy_crypto_tokens,
            "redirectURL": redirect_url,
            "callbackURL": callback_url,
            "expiredTime": "3600",
            "orderModel": "ORDER",
        },
        transport,
    )


def crypto_query(merchant_order_no: str, transport: httpx.BaseTransport | None = None) -> dict:
    return _crypto_post("/open/api/payment/query", {"merchantOrderNo": merchant_order_no}, transport)
