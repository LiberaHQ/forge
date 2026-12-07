"""Promotion, deployments, and the OpenAI-compatible gateway."""

from __future__ import annotations

import functools
import json
import random
import re
import time
import uuid
from datetime import UTC, date, datetime
from typing import Any, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from .. import credits, serving_switch
from ..db import SessionLocal, get_db
from ..models import (
    Checkpoint,
    Conversation,
    Deployment,
    DeploymentStatus,
    DeploymentUsage,
    Project,
    PromotionStatus,
    Router,
    Run,
    RunEvent,
    RunKind,
    Secret,
    ServingNode,
    User,
    adapter_name,
)
from ..schemas import CheckpointOut, RunOut
from ..security import current_user, encrypt
from ..settings import get_settings
from ..storage import get_storage
from .deps import project_for, run_for, visible_projects
from .routing import pick, rate_limited

router = APIRouter(prefix="/v1", tags=["deploy"])
NAME = r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,99}$"
NODE_STALE_SECONDS = 60


def served_name(d: Deployment) -> str:
    """What the model server calls this deployment: its live adapter, or the base model itself."""
    if d.checkpoint_id is None:
        return d.base_model
    return adapter_name(d.id, d.live_version or d.version)


TRACEPARENT = re.compile(r"^[0-9a-f]{2}-([0-9a-f]{32})-[0-9a-f]{16}-[0-9a-f]{2}$")


def trace_id_from(hdrs: Any) -> str:
    """X-Ancore-Trace-Id, W3C traceparent, or X-Trace-Id (32 lowercase hex); a new one otherwise."""
    for h in ("x-ancore-trace-id", "x-forge-trace-id", "x-trace-id"):  # x-forge-: clients from before the rename
        v = (hdrs.get(h) or "").strip()
        if v:
            return v[:64]
    m = TRACEPARENT.match((hdrs.get("traceparent") or "").strip().lower())
    if m and m.group(1) != "0" * 32:
        return m.group(1)
    return uuid.uuid4().hex


def checkpoint_for(db: Session, user: User, checkpoint_id: uuid.UUID) -> tuple[Checkpoint, Run]:
    ck = db.get(Checkpoint, checkpoint_id)
    if ck is None:
        raise HTTPException(404, "checkpoint not found")
    return ck, run_for(db, user, ck.run_id)


@router.get("/checkpoints/{checkpoint_id}", response_model=CheckpointOut)
def get_checkpoint(checkpoint_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return checkpoint_for(db, user, checkpoint_id)[0]


@router.get("/checkpoints/{checkpoint_id}/files")
def checkpoint_files(checkpoint_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Download links for the checkpoint's adapter files (load them with PEFT on top of the base model)."""
    ck, _ = checkpoint_for(db, user, checkpoint_id)
    if not ck.r2_prefix.startswith("runs/"):
        raise HTTPException(409, "this checkpoint only lives on the GPU machine; download a stored checkpoint")
    st = get_storage()
    return [
        {"path": k[len(ck.r2_prefix) :].lstrip("/"), "size": n, "url": st.download_url(k)}
        for k, n in st.list_keys(f"{ck.r2_prefix}/")
    ]


@router.delete("/checkpoints/{checkpoint_id}", status_code=204)
def delete_checkpoint(checkpoint_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Delete a checkpoint and its stored files. Refused while a deployment (or one of its versions) uses it."""
    from ..models import DeploymentVersion

    ck, _ = checkpoint_for(db, user, checkpoint_id)
    used = db.scalar(select(Deployment).where(Deployment.checkpoint_id == ck.id)) or db.scalar(
        select(DeploymentVersion).where(DeploymentVersion.checkpoint_id == ck.id)
    )
    if used is not None:
        raise HTTPException(
            409, "a deployment uses this checkpoint (or an earlier version of one does); delete that first"
        )
    st = get_storage()
    for prefix in filter(None, (ck.r2_prefix if ck.r2_prefix.startswith("runs/") else None, ck.promoted_prefix)):
        for key, _ in st.list_keys(f"{prefix}/"):
            st.delete(key)
    db.delete(ck)
    db.commit()
    return Response(status_code=204)


@router.post("/checkpoints/{checkpoint_id}/promote", response_model=RunOut | CheckpointOut)
def promote(checkpoint_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Copy the adapter to a stable place and test-load it on the GPU. Only available checkpoints deploy."""
    ck, run = checkpoint_for(db, user, checkpoint_id)
    if not ck.r2_prefix.startswith("runs/"):
        raise HTTPException(409, "only a run's final checkpoint (stored, not on the GPU machine) can be promoted")
    if ck.promotion_status == PromotionStatus.available:
        return ck
    if ck.promotion_status == PromotionStatus.pending:
        raise HTTPException(409, "promotion already in progress")
    ck.promotion_status, ck.promotion_error = PromotionStatus.pending, None
    job = Run(
        project_id=run.project_id,
        user_id=user.id,
        kind=RunKind.promote,
        spec={"checkpoint_id": str(ck.id), "model": run.spec.get("model")},
    )
    db.add(job)
    db.flush()
    db.add(RunEvent(run_id=job.id, message=f"promotion queued for checkpoint {ck.step} of run {str(run.id)[:8]}"))
    db.commit()
    db.refresh(job)
    return job


HF_REPO = r"^[a-zA-Z0-9][a-zA-Z0-9._-]*/[a-zA-Z0-9][a-zA-Z0-9._-]*$"


class HfDeployIn(BaseModel):
    repo_id: str | None = Field(default=None, max_length=200)
    name: str | None = Field(default=None, max_length=100)
    private: bool = True
    secret: str = Field(default="HF_TOKEN", min_length=1, max_length=100)
    token_source: Literal["auto", "platform", "secret"] = "auto"
    token: str | None = Field(default=None, max_length=500)
    commit_message: str | None = Field(default=None, max_length=500)
    model_card: str | None = Field(default=None, max_length=50_000)


def _resolve_hf_repo(body: HfDeployIn) -> str:
    raw = (body.repo_id or body.name or "").strip()
    if not raw:
        raise HTTPException(422, "give 'name' (model name) or 'repo_id' (<org>/<name>)")
    if "/" not in raw:
        org = get_settings().hf_org.strip()
        if not org:
            raise HTTPException(422, "give repo_id as '<org-or-user>/<name>' (ANCORE_HF_ORG is not configured)")
        raw = f"{org}/{raw}"
    if not re.fullmatch(HF_REPO, raw):
        raise HTTPException(422, f"invalid Hugging Face repo_id '{raw}'")
    return raw


@router.get("/huggingface/config")
def huggingface_config(user: User = Depends(current_user)) -> dict:
    s = get_settings()
    return {"org": s.hf_org.strip() or None, "configured": bool(s.hf_token.strip())}


def _queue_hf_deploy(db: Session, ck: Checkpoint, run: Run, user: User, body: HfDeployIn) -> Run:
    if not ck.r2_prefix.startswith("runs/"):
        raise HTTPException(
            409, "only a run's final checkpoint (stored, not on the GPU machine) can be pushed to Hugging Face"
        )
    repo_id = _resolve_hf_repo(body)
    token_source = body.token_source
    raw_token = (body.token or "").strip()
    if raw_token:
        s = db.scalar(select(Secret).where(Secret.project_id == run.project_id, Secret.key == body.secret))
        if s is None:
            db.add(Secret(project_id=run.project_id, key=body.secret, value_encrypted=encrypt(raw_token)))
        else:
            s.value_encrypted = encrypt(raw_token)
        db.flush()
        if token_source == "auto":
            token_source = "secret"
    has_secret = db.scalar(select(Secret.id).where(Secret.project_id == run.project_id, Secret.key == body.secret))
    has_platform = bool(get_settings().hf_token.strip())
    if token_source == "platform" and not has_platform:
        raise HTTPException(422, "ANCORE_HF_TOKEN is not configured on the platform")
    if token_source == "secret" and has_secret is None:
        raise HTTPException(422, f"secret '{body.secret}' is not set in this project")
    if token_source == "auto" and has_secret is None and not has_platform:
        raise HTTPException(
            422,
            f"secret '{body.secret}' is not set in this project and ANCORE_HF_TOKEN is not configured",
        )
    effective_source = "secret" if (token_source == "auto" and has_secret is not None) else (
        "platform" if token_source == "auto" else token_source
    )
    private = False if effective_source == "platform" else body.private
    job = Run(
        project_id=run.project_id,
        user_id=user.id,
        kind=RunKind.hf_deploy,
        spec={
            "checkpoint_id": str(ck.id),
            "repo_id": repo_id,
            "private": private,
            "secret": body.secret,
            "token_source": effective_source,
            "model": run.spec.get("model"),
            **({"commit_message": body.commit_message} if body.commit_message else {}),
            **({"model_card": body.model_card.strip()} if (body.model_card or "").strip() else {}),
        },
    )
    db.add(job)
    db.flush()
    visibility = "private" if private else "public"
    db.add(
        RunEvent(
            run_id=job.id,
            message=f"Hugging Face deploy queued for checkpoint {ck.step} -> {repo_id} ({visibility})",
        )
    )
    db.commit()
    db.refresh(job)
    return job


@router.post("/checkpoints/{checkpoint_id}/huggingface", response_model=RunOut, status_code=201)
def deploy_checkpoint_hf(
    checkpoint_id: uuid.UUID,
    body: HfDeployIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """Queue a job to push a checkpoint's LoRA adapter to a Hugging Face Hub repository."""
    ck, run = checkpoint_for(db, user, checkpoint_id)
    return _queue_hf_deploy(db, ck, run, user, body)


@router.post("/deployments/{deployment_id}/huggingface", response_model=RunOut, status_code=201)
def deploy_deployment_hf(
    deployment_id: uuid.UUID,
    body: HfDeployIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    """Queue a job to push a deployment's custom checkpoint adapter to a Hugging Face Hub repository."""
    d = deployment_for(db, user, deployment_id)
    if d.checkpoint_id is None:
        raise HTTPException(409, "base-model deployments have no custom adapter to push to Hugging Face")
    ck, run = checkpoint_for(db, user, d.checkpoint_id)
    return _queue_hf_deploy(db, ck, run, user, body)


class DeploymentIn(BaseModel):
    name: str = Field(pattern=NAME)
    gpu: str | None = None  # which GPU serves it: none = the workspace's default, "shared", or a rented GPU's id
    checkpoint_id: uuid.UUID | None = None  # a promoted checkpoint...
    model: str | None = None  # ...or a base model by name, e.g. Qwen/Qwen3-0.6B


class DeploymentOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    model: str  # what clients send: "<project>/<name>"
    checkpoint_id: uuid.UUID | None
    base_model: str
    status: DeploymentStatus
    error: str | None
    zdr: bool = False
    online_eval: dict | None = None
    defaults: dict | None = None
    version: int = 1
    live_version: int | None = None
    tags: list | None = None
    gpu: str | None = None  # the GPU it asked for (None = the workspace's default)
    served_on: str | None = None  # where it's served right now: "shared" or a rented GPU's id
    serving_enabled: bool = True
    created_at: datetime


def _out(db: Session, d: Deployment) -> DeploymentOut:
    p = db.get(Project, d.project_id)
    status = d.status
    on = serving_switch.node_id_for_deployment(db, d, p.org_id)
    if not d.serving_enabled and status != DeploymentStatus.failed:
        status = DeploymentStatus.offline
    elif status == DeploymentStatus.ready and (_dep_node(db, d) is None or not serving_switch.is_on(db, p.org_id, on)):
        # "ready" in the database means loaded the last time a server ran; nothing answers without one
        status = DeploymentStatus.offline
    return DeploymentOut(
        id=d.id,
        gpu=d.gpu,
        served_on="shared" if on == serving_switch.NODE else on,
        project_id=d.project_id,
        name=d.name,
        model=f"{p.name}/{d.name}",
        checkpoint_id=d.checkpoint_id,
        base_model=d.base_model,
        status=status,
        error=d.error,
        zdr=d.zdr,
        online_eval=d.online_eval,
        defaults=d.defaults,
        version=d.version or 1,
        live_version=d.live_version,
        tags=d.tags,
        serving_enabled=d.serving_enabled,
        created_at=d.created_at,
    )


def deployment_for(db: Session, user: User, deployment_id: uuid.UUID) -> Deployment:
    d = db.get(Deployment, deployment_id)
    if d is None:
        raise HTTPException(404, "deployment not found")
    project_for(db, user, d.project_id)
    return d


@router.post("/projects/{project_id}/deployments", response_model=DeploymentOut, status_code=201)
def deploy(
    project_id: uuid.UUID, body: DeploymentIn, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    project_for(db, user, project_id)
    ok, why = credits.can_deploy(db, user)
    if not ok:
        raise HTTPException(402, why)
    if (body.checkpoint_id is None) == (body.model is None):
        raise HTTPException(422, "give checkpoint_id (a promoted checkpoint) or model (a base model), not both")
    zdr = bool(user.org.zdr_default)
    gpu = check_gpu(db, user.org_id, body.gpu)
    if body.model:
        d = Deployment(project_id=project_id, name=body.name, checkpoint_id=None, base_model=body.model, zdr=zdr)
    else:
        ck, run = checkpoint_for(db, user, body.checkpoint_id)
        if ck.promotion_status != PromotionStatus.available:
            raise HTTPException(
                409, f"checkpoint is {ck.promotion_status.value}: promote it first (ancore checkpoints promote <id>)"
            )
        d = Deployment(
            project_id=project_id, name=body.name, checkpoint_id=ck.id, base_model=run.spec.get("model", ""), zdr=zdr
        )
    d.gpu = gpu
    db.add(d)
    credits.charge_deploy(db, user, body.name)
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(409, f"deployment '{body.name}' already exists in this project") from e
    db.refresh(d)
    return _out(db, d)


def check_gpu(db: Session, org_id, gpu: str | None) -> str | None:
    """A GPU a deployment or run may name: "shared", or one of the workspace's rented GPUs (not given back)."""
    if not gpu or gpu == "default":
        return None
    if gpu == serving_switch.SHARED:
        return gpu
    from ..models import GpuRental
    from ..rentals import ACTIVE

    r = db.scalar(select(GpuRental).where(GpuRental.org_id == org_id, GpuRental.target_name == gpu))
    if r is None or r.status not in ACTIVE:
        raise HTTPException(422, f"'{gpu}' isn't one of your workspace's GPUs; see the GPUs page")
    return gpu


class GpuIn(BaseModel):
    gpu: str | None = None


@router.post("/deployments/{deployment_id}/gpu", response_model=DeploymentOut)
def move_deployment(
    deployment_id: uuid.UUID, body: GpuIn, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    """Serve this deployment on another GPU: it loads there and stops answering from the old one."""
    d = deployment_for(db, user, deployment_id)
    org_id = db.get(Project, d.project_id).org_id
    before = serving_switch.placements(db, org_id)
    d.gpu = check_gpu(db, org_id, body.gpu)
    if d.serving_enabled and d.status in (DeploymentStatus.ready, DeploymentStatus.failed):
        d.status, d.error = DeploymentStatus.provisioning, None  # it loads on the new GPU
    # served on the old GPU: keeps being served on the new one; the old one stops if nothing else is on it
    serving_switch.carry(db, org_id, before)
    db.commit()
    return _out(db, d)


@router.get("/projects/{project_id}/deployments", response_model=list[DeploymentOut])
def list_deployments(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project_for(db, user, project_id)
    rows = db.scalars(select(Deployment).where(Deployment.project_id == project_id).order_by(Deployment.created_at))
    return [_out(db, d) for d in rows]


@router.get("/deployments/{deployment_id}", response_model=DeploymentOut)
def get_deployment(deployment_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _out(db, deployment_for(db, user, deployment_id))


@router.delete("/deployments/{deployment_id}", status_code=204)
def delete_deployment(deployment_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The serving manager unloads its adapter on its next pass."""
    deployment = deployment_for(db, user, deployment_id)
    project = db.get(Project, deployment.project_id)
    node_id = serving_switch.node_id_for_deployment(db, deployment, project.org_id)
    db.delete(deployment)
    db.flush()
    serving_switch.stop_if_idle(db, project.org_id, node_id, user.id)
    db.commit()
    return Response(status_code=204)


class DeploymentServingIn(BaseModel):
    enabled: bool


@router.post("/deployments/{deployment_id}/serving")
def set_deployment_serving(
    deployment_id: uuid.UUID,
    body: DeploymentServingIn,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Enable a model on its assigned GPU, or unload only this model."""
    deployment = deployment_for(db, user, deployment_id)
    project = db.get(Project, deployment.project_id)
    node_id = serving_switch.node_id_for_deployment(db, deployment, project.org_id)

    if body.enabled:
        if not serving_switch.is_on(db, project.org_id, node_id):
            ok, why = credits.can_use(db, user)
            if not ok:
                raise HTTPException(402, why)
        other_orgs = serving_switch.orgs_on(db, node_id) - {project.org_id}
        other_models = db.scalars(
            select(Deployment)
            .join(Project, Project.id == Deployment.project_id)
            .where(
                Project.org_id == project.org_id,
                Deployment.serving_enabled.is_(True),
                Deployment.status != DeploymentStatus.failed,
                Deployment.id != deployment.id,
            )
        )
        models_on_node = [
            model
            for model in other_models
            if serving_switch.node_id_for_deployment(db, model, project.org_id) == node_id
        ]
        if any(model.base_model != deployment.base_model for model in models_on_node):
            raise HTTPException(409, "disable or move models with a different base model before enabling this one")
        node = serving_switch.node(db, node_id)
        if other_orgs and node.base_model != deployment.base_model:
            raise HTTPException(
                409,
                f"the shared GPU is serving {node.base_model} for other workspaces right now; "
                "this model needs a different base model",
            )
        if not other_orgs and not models_on_node:
            node.base_model = deployment.base_model
        if deployment.status == DeploymentStatus.failed:
            deployment.status, deployment.error = DeploymentStatus.provisioning, None
        deployment.serving_enabled = True
        serving_switch.set_on(db, project.org_id, node_id, user.id, True)
    else:
        deployment.serving_enabled = False
        db.flush()
        serving_switch.stop_if_idle(db, project.org_id, node_id, user.id)

    db.commit()
    return {"deployment_id": str(deployment.id), "enabled": deployment.serving_enabled, "node_id": node_id}


@router.get("/deployments/{deployment_id}/usage")
def usage(deployment_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    deployment_for(db, user, deployment_id)
    rows = db.scalars(
        select(DeploymentUsage).where(DeploymentUsage.deployment_id == deployment_id).order_by(DeploymentUsage.day)
    )
    return [
        {
            "day": r.day.isoformat(),
            "requests": r.requests,
            "prompt_tokens": r.prompt_tokens,
            "completion_tokens": r.completion_tokens,
            "errors": r.errors,
        }
        for r in rows
    ]


# --- gateway ------------------------------------------------------------------------


def oai_error(status: int, message: str, retry_after: int | None = None) -> JSONResponse:
    headers = {"Retry-After": str(retry_after)} if retry_after else None
    return JSONResponse(
        {"error": {"message": message, "type": "ancore_error", "code": status}}, status, headers=headers
    )


def record_usage(
    deployment_id: uuid.UUID, prompt: int, completion: int, error: bool = False, user_id: uuid.UUID | None = None
) -> None:
    """Count a request; with user_id, also charge that person's credit for its tokens."""
    with SessionLocal() as db:
        if user_id is not None and prompt + completion > 0:
            d = db.get(Deployment, deployment_id)
            credits.charge_tokens(db, user_id, deployment_id, d.name if d else "deployment", prompt + completion)
        stmt = insert(DeploymentUsage).values(
            deployment_id=deployment_id,
            day=date.today(),
            requests=1,
            prompt_tokens=prompt,
            completion_tokens=completion,
            errors=int(error),
        )
        db.execute(
            stmt.on_conflict_do_update(
                index_elements=["deployment_id", "day"],
                set_={
                    "requests": DeploymentUsage.requests + 1,
                    "prompt_tokens": DeploymentUsage.prompt_tokens + prompt,
                    "completion_tokens": DeploymentUsage.completion_tokens + completion,
                    "errors": DeploymentUsage.errors + int(error),
                },
            )
        )
        db.commit()


async def _shadow(url: str, body: dict, dep_id: uuid.UUID) -> None:
    try:
        async with httpx.AsyncClient(timeout=600) as c:
            r = await c.post(url, json=body)
        u = (r.json().get("usage") or {}) if r.status_code < 400 else {}
        record_usage(dep_id, u.get("prompt_tokens", 0), u.get("completion_tokens", 0), error=r.status_code >= 400)
    except (httpx.HTTPError, ValueError):
        record_usage(dep_id, 0, 0, error=True)


def _dep_node(db: Session, d: Deployment) -> ServingNode | None:
    """The model server that serves this deployment (the GPU it names, the workspace's default, or the shared
    one), if it answers."""
    return _node_by_id(db, serving_switch.node_id_for_deployment(db, d))


def _node(db: Session, org_id=None) -> ServingNode | None:
    """The model server that serves this workspace by default (its default GPU, or the shared one), if it answers."""
    return _node_by_id(db, serving_switch.node_id_for(db, org_id) if org_id is not None else "default")


def _node_by_id(db: Session, node_id: str) -> ServingNode | None:
    n = db.get(ServingNode, node_id)
    if n is None or not n.healthy or not n.url or n.heartbeat_at is None:
        return None
    if (datetime.now(UTC) - n.heartbeat_at).total_seconds() > NODE_STALE_SECONDS:
        return None
    return n


@router.get("/models")
def gateway_models(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """OpenAI-style list of your ready deployments."""
    rows = db.execute(
        select(Deployment, Project)
        .join(Project, Project.id == Deployment.project_id)
        .where(
            visible_projects(user),
            Deployment.status == DeploymentStatus.ready,
            Deployment.serving_enabled.is_(True),
        )
    ).all()
    routers = db.execute(
        select(Router, Project).join(Project, Project.id == Router.project_id).where(visible_projects(user))
    ).all()
    data_routers = [
        {
            "id": f"{p.name}/{r.name}",
            "object": "model",
            "created": int(r.created_at.timestamp()),
            "owned_by": "ancore-router",
        }
        for r, p in routers
    ]
    return {
        "object": "list",
        "data": [
            {
                "id": f"{p.name}/{d.name}",
                "object": "model",
                "created": int(d.created_at.timestamp()),
                "owned_by": "ancore",
            }
            for d, p in rows
        ]
        + data_routers,
    }


@router.get("/chat/models")
def chat_models(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """Everything you could chat with (the console's Chat page): your deployments with whether they answer right now,
    and your routers. status: ready, offline (no serving machine is up), provisioning or failed."""
    ups: dict = {}

    def answers(org_id) -> bool:  # this workspace's serving is on and its model server answers
        if org_id not in ups:
            ups[org_id] = any(
                serving_switch.is_on(db, org_id, node_id) and _node_by_id(db, node_id) is not None
                for node_id in serving_switch.nodes_for_org(db, org_id)
            )
        return ups[org_id]

    rows = db.execute(
        select(Deployment, Project)
        .join(Project, Project.id == Deployment.project_id)
        .where(visible_projects(user))
        .order_by(Project.name, Deployment.name)
    ).all()
    out = []
    for d, p in rows:
        status = d.status.value
        node_id = serving_switch.node_id_for_deployment(db, d, p.org_id)
        if not d.serving_enabled and d.status != DeploymentStatus.failed:
            status = "offline"
        elif d.status == DeploymentStatus.ready and not (
            serving_switch.is_on(db, p.org_id, node_id) and _dep_node(db, d) is not None
        ):
            status = "offline"
        out.append(
            {
                "id": f"{p.name}/{d.name}",
                "kind": "deployment",
                "project": p.name,
                "name": d.name,
                "base_model": d.base_model,
                "fine_tuned": d.checkpoint_id is not None,
                "status": status,
                "defaults": d.defaults or {},
            }
        )
    for r, p in db.execute(
        select(Router, Project).join(Project, Project.id == Router.project_id).where(visible_projects(user))
    ).all():
        out.append(
            {
                "id": f"{p.name}/{r.name}",
                "kind": "router",
                "project": p.name,
                "name": r.name,
                "base_model": "",
                "fine_tuned": True,
                "status": "ready" if answers(p.org_id) else "offline",
                "defaults": {},
            }
        )
    return {"serving": answers(user.org_id), "models": out}


async def _decide(node_url: str, body: dict) -> dict:
    async with httpx.AsyncClient(timeout=60) as c:
        r = await c.post(f"{node_url}/v1/decide", json=body)
    if r.status_code >= 400:
        raise HTTPException(r.status_code if r.status_code < 500 else 502, r.text[:300])
    return r.json()


async def _decide_label(db: Session, dm: Deployment, messages: list[dict]) -> str | None:
    """The decision model's label for a chat request (routers with policy "decision")."""
    node = _dep_node(db, dm)
    if node is None:
        return None
    try:
        out = await _decide(
            node.url, {"model": adapter_name(dm.id, dm.live_version or dm.version), "messages": messages}
        )
    except (HTTPException, httpx.HTTPError, ValueError):
        return None
    record_usage(dm.id, out.get("usage", {}).get("prompt_tokens", 0), 0)
    return out.get("label")


@router.post("/decide")
async def gateway_decide(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Ask a decision model: {"model": "<project>/<deployment>", "input": "..." | "messages": [...],
    "labels"?: [...]} -> {"label", "probs"}."""
    try:
        body: dict[str, Any] = await request.json()
    except ValueError:
        return oai_error(400, "body must be JSON")
    proj_name, _, dep_name = str(body.get("model", "")).partition("/")
    project = db.scalar(select(Project).where(visible_projects(user), Project.name == proj_name))
    row = (
        db.scalar(select(Deployment).where(Deployment.project_id == project.id, Deployment.name == dep_name))
        if project
        else None
    )
    if row is None:
        return oai_error(404, f"deployment '{body.get('model')}' not found")
    ok, why = credits.can_use(db, user)
    if not ok:
        return oai_error(402, why)
    if not serving_switch.deployment_on(db, row):
        return oai_error(503, "serving is off for this workspace: start it on the Inference page", 60)
    if row.status != DeploymentStatus.ready:
        return oai_error(503, f"deployment is {row.status.value}", 30)
    node = _dep_node(db, row)
    if node is None:
        return oai_error(503, "no healthy serving machine right now", 30)
    public = body["model"]
    body["model"] = served_name(row)
    try:
        out = await _decide(node.url, body)
    except HTTPException as e:
        record_usage(row.id, 0, 0, error=True)
        return oai_error(e.status_code, str(e.detail))
    except httpx.HTTPError as e:
        record_usage(row.id, 0, 0, error=True)
        return oai_error(502, f"serving machine error: {e}")
    record_usage(row.id, out.get("usage", {}).get("prompt_tokens", 0), 0, user_id=user.id)
    return {**out, "model": public}


@router.post("/chat/completions")
async def gateway_chat(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """OpenAI-compatible chat completions for model "<project>/<name>"."""
    try:
        body: dict[str, Any] = await request.json()
    except ValueError:
        return oai_error(400, "body must be JSON")
    return await chat_core(body, request.headers, user, db)


@router.post("/messages")
async def gateway_messages(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Anthropic Messages API format for the same deployments and routers (x-api-key or Bearer auth)."""
    from ..anthropic_compat import from_openai, sse, to_openai

    try:
        body: dict[str, Any] = await request.json()
    except ValueError:
        return JSONResponse(
            {"type": "error", "error": {"type": "invalid_request_error", "message": "body must be JSON"}}, 400
        )
    oai = to_openai(body)
    resp = await chat_core({**oai, "stream": False}, request.headers, user, db)
    payload = json.loads(bytes(resp.body)) if hasattr(resp, "body") else {}
    if resp.status_code >= 400:
        msg = (payload.get("error") or {}).get("message", "request failed")
        kind = {401: "authentication_error", 404: "not_found_error", 429: "rate_limit_error"}.get(
            resp.status_code, "api_error"
        )
        return JSONResponse(
            {"type": "error", "error": {"type": kind, "message": msg}}, resp.status_code, headers=dict(resp.headers)
        )
    message = from_openai(payload, body.get("model", ""))
    keep = {k: v for k, v in resp.headers.items() if k.lower().startswith("x-ancore") or k.lower() == "retry-after"}
    if body.get("stream"):
        return Response(sse(message), media_type="text/event-stream", headers=keep, background=resp.background)
    return JSONResponse(message, headers=keep, background=resp.background)


async def chat_core(body: dict[str, Any], hdrs: Any, user: User, db: Session) -> Response:
    """The gateway itself; /v1/messages (Anthropic format) converts and calls this too."""
    public = str(body.get("model", ""))
    proj_name, _, dep_name = public.partition("/")
    project = db.scalar(select(Project).where(visible_projects(user), Project.name == proj_name))
    row = None
    rt = None
    routed_to = None
    shadow_to = None
    if project is not None:
        row = db.scalar(select(Deployment).where(Deployment.project_id == project.id, Deployment.name == dep_name))
        rt = None if row else db.scalar(select(Router).where(Router.project_id == project.id, Router.name == dep_name))
        if rt is not None:
            if rt.rate_limit_rpm:
                wait = rate_limited(rt.id, hdrs.get("authorization", ""), rt.rate_limit_rpm)
                if wait:
                    return oai_error(429, f"rate limit of {rt.rate_limit_rpm} requests/minute reached", wait)
            deps = {d.name: d for d in db.scalars(select(Deployment).where(Deployment.project_id == project.id))}
            ready = {n for n, d in deps.items() if d.status == DeploymentStatus.ready and d.serving_enabled}
            routed_to = None
            if rt.policy == "decision" and rt.decision_model in ready:
                label = await _decide_label(db, deps[rt.decision_model], body.get("messages") or [])
                target = (rt.label_targets or {}).get(label or "")
                if target in ready:
                    routed_to = target
            routed_to = routed_to or pick(rt.targets, ready)  # weighted pick if the decision didn't settle it
            if routed_to is None:
                return oai_error(503, f"no deployment behind router '{rt.name}' is ready", 30)
            row = deps[routed_to]
            if rt.shadow and rt.shadow in ready and random.random() < rt.shadow_fraction:
                shadow_to = deps[rt.shadow]
    if row is None:
        return oai_error(404, f"model '{public}' not found; use '<project>/<deployment or router>' (GET /v1/models)")
    ok, why = credits.can_use(db, user)
    if not ok:
        return oai_error(402, why)
    payer = user.id
    if not row.serving_enabled:
        return oai_error(503, "this deployment is disabled for serving", 60)
    if not serving_switch.deployment_on(db, row):
        return oai_error(503, "serving is off for this workspace: start it on the Inference page", 60)
    if row.status != DeploymentStatus.ready:
        return oai_error(503, f"deployment is {row.status.value}" + (f": {row.error}" if row.error else ""), 30)
    node = _dep_node(db, row)
    if node is None:
        return oai_error(503, "no healthy serving machine right now", 30)
    dep_id, upstream = row.id, f"{node.url}/v1/chat/completions"
    for k, v in (row.defaults or {}).items():  # the deployment's sampling defaults; the request wins
        if body.get(k) is None:
            body[k] = v
    body["model"] = served_name(row)
    trace_id = trace_id_from(hdrs)
    headers = {"X-Ancore-Trace-Id": trace_id, "X-Trace-Id": trace_id}
    if routed_to:
        headers["X-Ancore-Routed-To"] = routed_to
    # a copy of the request goes to the shadow deployment after the answer is sent; its reply is discarded
    shadow = (
        BackgroundTask(
            _shadow,
            f"{node.url}/v1/chat/completions",
            {**body, "model": served_name(shadow_to), "stream": False},
            shadow_to.id,
        )
        if shadow_to is not None
        else None
    )
    client = httpx.AsyncClient(timeout=httpx.Timeout(600, connect=10))
    t0 = time.monotonic()
    log = functools.partial(
        record_conversation, dep_id, rt.id if rt else None, trace_id, None if row.zdr else body.get("messages"), row.zdr
    )

    if not body.get("stream"):
        try:
            r = await client.post(upstream, json=body)
        except httpx.HTTPError as e:
            record_usage(dep_id, 0, 0, error=True)
            log(None, 502, t0)
            return oai_error(502, f"serving machine unreachable: {e.__class__.__name__}")
        finally:
            await client.aclose()
        if r.status_code >= 400:
            record_usage(dep_id, 0, 0, error=True)
            log(None, 502, t0)
            return oai_error(502, f"serving machine error {r.status_code}: {r.text[:300]}")
        data = r.json()
        data["model"] = public
        u = data.get("usage") or {}
        record_usage(dep_id, u.get("prompt_tokens", 0), u.get("completion_tokens", 0), user_id=payer)
        text = (data.get("choices") or [{}])[0].get("message", {}).get("content")
        log(text, 200, t0, prompt_tokens=u.get("prompt_tokens", 0), completion_tokens=u.get("completion_tokens", 0))
        return JSONResponse(data, headers=headers, background=shadow)

    async def relay():
        pieces: list[str] = []
        first = None
        ok = False
        try:
            async with client.stream("POST", upstream, json=body) as r:
                if r.status_code >= 400:
                    err = {"error": {"message": f"serving machine error {r.status_code}", "code": 502}}
                    yield f"data: {json.dumps(err)}\n\n"
                    return
                async for line in r.aiter_lines():
                    if not line:
                        continue
                    if line.startswith("data: {"):
                        try:
                            delta = json.loads(line[6:])["choices"][0].get("delta", {}).get("content")
                        except (ValueError, KeyError, IndexError):
                            delta = None
                        if delta:
                            first = first or time.monotonic()
                            pieces.append(delta)
                        line = line.replace(f'"model": "{dep_id}"', f'"model": "{public}"')
                    yield line + "\n\n"
                ok = True
        finally:
            await client.aclose()
            # Streaming responses carry no usage block: count streamed pieces (about one token each).
            record_usage(dep_id, 0, len(pieces), error=not ok, user_id=payer)
            log(
                "".join(pieces) if ok else None,
                200 if ok else 502,
                t0,
                stream=True,
                first_token_ms=int((first - t0) * 1000) if first else None,
                completion_tokens=len(pieces),
            )

    return StreamingResponse(relay(), media_type="text/event-stream", headers=headers, background=shadow)


def record_conversation(
    deployment_id: uuid.UUID,
    router_id: uuid.UUID | None,
    trace_id: str,
    messages: list | None,
    zdr: bool,
    response: str | None,
    status_code: int,
    t0: float,
    *,
    stream: bool = False,
    first_token_ms: int | None = None,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
) -> None:
    """Every gateway request leaves a record; under zero data retention only the numbers are kept."""
    with SessionLocal() as db:
        db.add(
            Conversation(
                deployment_id=deployment_id,
                router_id=router_id,
                trace_id=trace_id,
                messages=None if zdr else messages,
                response=None if zdr else response,
                status_code=status_code,
                stream=stream,
                latency_ms=int((time.monotonic() - t0) * 1000),
                first_token_ms=first_token_ms,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
            )
        )
        db.commit()


def heartbeat_ok(n: ServingNode) -> bool:
    return n.heartbeat_at is not None and time.time() - n.heartbeat_at.timestamp() < NODE_STALE_SECONDS
