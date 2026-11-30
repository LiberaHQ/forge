"""Routers: weighted traffic between deployments, shadow copies, per-key rate limits."""

from __future__ import annotations

import hashlib
import random
import time
import uuid
from datetime import datetime
from functools import lru_cache

import redis
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Deployment, Router, User
from ..security import current_user
from ..settings import get_settings
from .deps import project_for

router = APIRouter(prefix="/v1", tags=["routers"])
NAME = r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,99}$"


class Target(BaseModel):
    deployment: str
    weight: int = Field(ge=1, le=1000)


class RouterIn(BaseModel):
    name: str = Field(pattern=NAME)
    targets: list[Target] = Field(min_length=1, max_length=10)
    shadow: str | None = None
    shadow_fraction: float = Field(default=0.0, ge=0.0, le=1.0)
    rate_limit_rpm: int | None = Field(default=None, ge=1)
    policy: str = Field(default="weighted", pattern=r"^(weighted|decision)$")
    decision_model: str | None = None  # a deployment that is a decision model
    label_targets: dict[str, str] | None = None  # decision label -> deployment name

    @field_validator("targets")
    @classmethod
    def unique(cls, v: list[Target]) -> list[Target]:
        if len({t.deployment for t in v}) != len(v):
            raise ValueError("each deployment may appear once")
        return v


class RouterOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    model: str
    targets: list[Target]
    shadow: str | None
    shadow_fraction: float
    rate_limit_rpm: int | None
    policy: str = "weighted"
    decision_model: str | None = None
    label_targets: dict[str, str] | None = None
    created_at: datetime


def _out(r: Router, project_name: str) -> RouterOut:
    return RouterOut(
        id=r.id,
        project_id=r.project_id,
        name=r.name,
        model=f"{project_name}/{r.name}",
        targets=r.targets,
        shadow=r.shadow,
        shadow_fraction=r.shadow_fraction,
        rate_limit_rpm=r.rate_limit_rpm,
        policy=r.policy or "weighted",
        decision_model=r.decision_model,
        label_targets=r.label_targets,
        created_at=r.created_at,
    )


def _check(db: Session, project_id: uuid.UUID, body: RouterIn, router_id: uuid.UUID | None = None) -> None:
    names = set(db.scalars(select(Deployment.name).where(Deployment.project_id == project_id)))
    for t in [*(t.deployment for t in body.targets), *([body.shadow] if body.shadow else [])]:
        if t not in names:
            raise HTTPException(422, f"deployment '{t}' not found in this project")
    if body.name in names:
        raise HTTPException(409, f"'{body.name}' is already a deployment name in this project")
    if body.policy == "decision":
        if not body.decision_model or not body.label_targets:
            raise HTTPException(422, "a decision router needs decision_model and label_targets {label: deployment}")
        for t in [body.decision_model, *body.label_targets.values()]:
            if t not in names:
                raise HTTPException(422, f"deployment '{t}' not found in this project")


def router_for(db: Session, user: User, router_id: uuid.UUID) -> tuple[Router, str]:
    r = db.get(Router, router_id)
    if r is None:
        raise HTTPException(404, "router not found")
    return r, project_for(db, user, r.project_id).name


@router.post("/projects/{project_id}/routers", response_model=RouterOut, status_code=201)
def create_router(
    project_id: uuid.UUID, body: RouterIn, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    p = project_for(db, user, project_id)
    _check(db, project_id, body)
    r = Router(
        project_id=project_id,
        name=body.name,
        targets=[t.model_dump() for t in body.targets],
        shadow=body.shadow,
        shadow_fraction=body.shadow_fraction,
        rate_limit_rpm=body.rate_limit_rpm,
        policy=body.policy,
        decision_model=body.decision_model,
        label_targets=body.label_targets,
    )
    db.add(r)
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(409, f"router '{body.name}' already exists") from e
    db.refresh(r)
    return _out(r, p.name)


@router.get("/projects/{project_id}/routers", response_model=list[RouterOut])
def list_routers(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = project_for(db, user, project_id)
    return [_out(r, p.name) for r in db.scalars(select(Router).where(Router.project_id == project_id))]


@router.get("/routers/{router_id}", response_model=RouterOut)
def get_router(router_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _out(*router_for(db, user, router_id))


@router.put("/routers/{router_id}", response_model=RouterOut)
def update_router(
    router_id: uuid.UUID, body: RouterIn, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    """Change weights (for example a gradual rollout 90/10 → 50/50 → 0/100), shadow or rate limit."""
    r, pname = router_for(db, user, router_id)
    _check(db, r.project_id, body, router_id)
    r.name, r.targets, r.shadow = body.name, [t.model_dump() for t in body.targets], body.shadow
    r.shadow_fraction, r.rate_limit_rpm = body.shadow_fraction, body.rate_limit_rpm
    r.policy, r.decision_model, r.label_targets = body.policy, body.decision_model, body.label_targets
    db.commit()
    db.refresh(r)
    return _out(r, pname)


@router.delete("/routers/{router_id}", status_code=204)
def delete_router(router_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    r, _ = router_for(db, user, router_id)
    db.delete(r)
    db.commit()
    return Response(status_code=204)


# --- used by the gateway -------------------------------------------------------------


def pick(targets: list[dict], ready: set[str], rng: random.Random | None = None) -> str | None:
    """Weighted choice among targets whose deployment is ready."""
    live = [t for t in targets if t["deployment"] in ready]
    if not live:
        return None
    return (rng or random).choices([t["deployment"] for t in live], weights=[t["weight"] for t in live])[0]


@lru_cache
def _redis() -> redis.Redis:
    return redis.Redis.from_url(get_settings().redis_url, socket_timeout=0.5, socket_connect_timeout=0.5)


def rate_limited(router_id: uuid.UUID, authorization: str, rpm: int) -> int | None:
    """Fixed one-minute windows per (router, API key). Returns seconds to wait, or None if allowed.
    If Redis is down, requests are allowed (better than an outage)."""
    window = int(time.time() // 60)
    who = hashlib.sha256(authorization.encode()).hexdigest()[:16]
    key = f"ancore:rl:{router_id}:{who}:{window}"
    try:
        pipe = _redis().pipeline()
        pipe.incr(key)
        pipe.expire(key, 70)
        count = pipe.execute()[0]
    except redis.RedisError:
        return None
    return 60 - int(time.time() % 60) or 1 if count > rpm else None
