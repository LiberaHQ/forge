"""SCIM 2.0 user provisioning (RFC 7644, the subset identity providers use for users): your IdP creates,
updates and deactivates Ancore accounts. Set ANCORE_SCIM_TOKEN; point the IdP at <api>/scim/v2 with that
bearer token. Users land in the default org as members (role can be set with the "roles" attribute)."""

from __future__ import annotations

import hmac
import re
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Org, User
from ..settings import get_settings

router = APIRouter(prefix="/scim/v2", tags=["scim"])
USER_SCHEMA = "urn:ietf:params:scim:schemas:core:2.0:User"
LIST_SCHEMA = "urn:ietf:params:scim:api:messages:2.0:ListResponse"
ROLES = ("admin", "member", "viewer")


def scim_auth(authorization: str | None = Header(None)) -> None:
    token = get_settings().scim_token
    if not token:
        raise HTTPException(404, "SCIM is not enabled (set ANCORE_SCIM_TOKEN)")
    if not authorization or not hmac.compare_digest(authorization, f"Bearer {token}"):
        raise HTTPException(401, "bad SCIM token")


def _org(db: Session) -> Org:
    name = get_settings().default_org
    org = db.scalar(select(Org).where(Org.name == name))
    if org is None:
        org = Org(name=name)
        db.add(org)
        db.flush()
    return org


def _scim(u: User) -> dict[str, Any]:
    return {
        "schemas": [USER_SCHEMA],
        "id": str(u.id),
        "externalId": u.external_id,
        "userName": u.email,
        "name": {"formatted": u.name},
        "displayName": u.name,
        "emails": [{"value": u.email, "primary": True}],
        "active": u.active,
        "roles": [{"value": u.role}],
        "meta": {"resourceType": "User"},
    }


def _apply(u: User, body: dict[str, Any]) -> None:
    if "userName" in body:
        u.email = str(body["userName"]).lower()
    if "externalId" in body:
        u.external_id = body["externalId"]
    n = body.get("name") or {}
    name = (
        body.get("displayName")
        or n.get("formatted")
        or " ".join(x for x in (n.get("givenName"), n.get("familyName")) if x)
    )
    if name:
        u.name = name
    if "active" in body:
        u.active = bool(body["active"]) if not isinstance(body["active"], str) else body["active"].lower() == "true"
    roles = [r.get("value") for r in body.get("roles") or [] if isinstance(r, dict)]
    if roles and roles[0] in ROLES and u.role != "owner":  # SCIM never makes or unmakes owners
        u.role = roles[0]


def _user(db: Session, uid: str) -> User:
    try:
        u = db.get(User, uuid.UUID(uid))
    except ValueError:
        u = None
    if u is None or u.org_id != _org(db).id:
        raise HTTPException(404, "user not found")
    return u


@router.get("/ServiceProviderConfig", dependencies=[Depends(scim_auth)])
def provider_config() -> dict:
    return {
        "schemas": ["urn:ietf:params:scim:schemas:core:2.0:ServiceProviderConfig"],
        "patch": {"supported": True},
        "bulk": {"supported": False},
        "filter": {"supported": True, "maxResults": 200},
        "changePassword": {"supported": False},
        "sort": {"supported": False},
        "etag": {"supported": False},
        "authenticationSchemes": [{"type": "oauthbearertoken", "name": "Bearer token"}],
    }


@router.get("/Users", dependencies=[Depends(scim_auth)])
def list_users(filter: str | None = None, startIndex: int = 1, count: int = 100, db: Session = Depends(get_db)):  # noqa: N803
    q = select(User).where(User.org_id == _org(db).id).order_by(User.created_at)
    if filter:
        m = re.fullmatch(r'\s*(userName|externalId|emails\.value)\s+eq\s+"([^"]*)"\s*', filter)
        if not m:
            raise HTTPException(400, "only 'userName eq', 'externalId eq' and 'emails.value eq' filters are supported")
        col = User.external_id if m.group(1) == "externalId" else User.email
        q = q.where(col == (m.group(2) if m.group(1) == "externalId" else m.group(2).lower()))
    rows = db.scalars(q).all()
    page = rows[max(0, startIndex - 1) : max(0, startIndex - 1) + min(count, 200)]
    return {
        "schemas": [LIST_SCHEMA],
        "totalResults": len(rows),
        "startIndex": startIndex,
        "itemsPerPage": len(page),
        "Resources": [_scim(u) for u in page],
    }


@router.post("/Users", status_code=201, dependencies=[Depends(scim_auth)])
def create_user(body: dict[str, Any], db: Session = Depends(get_db)):
    email = str(body.get("userName", "")).lower()
    if "@" not in email:
        raise HTTPException(400, "userName must be an email")
    if db.scalar(select(User).where(User.email == email)) is not None:
        raise HTTPException(409, "a user with that userName exists")
    u = User(org_id=_org(db).id, email=email, role="member")
    _apply(u, body)
    db.add(u)
    db.commit()
    return _scim(u)


@router.get("/Users/{uid}", dependencies=[Depends(scim_auth)])
def get_user(uid: str, db: Session = Depends(get_db)):
    return _scim(_user(db, uid))


@router.put("/Users/{uid}", dependencies=[Depends(scim_auth)])
def replace_user(uid: str, body: dict[str, Any], db: Session = Depends(get_db)):
    u = _user(db, uid)
    _apply(u, body)
    db.commit()
    return _scim(u)


@router.patch("/Users/{uid}", dependencies=[Depends(scim_auth)])
def patch_user(uid: str, body: dict[str, Any], db: Session = Depends(get_db)):
    u = _user(db, uid)
    for op in body.get("Operations") or []:
        kind = str(op.get("op", "")).lower()
        if kind not in ("replace", "add"):
            continue
        path, value = op.get("path"), op.get("value")
        _apply(u, {path: value} if path else (value or {}))
    db.commit()
    return _scim(u)


@router.delete("/Users/{uid}", status_code=204, dependencies=[Depends(scim_auth)])
def delete_user(uid: str, db: Session = Depends(get_db)):
    """Deactivates (keeps the user's runs and history; their keys stop working)."""
    u = _user(db, uid)
    u.active = False
    db.commit()
    return Response(status_code=204)
