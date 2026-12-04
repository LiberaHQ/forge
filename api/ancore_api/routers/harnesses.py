"""Hosted harnesses: the platform runs your environment + grader as a service. Evals anywhere (including your
own scripts) use it with ancore_sdk.remote.HttpEnvironment/HttpGrader pointed at /v1/harnesses/{id}/h and
your Ancore API key."""

from __future__ import annotations

import secrets as pysecrets
import uuid
from datetime import UTC, datetime

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import HostedHarness, User
from ..schemas import NAME
from ..security import current_user, decrypt, encrypt
from ..settings import get_settings
from ..storage import get_storage
from .deps import project_for

router = APIRouter(prefix="/v1", tags=["harnesses"])
STALE_SECONDS = 60


class HarnessIn(BaseModel):
    name: str = Field(pattern=NAME)
    bundle: str
    project_file: str = "ancore.yaml"
    env: str
    grader: str
    secrets: list[str] = []


def _out(h: HostedHarness) -> dict:
    alive = h.heartbeat_at is not None and (datetime.now(UTC) - h.heartbeat_at).total_seconds() < STALE_SECONDS
    status = h.status if (h.status != "running" or alive) else "starting"
    return {
        "id": str(h.id),
        "name": h.name,
        "env": h.env,
        "grader": h.grader,
        "secrets": h.secrets,
        "desired": h.desired,
        "status": status if h.desired else "stopped",
        "error": h.error,
        "url": f"{get_settings().public_url.rstrip('/')}/v1/harnesses/{h.id}/h",
        "created_at": h.created_at,
    }


def harness_for(db: Session, user: User, hid: uuid.UUID) -> HostedHarness:
    h = db.get(HostedHarness, hid)
    if h is None:
        raise HTTPException(404, "harness not found")
    project_for(db, user, h.project_id)
    return h


@router.post("/projects/{project_id}/harnesses", status_code=201)
def create_harness(
    project_id: uuid.UUID, body: HarnessIn, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    project_for(db, user, project_id)
    if not body.bundle.startswith(f"bundles/{project_id}/") or not get_storage().exists(body.bundle):
        raise HTTPException(422, "upload the code bundle first")
    h = HostedHarness(
        project_id=project_id,
        name=body.name,
        bundle=body.bundle,
        project_file=body.project_file,
        env=body.env,
        grader=body.grader,
        secrets=body.secrets,
        internal_key_encrypted=encrypt(pysecrets.token_urlsafe(32)),
    )
    db.add(h)
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(409, f"harness '{body.name}' already exists") from e
    return _out(h)


@router.get("/projects/{project_id}/harnesses")
def list_harnesses(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project_for(db, user, project_id)
    return [_out(h) for h in db.scalars(select(HostedHarness).where(HostedHarness.project_id == project_id))]


@router.post("/harnesses/{harness_id}/{action}")
def switch_harness(
    harness_id: uuid.UUID, action: str, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    if action not in ("start", "stop"):
        raise HTTPException(404, "use start or stop")
    h = harness_for(db, user, harness_id)
    h.desired = action == "start"
    if h.desired and h.status in ("failed", "stopped"):
        h.status, h.error = "starting", None
    db.commit()
    return _out(h)


@router.delete("/harnesses/{harness_id}", status_code=204)
def delete_harness(harness_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.delete(harness_for(db, user, harness_id))  # the worker stops its process on the next pass
    db.commit()
    return Response(status_code=204)


@router.post("/harnesses/{harness_id}/h/{path:path}")
async def harness_proxy(
    harness_id: uuid.UUID,
    path: str,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """The harness protocol (/reset, /step, /tools, /call_tool, /grade, /close), forwarded to the running service."""
    h = harness_for(db, user, harness_id)
    if not h.desired or h.status != "running" or not h.port:
        raise HTTPException(503, f"harness is {h.status if h.desired else 'stopped'}", headers={"Retry-After": "10"})
    key = decrypt(h.internal_key_encrypted)
    async with httpx.AsyncClient(timeout=300) as c:
        try:
            r = await c.post(
                f"http://127.0.0.1:{h.port}/{path}",
                content=await request.body(),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
            )
        except httpx.HTTPError as e:
            raise HTTPException(502, f"harness unreachable: {e.__class__.__name__}") from e
    return Response(r.content, r.status_code, media_type="application/json")
