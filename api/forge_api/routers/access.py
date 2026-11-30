"""API keys on request: anyone can ask (POST /v1/access-requests, no key needed); an owner or admin of the default
org approves or rejects; the requester collects their first key once with the claim code from their request.
Approved people get their own user and, by default, their own workspace (a new org they own)."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import AccessRequest, ApiKey, Org, User
from ..security import new_api_key, require_admin
from ..settings import get_settings

router = APIRouter(prefix="/v1", tags=["access"])
EMAIL = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


def _hash(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def _limited(request: Request, per_hour: int = 5) -> bool:
    """A few requests per hour per address, so the form can't be flooded. Allowed if Redis is down."""
    from .routing import _redis

    ip = request.client.host if request.client else "?"
    key = f"ancore:access:{ip}:{int(time.time() // 3600)}"
    try:
        n = _redis().incr(key)
        _redis().expire(key, 3700)
    except Exception:  # noqa: BLE001
        return False
    return n > per_hour


class RequestIn(BaseModel):
    email: str = Field(pattern=EMAIL, max_length=320)
    name: str = Field(default="", max_length=200)
    reason: str = Field(default="", max_length=2000)


@router.post("/access-requests", status_code=201)
def request_access(body: RequestIn, request: Request, db: Session = Depends(get_db)) -> dict:
    """Ask for an API key. Returns a claim code, shown once: keep it to check the status and collect the key."""
    if not get_settings().access_requests:
        raise HTTPException(403, "this ancore doesn't take key requests; ask an admin for a key")
    if _limited(request):
        raise HTTPException(429, "too many requests from here; try again in an hour")
    email = body.email.strip().lower()
    if db.scalar(select(AccessRequest).where(AccessRequest.email == email, AccessRequest.status == "pending")):
        raise HTTPException(409, "there's already a pending request for this email")
    code = "claim_" + secrets.token_urlsafe(24)
    r = AccessRequest(email=email, name=body.name.strip(), reason=body.reason.strip(), claim_hash=_hash(code))
    db.add(r)
    db.commit()
    return {"id": str(r.id), "claim_code": code, "status": r.status}


def _mine(db: Session, rid: uuid.UUID, code: str) -> AccessRequest:
    r = db.get(AccessRequest, rid)
    if r is None or not hmac.compare_digest(r.claim_hash, _hash(code)):
        raise HTTPException(404, "no request with that id and claim code")
    return r


class ClaimIn(BaseModel):
    claim_code: str


@router.post("/access-requests/{request_id}/status")
def request_status(request_id: uuid.UUID, body: ClaimIn, db: Session = Depends(get_db)) -> dict:
    r = _mine(db, request_id, body.claim_code)
    return {"status": r.status, "note": r.note, "claimed": r.claimed_at is not None, "email": r.email}


@router.post("/access-requests/{request_id}/claim")
def claim(request_id: uuid.UUID, body: ClaimIn, db: Session = Depends(get_db)) -> dict:
    """Once approved: your API key, shown this one time."""
    r = _mine(db, request_id, body.claim_code)
    if r.status != "approved":
        raise HTTPException(409, f"the request is {r.status}")
    if r.claimed_at is not None:
        raise HTTPException(409, "the key was already collected; ask an admin for a new one if you lost it")
    user = db.get(User, r.user_id)
    if user is None or not user.active:
        raise HTTPException(409, "the account for this request is no longer active")
    key, prefix, key_hash = new_api_key()
    db.add(ApiKey(user_id=user.id, name="first key", prefix=prefix, key_hash=key_hash))
    r.claimed_at = datetime.now(UTC)
    db.commit()
    return {"key": key, "email": user.email, "org": user.org.name, "role": user.role}


# --- admins -----------------------------------------------------------------------------------


def _out(r: AccessRequest) -> dict:
    return {
        "id": str(r.id),
        "email": r.email,
        "name": r.name,
        "reason": r.reason,
        "status": r.status,
        "workspace": r.workspace,
        "role": r.role,
        "note": r.note,
        "decided_by": r.decided_by,
        "claimed": r.claimed_at is not None,
        "created_at": r.created_at,
    }


def _reviewer(user: User = Depends(require_admin)) -> User:
    if user.org.name != get_settings().default_org:
        raise HTTPException(403, "key requests are reviewed by admins of the main org")
    return user


@router.get("/org/access-requests")
def list_requests(status: str | None = "pending", user: User = Depends(_reviewer), db: Session = Depends(get_db)):
    q = select(AccessRequest).order_by(AccessRequest.created_at.desc())
    if status:
        q = q.where(AccessRequest.status == status)
    return [_out(r) for r in db.scalars(q.limit(200))]


class DecisionIn(BaseModel):
    workspace: str = Field(default="own", pattern=r"^(own|join)$")
    role: str = Field(default="member", pattern=r"^(admin|member|viewer)$")
    note: str = Field(default="", max_length=1000)
    # True: you get the key now (to hand over yourself) instead of the person collecting it on the sign-in page
    issue_key: bool = False
    scope: str = Field(default="all", pattern=r"^(own|all)$")


@router.post("/org/access-requests/{request_id}/approve")
def approve(request_id: uuid.UUID, body: DecisionIn, user: User = Depends(_reviewer), db: Session = Depends(get_db)):
    """own: a new workspace (org) the person owns, with nothing of yours in it. join: your org, with the role."""
    r = db.get(AccessRequest, request_id)
    if r is None:
        raise HTTPException(404, "request not found")
    if r.status != "pending":
        raise HTTPException(409, f"the request is already {r.status}")
    if db.scalar(select(User).where(User.email == r.email)) is not None:
        raise HTTPException(409, f"{r.email} already has an account; create a key for them instead")
    if body.workspace == "own":
        org = Org(name=f"{(r.name or r.email.split('@')[0])[:60]}'s workspace")
        db.add(org)
        db.flush()
        new = User(org_id=org.id, email=r.email, name=r.name, role="owner")
    else:
        new = User(org_id=user.org_id, email=r.email, name=r.name, role=body.role)
    db.add(new)
    db.flush()
    r.status, r.workspace, r.role, r.note = "approved", body.workspace, new.role, body.note
    r.decided_by, r.decided_at, r.user_id = user.email, datetime.now(UTC), new.id
    out = {}
    if body.issue_key:
        key, _ = _issue(db, new, "first key", body.scope, None)
        r.claimed_at = datetime.now(UTC)  # handed over by the admin, so the sign-in page won't give out another
        out["key"] = key
    db.commit()
    return {**_out(r), **out}


@router.post("/org/access-requests/{request_id}/reject")
def reject(request_id: uuid.UUID, body: DecisionIn, user: User = Depends(_reviewer), db: Session = Depends(get_db)):
    r = db.get(AccessRequest, request_id)
    if r is None:
        raise HTTPException(404, "request not found")
    if r.status != "pending":
        raise HTTPException(409, f"the request is already {r.status}")
    r.status, r.note, r.decided_by, r.decided_at = "rejected", body.note, user.email, datetime.now(UTC)
    db.commit()
    return _out(r)


# --- every key the main org's admins look after -------------------------------------------------
# Members of the main org, and everyone who got an account through a key request (even in their own workspace).


def _managed_users(db: Session, admin: User) -> dict[uuid.UUID, User]:
    users = {u.id: u for u in db.scalars(select(User).where(User.org_id == admin.org_id))}
    for r in db.scalars(select(AccessRequest).where(AccessRequest.user_id.is_not(None))):
        u = db.get(User, r.user_id)
        if u is not None:
            users[u.id] = u
    return users


def _key_out(k: ApiKey, u: User) -> dict:
    now = datetime.now(UTC)
    state = "revoked" if k.revoked_at else "expired" if (k.expires_at and k.expires_at < now) else "active"
    return {
        "id": str(k.id),
        "prefix": k.prefix,
        "name": k.name,
        "scope": k.scope,
        "status": state,
        "user_id": str(u.id),
        "email": u.email,
        "user_name": u.name,
        "role": u.role,
        "workspace": u.org.name,
        "session": k.name.startswith("session:"),
        "created_at": k.created_at,
        "last_used_at": k.last_used_at,
        "expires_at": k.expires_at,
    }


@router.get("/org/keys")
def all_keys(revoked: bool = False, user: User = Depends(_reviewer), db: Session = Depends(get_db)) -> list[dict]:
    """Every API key of the people you look after (browser sessions left out)."""
    users = _managed_users(db, user)
    q = select(ApiKey).where(ApiKey.user_id.in_(list(users)), ~ApiKey.name.startswith("session:"))
    if not revoked:
        q = q.where(ApiKey.revoked_at.is_(None))
    return [_key_out(k, users[k.user_id]) for k in db.scalars(q.order_by(ApiKey.created_at.desc()))]


class NewKeyIn(BaseModel):
    user_id: uuid.UUID | None = None  # an existing person...
    email: str | None = Field(default=None, pattern=EMAIL)  # ...or a new one
    person_name: str = Field(default="", max_length=200)
    workspace: str = Field(default="own", pattern=r"^(own|join)$")  # for a new person
    role: str = Field(default="member", pattern=r"^(admin|member|viewer)$")
    name: str = Field(default="api key", min_length=1, max_length=100)
    scope: str = Field(default="own", pattern=r"^(own|all)$")
    days: int | None = Field(default=None, ge=1, le=3650)


def _issue(db: Session, u: User, name: str, scope: str, days: int | None) -> tuple[str, ApiKey]:
    from datetime import timedelta

    key, prefix, key_hash = new_api_key()
    k = ApiKey(
        user_id=u.id,
        name=name,
        prefix=prefix,
        key_hash=key_hash,
        scope=scope,
        expires_at=datetime.now(UTC) + timedelta(days=days) if days else None,
    )
    db.add(k)
    db.flush()
    return key, k


def _new_person(db: Session, admin: User, email: str, name: str, workspace: str, role: str) -> User:
    if db.scalar(select(User).where(User.email == email)) is not None:
        raise HTTPException(409, f"{email} already has an account; pick them from the list instead")
    if workspace == "own":
        org = Org(name=f"{(name or email.split('@')[0])[:60]}'s workspace")
        db.add(org)
        db.flush()
        u = User(org_id=org.id, email=email, name=name, role="owner")
    else:
        u = User(org_id=admin.org_id, email=email, name=name, role=role)
    db.add(u)
    db.flush()
    return u


@router.post("/org/keys", status_code=201)
def generate_key(body: NewKeyIn, user: User = Depends(_reviewer), db: Session = Depends(get_db)) -> dict:
    """Make a key for someone (shown once: hand it to them). New people get an account first."""
    if body.user_id:
        target = _managed_users(db, user).get(body.user_id)
        if target is None:
            raise HTTPException(404, "person not found")
        if not target.active:
            raise HTTPException(409, "that account is deactivated")
    elif body.email:
        target = _new_person(db, user, body.email.strip().lower(), body.person_name.strip(), body.workspace, body.role)
    else:
        raise HTTPException(422, "give user_id (someone who has an account) or email (a new person)")
    key, k = _issue(db, target, body.name, body.scope, body.days)
    db.commit()
    return {"key": key, **_key_out(k, target)}


class KeyPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    scope: str | None = Field(default=None, pattern=r"^(own|all)$")
    days: int | None = Field(default=None, ge=1, le=3650)  # expire N days from now
    no_expiry: bool = False


def _managed_key(db: Session, admin: User, key_id: uuid.UUID) -> tuple[ApiKey, User]:
    k = db.get(ApiKey, key_id)
    users = _managed_users(db, admin)
    if k is None or k.user_id not in users:
        raise HTTPException(404, "key not found")
    return k, users[k.user_id]


@router.patch("/org/keys/{key_id}")
def update_key(
    key_id: uuid.UUID, body: KeyPatch, user: User = Depends(_reviewer), db: Session = Depends(get_db)
) -> dict:
    from datetime import timedelta

    k, owner = _managed_key(db, user, key_id)
    if k.revoked_at:
        raise HTTPException(409, "the key is revoked; generate a new one")
    if body.name:
        k.name = body.name
    if body.scope:
        k.scope = body.scope
    if body.no_expiry:
        k.expires_at = None
    elif body.days:
        k.expires_at = datetime.now(UTC) + timedelta(days=body.days)
    db.commit()
    return _key_out(k, owner)


@router.delete("/org/keys/{key_id}", status_code=204)
def revoke_key(key_id: uuid.UUID, user: User = Depends(_reviewer), db: Session = Depends(get_db)):
    from fastapi import Response

    k, _ = _managed_key(db, user, key_id)
    if k.id == user.api_key.id:
        raise HTTPException(409, "that's the key you're signed in with; sign in with another key to remove it")
    k.revoked_at = k.revoked_at or datetime.now(UTC)
    db.commit()
    return Response(status_code=204)
