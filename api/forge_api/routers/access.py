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
    key = f"forge:access:{ip}:{int(time.time() // 3600)}"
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
        raise HTTPException(403, "this forge doesn't take key requests; ask an admin for a key")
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
    db.commit()
    return _out(r)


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
