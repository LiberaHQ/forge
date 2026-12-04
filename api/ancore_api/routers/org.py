"""Collections, project versions, org-wide secrets, and the cost/usage (billing) view."""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import (
    Collection,
    Dataset,
    Deployment,
    DeploymentUsage,
    OrgSecret,
    Project,
    ProjectVersion,
    Run,
    User,
    Workflow,
)
from ..schemas import NAME, SecretIn
from ..security import current_user, encrypt, is_limited, new_api_key, require_admin
from ..settings import get_settings
from ..storage import get_storage
from .deps import project_for, visible_projects

router = APIRouter(prefix="/v1", tags=["org"])
KINDS = {"run": Run, "deployment": Deployment, "dataset": Dataset, "workflow": Workflow}


# --- collections ---------------------------------------------------------------------------


class CollectionIn(BaseModel):
    name: str = Field(pattern=NAME)
    description: str = ""


class ItemIn(BaseModel):
    kind: str = Field(pattern=r"^(run|deployment|dataset|workflow)$")
    id: uuid.UUID
    note: str = ""


def _coll(db: Session, user: User, cid: uuid.UUID) -> Collection:
    c = db.get(Collection, cid)
    if c is None:
        raise HTTPException(404, "collection not found")
    project_for(db, user, c.project_id)
    return c


def _coll_out(db: Session, c: Collection) -> dict:
    items = []
    for it in c.items or []:
        obj = db.get(KINDS[it["kind"]], uuid.UUID(it["id"]))
        if obj is None:
            continue
        label = getattr(obj, "name", None) or f"{getattr(obj, 'kind', '')} {str(obj.id)[:8]}".strip()
        extra = {"status": getattr(getattr(obj, "status", None), "value", None)}
        if isinstance(obj, Run):
            extra["result"] = obj.result
        items.append({**it, "label": label, **extra})
    return {"id": str(c.id), "name": c.name, "description": c.description, "items": items, "created_at": c.created_at}


@router.post("/projects/{project_id}/collections", status_code=201)
def create_collection(
    project_id: uuid.UUID, body: CollectionIn, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    project_for(db, user, project_id)
    c = Collection(project_id=project_id, name=body.name, description=body.description, items=[])
    db.add(c)
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(409, f"collection '{body.name}' already exists") from e
    return _coll_out(db, c)


@router.get("/projects/{project_id}/collections")
def list_collections(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project_for(db, user, project_id)
    return [_coll_out(db, c) for c in db.scalars(select(Collection).where(Collection.project_id == project_id))]


@router.get("/collections/{collection_id}")
def get_collection(collection_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _coll_out(db, _coll(db, user, collection_id))


@router.post("/collections/{collection_id}/items")
def add_item(collection_id: uuid.UUID, body: ItemIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = _coll(db, user, collection_id)
    obj = db.get(KINDS[body.kind], body.id)
    if obj is None or obj.project_id != c.project_id:
        raise HTTPException(404, f"{body.kind} not found in this project")
    items = [i for i in c.items or [] if not (i["kind"] == body.kind and i["id"] == str(body.id))]
    c.items = [*items, {"kind": body.kind, "id": str(body.id), "note": body.note}]
    db.commit()
    return _coll_out(db, c)


@router.delete("/collections/{collection_id}/items/{kind}/{item_id}")
def remove_item(
    collection_id: uuid.UUID,
    kind: str,
    item_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    c = _coll(db, user, collection_id)
    c.items = [i for i in c.items or [] if not (i["kind"] == kind and i["id"] == str(item_id))]
    db.commit()
    return _coll_out(db, c)


@router.delete("/collections/{collection_id}", status_code=204)
def delete_collection(collection_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.delete(_coll(db, user, collection_id))
    db.commit()
    return Response(status_code=204)


# --- project versions ------------------------------------------------------------------------


class VersionIn(BaseModel):
    bundle: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    message: str = ""
    components: dict[str, list[str]] = {}


def _ver_out(v: ProjectVersion, url: bool = False) -> dict:
    out = {
        "version": v.version,
        "sha256": v.sha256,
        "message": v.message,
        "components": v.components,
        "created_by": v.created_by,
        "created_at": v.created_at,
        "bundle": v.bundle,
    }
    if url:
        out["download_url"] = get_storage().download_url(v.bundle)
    return out


@router.post("/projects/{project_id}/versions", status_code=201)
def push_version(
    project_id: uuid.UUID, body: VersionIn, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    """Record an uploaded code bundle as the project's next version (the same code twice is one version)."""
    project_for(db, user, project_id)
    if not body.bundle.startswith(f"bundles/{project_id}/") or not get_storage().exists(body.bundle):
        raise HTTPException(422, "upload the bundle first (POST /v1/projects/{id}/bundles)")
    same = db.scalar(
        select(ProjectVersion).where(ProjectVersion.project_id == project_id, ProjectVersion.sha256 == body.sha256)
    )
    if same is not None:
        return _ver_out(same)
    n = (db.scalar(select(func.max(ProjectVersion.version)).where(ProjectVersion.project_id == project_id)) or 0) + 1
    v = ProjectVersion(
        project_id=project_id,
        version=n,
        bundle=body.bundle,
        sha256=body.sha256,
        message=body.message,
        components=body.components,
        created_by=user.email,
    )
    db.add(v)
    db.commit()
    return _ver_out(v)


@router.post("/projects/{project_id}/versions/upload", status_code=201)
async def upload_version(
    project_id: uuid.UUID, request: Request, message: str = "", user: User = Depends(current_user)
):
    """Push code from the browser: the body is a .zip or .tar.gz of the folder holding ancore.yaml."""
    from starlette.concurrency import run_in_threadpool

    from ..code_upload import MAX_UPLOAD

    data = await request.body()
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "the archive is larger than 50 MB: upload code, not data")
    return await run_in_threadpool(_record_upload, project_id, data, message, user)


def _record_upload(project_id: uuid.UUID, data: bytes, message: str, user: User) -> dict:
    import tempfile

    from ..code_upload import CodeUploadError, bundle_archive
    from ..db import SessionLocal
    from .evals import bundle_key

    with SessionLocal() as db:
        user = db.merge(user)
        project_for(db, user, project_id)
        try:
            blob, sha, comps, skipped = bundle_archive(data)
        except CodeUploadError as e:
            raise HTTPException(422, str(e)) from e
        key = bundle_key(project_id, sha)
        st = get_storage()
        if not st.exists(key):
            with tempfile.NamedTemporaryFile(suffix=".tgz") as f:
                f.write(blob)
                f.flush()
                st.put_file(key, Path(f.name))
        out = push_version(
            project_id, VersionIn(bundle=key, sha256=sha, message=message[:500], components=comps), user, db
        )
        return {**out, "skipped": skipped}


@router.get("/projects/{project_id}/versions")
def list_versions(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project_for(db, user, project_id)
    rows = db.scalars(
        select(ProjectVersion).where(ProjectVersion.project_id == project_id).order_by(ProjectVersion.version.desc())
    )
    return [_ver_out(v) for v in rows]


@router.get("/projects/{project_id}/versions/{version}")
def get_version(project_id: uuid.UUID, version: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project_for(db, user, project_id)
    v = db.scalar(
        select(ProjectVersion).where(ProjectVersion.project_id == project_id, ProjectVersion.version == version)
    )
    if v is None:
        raise HTTPException(404, "version not found")
    runs = [
        {"id": str(r.id), "kind": r.kind.value, "status": r.status.value}
        for r in db.scalars(select(Run).where(Run.project_id == project_id)).all()
        if (r.spec or {}).get("bundle") == v.bundle
    ]
    return {**_ver_out(v, url=True), "runs": runs[:100]}


# --- org secrets -------------------------------------------------------------------------------


@router.get("/org/secrets")
def list_org_secrets(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if is_limited(user):
        return []  # a limited key's runs don't get org secrets either
    rows = db.scalars(select(OrgSecret).where(OrgSecret.org_id == user.org_id).order_by(OrgSecret.key))
    return [{"key": r.key, "created_at": r.created_at, "updated_at": r.updated_at} for r in rows]


@router.put("/org/secrets/{key}")
def put_org_secret(key: str, body: SecretIn, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    import re

    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,99}", key):
        raise HTTPException(422, "secret names are letters, digits and _")
    row = db.scalar(select(OrgSecret).where(OrgSecret.org_id == user.org_id, OrgSecret.key == key))
    if row is None:
        row = OrgSecret(org_id=user.org_id, key=key, value_encrypted=encrypt(body.value))
        db.add(row)
    else:
        row.value_encrypted = encrypt(body.value)
    db.commit()
    return {"key": key}


@router.delete("/org/secrets/{key}", status_code=204)
def delete_org_secret(key: str, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    row = db.scalar(select(OrgSecret).where(OrgSecret.org_id == user.org_id, OrgSecret.key == key))
    if row is None:
        raise HTTPException(404, "secret not found")
    db.delete(row)
    db.commit()
    return Response(status_code=204)


# --- billing / usage ----------------------------------------------------------------------------


def month_spend(db: Session, org_id: uuid.UUID) -> float:
    start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    total = db.scalar(
        select(func.coalesce(func.sum(Run.cost_estimate_usd), 0.0))
        .join(Project, Project.id == Run.project_id)
        .where(Project.org_id == org_id, Run.created_at >= start)
    )
    return float(total or 0.0)


@router.get("/billing")
def billing(days: int = 30, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    """GPU cost estimates of runs (by project, kind and day) and hosted-inference usage, for the last N days."""
    since = datetime.now(UTC) - timedelta(days=max(1, min(days, 366)))
    rows = db.execute(
        select(Run, Project.name)
        .join(Project, Project.id == Run.project_id)
        .where(visible_projects(user), Run.created_at >= since)
    ).all()
    by_project: dict[str, float] = defaultdict(float)
    by_kind: dict[str, float] = defaultdict(float)
    by_day: dict[str, float] = defaultdict(float)
    gpu_minutes = 0.0
    for r, pname in rows:
        c = float(r.cost_estimate_usd or 0.0)
        by_project[pname] += c
        by_kind[r.kind.value] += c
        by_day[r.created_at.date().isoformat()] += c
        if r.started_at and r.finished_at:
            gpu_minutes += (r.finished_at - r.started_at).total_seconds() / 60
    usage = db.execute(
        select(
            Deployment.name,
            Project.name,
            func.sum(DeploymentUsage.requests),
            func.sum(DeploymentUsage.prompt_tokens),
            func.sum(DeploymentUsage.completion_tokens),
            func.sum(DeploymentUsage.errors),
        )
        .join(Deployment, Deployment.id == DeploymentUsage.deployment_id)
        .join(Project, Project.id == Deployment.project_id)
        .where(visible_projects(user), DeploymentUsage.day >= since.date())
        .group_by(Deployment.name, Project.name)
    ).all()
    budget = get_settings().monthly_budget_usd
    spent = month_spend(db, user.org_id)
    month_start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if is_limited(user):  # the org's spend and budget aren't this key's business
        spent = float(
            db.scalar(
                select(func.coalesce(func.sum(Run.cost_estimate_usd), 0.0))
                .join(Project, Project.id == Run.project_id)
                .where(visible_projects(user), Run.created_at >= month_start)
            )
            or 0.0
        )
        budget = 0.0
    from ..credits import balance as credit_balance
    from ..credits import exempt as credit_exempt
    from ..models import CreditEntry

    credit_rows = list(
        db.scalars(
            select(CreditEntry)
            .where(CreditEntry.user_id == user.id, CreditEntry.created_at >= since)
            .order_by(CreditEntry.id.desc())
        )
    )
    cr_by_kind: dict[str, int] = defaultdict(int)
    cr_by_day: dict[str, int] = defaultdict(int)
    cr_spent = 0
    cr_purchased = 0
    for e in credit_rows:
        if e.cents < 0:
            cr_spent += -e.cents
            cr_by_kind[e.kind] += -e.cents
            cr_by_day[e.created_at.date().isoformat()] += -e.cents
        elif e.cents > 0:
            cr_purchased += e.cents
    cr_month_spent = int(
        db.scalar(
            select(func.coalesce(func.sum(-CreditEntry.cents), 0)).where(
                CreditEntry.user_id == user.id, CreditEntry.cents < 0, CreditEntry.created_at >= month_start
            )
        )
        or 0
    )
    return {
        "days": days,
        "runs": {
            "total_usd": round(sum(by_project.values()), 4),
            "by_project": {k: round(v, 4) for k, v in sorted(by_project.items())},
            "by_kind": {k: round(v, 4) for k, v in sorted(by_kind.items())},
            "by_day": {k: round(v, 4) for k, v in sorted(by_day.items())},
            "gpu_minutes": round(gpu_minutes, 1),
            "count": len(rows),
        },
        "inference": [
            {
                "model": f"{p}/{d}",
                "requests": int(req or 0),
                "prompt_tokens": int(pt or 0),
                "completion_tokens": int(ct or 0),
                "errors": int(e or 0),
            }
            for d, p, req, pt, ct, e in usage
        ],
        "month": {
            "spent_usd": round(spent, 4),
            "budget_usd": budget,
            "left_usd": round(max(0.0, budget - spent), 4) if budget else None,
        },
        "credits": {
            "enabled": get_settings().credits_enabled,
            "exempt": credit_exempt(user),
            "balance_usd": round(credit_balance(db, user.id) / 100, 2),
            "spent_usd": round(cr_spent / 100, 2),
            "month_spent_usd": round(cr_month_spent / 100, 2),
            "purchased_usd": round(cr_purchased / 100, 2),
            "by_kind": {k: round(v / 100, 2) for k, v in sorted(cr_by_kind.items())},
            "by_day": {k: round(v / 100, 2) for k, v in sorted(cr_by_day.items())},
            "entries": [
                {
                    "id": e.id,
                    "usd": e.cents / 100,
                    "kind": e.kind,
                    "note": e.note,
                    "run_id": str(e.run_id) if e.run_id else None,
                    "created_at": e.created_at,
                }
                for e in credit_rows[:50]
            ],
        },
    }


# --- org settings ------------------------------------------------------------------------------


class OrgSettingsIn(BaseModel):
    zdr_default: bool | None = None


@router.get("/org/settings")
def org_settings(user: User = Depends(current_user)) -> dict:
    limited = is_limited(user)
    return {
        "name": "your own projects" if limited else user.org.name,
        "zdr_default": bool(user.org.zdr_default),
        "your_role": user.role,
        "limited": limited,
    }


@router.patch("/org/settings")
def update_org_settings(
    body: OrgSettingsIn, user: User = Depends(require_admin), db: Session = Depends(get_db)
) -> dict:
    """zdr_default: new deployments start with zero data retention (existing ones keep their setting)."""
    org = db.get(type(user.org), user.org_id)
    if body.zdr_default is not None:
        org.zdr_default = body.zdr_default
    db.commit()
    return {"name": org.name, "zdr_default": org.zdr_default}


# --- members, invites, personal API keys ----------------------------------------------------


def _member(u: User) -> dict:
    return {
        "id": str(u.id),
        "email": u.email,
        "name": u.name,
        "role": u.role,
        "active": u.active,
        "created_at": u.created_at,
    }


@router.get("/org/members")
def members(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    if is_limited(user):
        return [_member(user)]
    return [_member(u) for u in db.scalars(select(User).where(User.org_id == user.org_id).order_by(User.created_at))]


class MemberPatch(BaseModel):
    role: str | None = Field(default=None, pattern=r"^(owner|admin|member|viewer)$")
    active: bool | None = None


def _owners(db: Session, org_id: uuid.UUID) -> int:
    return len(db.scalars(select(User).where(User.org_id == org_id, User.role == "owner", User.active.is_(True))).all())


@router.patch("/org/members/{member_id}")
def update_member(
    member_id: uuid.UUID, body: MemberPatch, user: User = Depends(require_admin), db: Session = Depends(get_db)
) -> dict:
    """Change a member's role, or deactivate them (their keys stop working). Only owners make owners."""
    m = db.get(User, member_id)
    if m is None or m.org_id != user.org_id:
        raise HTTPException(404, "member not found")
    if (body.role == "owner" or m.role == "owner") and user.role != "owner":
        raise HTTPException(403, "only an owner can change owners")
    losing_owner = m.role == "owner" and ((body.role and body.role != "owner") or body.active is False)
    if losing_owner and _owners(db, user.org_id) <= 1:
        raise HTTPException(409, "the org needs at least one active owner")
    if body.role:
        m.role = body.role
    if body.active is not None:
        m.active = body.active
    db.commit()
    return _member(m)


class InviteIn(BaseModel):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    role: str = Field(default="member", pattern=r"^(admin|member|viewer)$")


@router.post("/org/invites", status_code=201)
def invite(body: InviteIn, user: User = Depends(require_admin), db: Session = Depends(get_db)) -> dict:
    """The email can sign in (Google or SSO) and joins this org with the role."""
    from ..models import Invite

    email = body.email.lower()
    if db.scalar(select(User).where(User.email == email)) is not None:
        raise HTTPException(409, "that email already has an account")
    inv = db.scalar(select(Invite).where(Invite.org_id == user.org_id, Invite.email == email))
    if inv is None:
        inv = Invite(org_id=user.org_id, email=email)
        db.add(inv)
    inv.role, inv.invited_by, inv.accepted_at = body.role, user.email, None
    db.commit()
    return {"email": inv.email, "role": inv.role, "invited_by": inv.invited_by}


@router.get("/org/invites")
def invites(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    from ..models import Invite

    if is_limited(user):
        return []
    rows = db.scalars(select(Invite).where(Invite.org_id == user.org_id, Invite.accepted_at.is_(None)))
    return [{"email": i.email, "role": i.role, "invited_by": i.invited_by, "created_at": i.created_at} for i in rows]


@router.delete("/org/invites/{email}", status_code=204)
def cancel_invite(email: str, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    from ..models import Invite

    inv = db.scalar(select(Invite).where(Invite.org_id == user.org_id, Invite.email == email.lower()))
    if inv is None:
        raise HTTPException(404, "invite not found")
    db.delete(inv)
    db.commit()
    return Response(status_code=204)


class KeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    days: int | None = Field(default=None, ge=1, le=3650)
    # "own" (default): the key sees only projects created with it. "all": every project you can see.
    scope: str = Field(default="own", pattern=r"^(own|all)$")


@router.get("/keys")
def my_keys(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    """Your API keys (never the keys themselves): name, prefix, last used, expiry."""
    from ..models import ApiKey

    rows = db.scalars(select(ApiKey).where(ApiKey.user_id == user.id, ApiKey.revoked_at.is_(None))).all()
    if is_limited(user):  # only its own family of keys, not the account's other keys
        rows = [k for k in rows if k.family == user.api_key.family]
    return [
        {
            "id": str(k.id),
            "name": k.name,
            "prefix": k.prefix,
            "created_at": k.created_at,
            "last_used_at": k.last_used_at,
            "expires_at": k.expires_at,
            "scope": k.scope,
        }
        for k in rows
        if not (k.expires_at and k.expires_at < datetime.now(UTC))
    ]


@router.post("/keys", status_code=201)
def create_key(body: KeyIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """A new personal API key. The key is shown once."""
    from ..models import ApiKey

    key, prefix, key_hash = new_api_key()
    exp = datetime.now(UTC) + timedelta(days=body.days) if body.days else None
    current = getattr(user, "api_key", None)
    if body.scope == "all" and current is not None and current.scope == "own":
        raise HTTPException(403, "a key limited to its own projects can't make a key that sees all of them")
    # a key made from a limited key shares that key's projects (same family); otherwise it starts its own
    family = current.family if (current is not None and current.scope == "own" and body.scope == "own") else None
    db.add(
        ApiKey(
            user_id=user.id,
            name=body.name,
            prefix=prefix,
            key_hash=key_hash,
            expires_at=exp,
            scope=body.scope,
            family_id=family,
        )
    )
    db.commit()
    return {"key": key, "prefix": prefix, "name": body.name, "expires_at": exp, "scope": body.scope}


@router.delete("/keys/{key_id}", status_code=204)
def revoke_key(key_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    from ..models import ApiKey

    k = db.get(ApiKey, key_id)
    if k is None or k.user_id != user.id or (is_limited(user) and k.family != user.api_key.family):
        raise HTTPException(404, "key not found")
    k.revoked_at = datetime.now(UTC)
    db.commit()
    return Response(status_code=204)


# --- monthly statements ---------------------------------------------------------------------------


def _month_bounds(month: str) -> tuple[datetime, datetime]:
    try:
        start = datetime.strptime(month, "%Y-%m").replace(tzinfo=UTC)
    except ValueError as e:
        raise HTTPException(422, "month is YYYY-MM") from e
    end = (start + timedelta(days=32)).replace(day=1)
    return start, end


def statement(db: Session, user: User, month: str) -> dict:
    """Line items for one month: every GPU run (its cost estimate) and each deployment's tokens at your prices."""
    s = get_settings()
    start, end = _month_bounds(month)
    lines = []
    rows = db.execute(
        select(Run, Project.name)
        .join(Project, Project.id == Run.project_id)
        .where(visible_projects(user), Run.created_at >= start, Run.created_at < end)
        .order_by(Run.created_at)
    ).all()
    for r, pname in rows:
        if not r.cost_estimate_usd:
            continue
        minutes = (r.finished_at - r.started_at).total_seconds() / 60 if (r.started_at and r.finished_at) else None
        lines.append(
            {
                "date": r.created_at.date().isoformat(),
                "type": "gpu",
                "project": pname,
                "item": f"{r.kind.value} run {str(r.id)[:8]}",
                "quantity": round(minutes, 1) if minutes else None,
                "unit": "GPU minutes",
                "amount_usd": round(float(r.cost_estimate_usd), 4),
            }
        )
    usage = db.execute(
        select(
            Deployment.name,
            Project.name,
            func.sum(DeploymentUsage.prompt_tokens),
            func.sum(DeploymentUsage.completion_tokens),
            func.sum(DeploymentUsage.requests),
        )
        .join(Deployment, Deployment.id == DeploymentUsage.deployment_id)
        .join(Project, Project.id == Deployment.project_id)
        .where(visible_projects(user), DeploymentUsage.day >= start.date(), DeploymentUsage.day < end.date())
        .group_by(Deployment.name, Project.name)
    ).all()
    for dname, pname, pt, ct, req in usage:
        for kind, n, price in (
            ("input", int(pt or 0), s.price_input_per_mtok_usd),
            ("output", int(ct or 0), s.price_output_per_mtok_usd),
        ):
            if n:
                lines.append(
                    {
                        "date": None,
                        "type": "inference",
                        "project": pname,
                        "item": f"{dname} {kind} tokens ({req} requests)",
                        "quantity": n,
                        "unit": "tokens",
                        "amount_usd": round(n / 1e6 * price, 4),
                    }
                )
    gpu = round(sum(x["amount_usd"] for x in lines if x["type"] == "gpu"), 4)
    inf = round(sum(x["amount_usd"] for x in lines if x["type"] == "inference"), 4)
    return {
        "month": month,
        "status": "open" if datetime.now(UTC) < end else "closed",
        "gpu_usd": gpu,
        "inference_usd": inf,
        "total_usd": round(gpu + inf, 4),
        "prices": {
            "input_per_mtok_usd": s.price_input_per_mtok_usd,
            "output_per_mtok_usd": s.price_output_per_mtok_usd,
        },
        "note": "Estimates from your GPU hourly price and token prices; Ancore does not charge a card.",
        "lines": lines,
    }


@router.get("/billing/statements")
def statements(months: int = 6, user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    now = datetime.now(UTC).replace(day=1)
    out = []
    for i in range(max(1, min(months, 36))):
        m = (now - timedelta(days=1)).replace(day=1) if i else now
        now = m
        st = statement(db, user, m.strftime("%Y-%m"))
        out.append({k: v for k, v in st.items() if k != "lines"} | {"lines": len(st["lines"])})
    return out


@router.get("/billing/statements/{month}")
def get_statement(month: str, format: str = "json", user: User = Depends(current_user), db: Session = Depends(get_db)):
    st = statement(db, user, month)
    if format != "csv":
        return st
    import csv
    import io

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["date", "type", "project", "item", "quantity", "unit", "amount_usd"])
    for x in st["lines"]:
        w.writerow(
            [x["date"] or "", x["type"], x["project"], x["item"], x["quantity"] or "", x["unit"], x["amount_usd"]]
        )
    w.writerow(["", "", "", "total", "", "", st["total_usd"]])
    return Response(
        buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="ancore-statement-{month}.csv"'},
    )


# --- where things run: compute targets and project settings -------------------------------------


class ComputeIn(BaseModel):
    name: str = Field(pattern=NAME)
    ssh_host: str = Field(min_length=1, max_length=255)
    ssh_port: int = Field(default=22, ge=1, le=65535)
    ssh_user: str = "root"
    remote_dir: str = "/workspace/forge"
    python: str = "/venv/main/bin/python"
    gpu: str = ""
    hourly_usd: float = Field(default=0.0, ge=0)
    max_runtime_min: int = Field(default=180, ge=1)
    max_cost_usd: float = Field(default=5.0, ge=0)


def _machine(db: Session, name: str) -> dict:
    """What the pool knows about a machine: is it answering, what GPU, what is it doing."""
    from ..models import MachineStatus, ServingNode

    m = db.get(MachineStatus, name)
    node = db.get(ServingNode, "default")
    fresh = m is not None and m.checked_at is not None and (datetime.now(UTC) - m.checked_at).total_seconds() < 150
    return {
        "healthy": bool(fresh and m.healthy),
        "checked": m.checked_at if m else None,
        "detected_gpu": m.gpu if m else "",
        "problem": (m.message if m and not m.healthy else None) if fresh else "no worker has checked it recently",
        "busy_run_id": str(m.busy_run_id) if m and m.busy_run_id else None,
        "serving": bool(node and node.desired and node.machine == name)
        or bool((own := db.get(ServingNode, name)) and own.desired),
    }


def _compute_out(c, db: Session | None = None) -> dict:
    alive = c.heartbeat_at is not None and (datetime.now(UTC) - c.heartbeat_at).total_seconds() < 120
    m = _machine(db, c.name) if db is not None else {}
    if m.get("problem") and c.name.startswith("gpu-") and c.hourly_usd == 0:
        m["problem"] = "your GPU isn't answering right now"  # the raw error names where it's hosted
    return {
        **m,
        "id": str(c.id),
        "name": c.name,
        # a rented GPU's address says where it's hosted: people see it as their own Ancore GPU only
        "ssh": "Ancore GPU"
        if c.name.startswith("gpu-") and c.hourly_usd == 0
        else f"{c.ssh_user}@{c.ssh_host}:{c.ssh_port}",
        "gpu": c.gpu,
        "hourly_usd": c.hourly_usd,
        "max_runtime_min": c.max_runtime_min,
        "max_cost_usd": c.max_cost_usd,
        "worker_online": alive,
        "start_worker": f"uv run python -m ancore_worker --compute {c.name}",
        "rented": bool(c.name.startswith("gpu-") and c.hourly_usd == 0),
    }


@router.get("/org/compute")
def list_compute(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    from ..models import ComputeTarget

    s = get_settings()
    rows = db.scalars(select(ComputeTarget).where(ComputeTarget.org_id == user.org_id).order_by(ComputeTarget.name))
    if is_limited(user):
        rows = []
    return {
        "default": "the machine in the server's .env (ANCORE_GPU_SSH_HOST)",
        "default_machine": {"name": "default", **_machine(db, "default")},
        "pool": "runs that don't name a machine go to whichever healthy machine is free; serving moves to a "
        "healthy machine when its machine goes away",
        "targets": [_compute_out(c, db) for c in rows],
        "storage": {"backend": s.storage_backend, "where": s.s3_bucket or s.storage_dir},
    }


@router.post("/org/compute", status_code=201)
def add_compute(body: ComputeIn, user: User = Depends(require_admin), db: Session = Depends(get_db)) -> dict:
    from ..models import ComputeTarget

    c = ComputeTarget(org_id=user.org_id, **body.model_dump())
    db.add(c)
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(409, f"compute target '{body.name}' already exists") from e
    return _compute_out(c)


@router.delete("/org/compute/{name}", status_code=204)
def delete_compute(name: str, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    from ..models import ComputeTarget

    c = db.scalar(select(ComputeTarget).where(ComputeTarget.org_id == user.org_id, ComputeTarget.name == name))
    if c is None:
        raise HTTPException(404, "compute target not found")
    from ..rentals import is_rental_target

    if is_rental_target(db, name):
        raise HTTPException(409, "this is your rented GPU: stop it on the GPUs page instead")
    db.delete(c)
    db.commit()
    return Response(status_code=204)


class ProjectSettingsIn(BaseModel):
    compute: str | None = None  # "" = back to the default machine
    harness: str | None = Field(default=None, pattern=r"^(worker|hosted|remote)$")


@router.get("/projects/{project_id}/settings")
def project_settings(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    p = project_for(db, user, project_id)
    return {"compute": None, "harness": "worker", **(p.settings or {})}


@router.patch("/projects/{project_id}/settings")
def update_project_settings(
    project_id: uuid.UUID, body: ProjectSettingsIn, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> dict:
    """compute: which GPU machine this project's runs go to. harness: where its evals' code runs (the worker,
    a hosted harness, or your own servers; informational for the console and agents)."""
    from ..models import ComputeTarget

    p = project_for(db, user, project_id)
    s = dict(p.settings or {})
    if body.compute is not None:
        if body.compute and not db.scalar(
            select(ComputeTarget).where(ComputeTarget.org_id == user.org_id, ComputeTarget.name == body.compute)
        ):
            raise HTTPException(422, f"no compute target '{body.compute}'")
        s["compute"] = body.compute or None
    if body.harness is not None:
        s["harness"] = body.harness
    p.settings = s
    db.commit()
    return {"compute": None, "harness": "worker", **s}
