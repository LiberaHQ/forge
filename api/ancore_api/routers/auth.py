"""Sign in with Google for the console.

Flow: the console sends the browser to /v1/auth/google/start -> Google -> /v1/auth/google/callback.
The callback checks the CSRF state, exchanges the code, verifies Google's ID token, and (for an
allowed email) creates a short-lived session key that the console keeps like an API key. The key
travels back in the URL fragment, which browsers never send to servers or put in logs.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode, urlparse

import httpx
from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import ApiKey, Org, User
from ..security import current_user, hash_key, new_api_key
from ..settings import get_settings

router = APIRouter(prefix="/v1/auth", tags=["auth"])
GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
COOKIE = "ancore_oauth"
SESSION_PREFIX = "session:"


def _secret() -> bytes:
    return hashlib.sha256(b"forge-oauth-state:" + get_settings().master_key.encode()).digest()


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _sign(data: dict) -> str:
    body = _b64(json.dumps(data, separators=(",", ":")).encode())
    return f"{body}.{_b64(hmac.new(_secret(), body.encode(), hashlib.sha256).digest())}"


def _unsign(token: str) -> dict | None:
    body, _, mac = token.partition(".")
    if not hmac.compare_digest(mac, _b64(hmac.new(_secret(), body.encode(), hashlib.sha256).digest())):
        return None
    data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    return data if data.get("exp", 0) > time.time() else None


def _callback_url() -> str:
    return f"{get_settings().public_url.rstrip('/')}/v1/auth/google/callback"


def _safe_next(path: str | None) -> str:
    """Only same-site paths, so the login can't be bounced to another website."""
    if not path or not path.startswith("/") or path.startswith("//") or urlparse(path).netloc:
        return "/projects"
    return path


def _to_console(fragment: dict | None = None, error: str | None = None) -> RedirectResponse:
    url = f"{get_settings().console_url.rstrip('/')}/login"
    if error:
        url += "?" + urlencode({"error": error})
    if fragment:
        url += "#" + urlencode(fragment)
    r = RedirectResponse(url, status_code=303)
    r.delete_cookie(COOKIE, path="/v1/auth")
    return r


@router.get("/config")
def config() -> dict:
    """What the login page should offer."""
    s = get_settings()
    return {
        "api_key": True,
        "google": bool(s.login_sso and s.google_client_id and s.google_client_secret),
        "sso": bool(s.login_sso and s.oidc_issuer and s.oidc_client_id and s.oidc_client_secret),
        "sso_name": s.oidc_name,
        "access_requests": s.access_requests,
    }


@router.get("/google/start")
def google_start(next: str | None = None):
    s = get_settings()
    if not s.login_sso:
        return _to_console(error="Sign-in with Google is turned off: sign in with an API key")
    if not (s.google_client_id and s.google_client_secret):
        return _to_console(error="Google sign-in is not configured on the server")
    nonce = secrets.token_urlsafe(24)
    state = _sign({"n": nonce, "next": _safe_next(next), "exp": int(time.time()) + 600})
    params = {
        "client_id": s.google_client_id,
        "redirect_uri": _callback_url(),
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "prompt": "select_account",
    }
    r = RedirectResponse(f"{GOOGLE_AUTH}?{urlencode(params)}", status_code=303)
    r.set_cookie(COOKIE, nonce, max_age=600, httponly=True, samesite="lax", path="/v1/auth")
    return r


def exchange_code(code: str) -> dict:
    """Swap the authorization code for tokens (separate so tests can fake Google)."""
    s = get_settings()
    r = httpx.post(
        GOOGLE_TOKEN,
        data={
            "code": code,
            "client_id": s.google_client_id,
            "client_secret": s.google_client_secret,
            "redirect_uri": _callback_url(),
            "grant_type": "authorization_code",
        },
        timeout=20,
    )
    r.raise_for_status()
    return r.json()


def verify_id_token(token: str) -> dict:
    """Check the ID token's signature, audience, issuer and expiry with Google's public keys."""
    from google.auth.transport import requests as grequests
    from google.oauth2 import id_token

    return id_token.verify_oauth2_token(token, grequests.Request(), get_settings().google_client_id)


@router.get("/google/callback")
def google_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    db: Session = Depends(get_db),
):
    if error:
        return _to_console(error=f"Google sign-in was cancelled ({error})")
    data = _unsign(state or "")
    if not data or not code or not hmac.compare_digest(request.cookies.get(COOKIE, ""), data.get("n", "")):
        return _to_console(error="Sign-in expired or came from another browser. Try again.")
    try:
        claims = verify_id_token(exchange_code(code)["id_token"])
    except (httpx.HTTPError, KeyError, ValueError) as e:
        return _to_console(error=f"Google sign-in failed: {e.__class__.__name__}")
    if not claims.get("email_verified"):
        return _to_console(error="Google says this email is not verified")
    return sign_in(db, str(claims.get("email", "")), str(claims.get("name", "")), "google", data["next"])


def sign_in(db: Session, email: str, name: str, via: str, next_path: str, sso: bool = False) -> RedirectResponse:
    """Who may sign in: existing active members, invited emails, ANCORE_ALLOWED_EMAILS, and (for SSO) anyone your
    identity provider vouches for. New people join the invite's org (or the default org) with its role."""
    from ..models import Invite

    email = email.strip().lower()
    allowed = {e.strip().lower() for e in get_settings().allowed_emails.split(",") if e.strip()}
    user = db.scalar(select(User).where(User.email == email))
    invite = db.scalar(select(Invite).where(Invite.email == email, Invite.accepted_at.is_(None)))
    if user is not None and not user.active:
        return _to_console(error=f"{email}'s account is deactivated")
    if user is None and invite is None and email not in allowed and not sso:
        return _to_console(error=f"{email or 'This account'} is not allowed to sign in to this Ancore")
    if user is None:
        if invite is not None:
            org_id, role = invite.org_id, invite.role
            invite.accepted_at = datetime.now(UTC)
        else:  # first sign-in: join the default org so the existing projects are there
            org = db.scalar(select(Org).where(Org.name == get_settings().default_org)) or Org(
                name=get_settings().default_org
            )
            if org.id is None:
                db.add(org)
                db.flush()
            first = db.scalar(select(User).where(User.org_id == org.id)) is None
            org_id, role = org.id, ("owner" if first else "member")
        user = User(org_id=org_id, email=email, name=name, role=role)
        db.add(user)
        db.flush()
    key, prefix, key_hash = new_api_key()
    db.add(
        ApiKey(
            user_id=user.id,
            name=f"{SESSION_PREFIX}{via}",
            prefix=prefix,
            key_hash=key_hash,
            expires_at=datetime.now(UTC) + timedelta(days=get_settings().session_days),
        )
    )
    db.commit()
    return _to_console({"key": key, "next": next_path})


# --- single sign-on with any OpenID Connect provider -------------------------------------------


def oidc_discovery() -> dict:
    s = get_settings()
    r = httpx.get(f"{s.oidc_issuer.rstrip('/')}/.well-known/openid-configuration", timeout=20)
    r.raise_for_status()
    return r.json()


def _oidc_callback_url() -> str:
    return f"{get_settings().public_url.rstrip('/')}/v1/auth/oidc/callback"


@router.get("/oidc/start")
def oidc_start(next: str | None = None):
    s = get_settings()
    if not s.login_sso:
        return _to_console(error="SSO sign-in is turned off: sign in with an API key")
    if not (s.oidc_issuer and s.oidc_client_id and s.oidc_client_secret):
        return _to_console(error="SSO is not configured on the server")
    try:
        conf = oidc_discovery()
    except (httpx.HTTPError, ValueError) as e:
        return _to_console(error=f"can't reach the SSO provider ({e.__class__.__name__})")
    nonce = secrets.token_urlsafe(24)
    state = _sign({"n": nonce, "next": _safe_next(next), "exp": int(time.time()) + 600})
    params = {
        "client_id": s.oidc_client_id,
        "redirect_uri": _oidc_callback_url(),
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
    }
    r = RedirectResponse(f"{conf['authorization_endpoint']}?{urlencode(params)}", status_code=303)
    r.set_cookie(COOKIE, nonce, max_age=600, httponly=True, samesite="lax", path="/v1/auth")
    return r


def oidc_claims(code: str, nonce: str) -> dict:
    """Code -> tokens -> a verified ID token (signature from the provider's JWKS, issuer, audience, nonce)."""
    import jwt

    s = get_settings()
    conf = oidc_discovery()
    r = httpx.post(
        conf["token_endpoint"],
        data={
            "code": code,
            "client_id": s.oidc_client_id,
            "client_secret": s.oidc_client_secret,
            "redirect_uri": _oidc_callback_url(),
            "grant_type": "authorization_code",
        },
        timeout=20,
    )
    r.raise_for_status()
    token = r.json()["id_token"]
    key = jwt.PyJWKClient(conf["jwks_uri"]).get_signing_key_from_jwt(token).key
    claims = jwt.decode(
        token,
        key,
        algorithms=["RS256", "ES256", "PS256"],
        audience=s.oidc_client_id,
        issuer=conf.get("issuer", s.oidc_issuer),
    )
    if claims.get("nonce") != nonce:
        raise ValueError("nonce mismatch")
    return claims


@router.get("/oidc/callback")
def oidc_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    db: Session = Depends(get_db),
):
    if error:
        return _to_console(error=f"SSO sign-in was cancelled ({error})")
    data = _unsign(state or "")
    nonce = request.cookies.get(COOKIE, "")
    if not data or not code or not hmac.compare_digest(nonce, data.get("n", "")):
        return _to_console(error="Sign-in expired or came from another browser. Try again.")
    try:
        claims = oidc_claims(code, nonce)
    except Exception as e:  # noqa: BLE001 - any token problem is a failed sign-in
        return _to_console(error=f"SSO sign-in failed: {e.__class__.__name__}")
    email = str(claims.get("email") or claims.get("preferred_username") or "")
    if "@" not in email or claims.get("email_verified") is False:
        return _to_console(error="the SSO provider did not send a verified email")
    return sign_in(db, email, str(claims.get("name", "")), "sso", data["next"], sso=True)


@router.post("/logout", status_code=204)
def logout(authorization: str | None = Header(None), user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Ends a browser session. Long-lived API keys (ancore login) are left alone."""
    row = db.scalar(select(ApiKey).where(ApiKey.key_hash == hash_key((authorization or "").removeprefix("Bearer "))))
    if row is not None and row.name.startswith(SESSION_PREFIX):
        row.revoked_at = datetime.now(UTC)
        db.commit()
