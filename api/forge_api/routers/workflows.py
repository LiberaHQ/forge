"""Workflows (steps with gates and approvals) and deployment versions."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import workflows as engine
from ..db import get_db
from ..models import Deployment, DeploymentVersion, User, Workflow, WorkflowStatus
from ..security import current_user
from ..versions import ensure_first_version, rollback, swap_checkpoint
from .deploy import _out, checkpoint_for, deployment_for
from .deps import project_for

router = APIRouter(prefix="/v1", tags=["workflows"])


class WorkflowIn(BaseModel):
    spec: dict[str, Any] | None = None
    yaml: str | None = None  # the same workflow as YAML text (the console's editor sends this)
    name: str | None = None

    def parsed(self) -> dict[str, Any]:
        if self.spec is not None:
            return self.spec
        import yaml as _yaml

        try:
            data = _yaml.safe_load(self.yaml or "")
        except _yaml.YAMLError as e:
            raise HTTPException(422, f"that isn't valid YAML: {str(e).splitlines()[0]}") from e
        if not isinstance(data, dict):
            raise HTTPException(422, "a workflow is a mapping with name and steps")
        return data


class WorkflowOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    name: str
    status: WorkflowStatus
    step_index: int
    steps: list[dict[str, Any]]
    state: dict[str, Any]
    error: str | None
    tags: list | None
    created_at: datetime
    finished_at: datetime | None


def _wf_out(w: Workflow) -> WorkflowOut:
    return WorkflowOut(
        id=w.id,
        project_id=w.project_id,
        name=w.name,
        status=w.status,
        step_index=w.step_index,
        steps=w.spec.get("steps", []),
        state=w.state or {},
        error=w.error,
        tags=w.tags,
        created_at=w.created_at,
        finished_at=w.finished_at,
    )


def workflow_for(db: Session, user: User, wid: uuid.UUID) -> Workflow:
    w = db.get(Workflow, wid)
    if w is None:
        raise HTTPException(404, "workflow not found")
    project_for(db, user, w.project_id)
    return w


@router.post("/projects/{project_id}/workflows", response_model=WorkflowOut, status_code=201)
def create_workflow(
    project_id: uuid.UUID, body: WorkflowIn, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    project_for(db, user, project_id)
    try:
        wf = engine.start(db, project_id, body.parsed(), body.name, user_id=user.id)
        engine.advance(db)  # queue the first step right away
    except engine.WorkflowError as e:
        raise HTTPException(422, str(e)) from e
    db.refresh(wf)
    return _wf_out(wf)


@router.post("/projects/{project_id}/workflows/validate")
def validate_workflow(project_id: uuid.UUID, body: WorkflowIn, user: User = Depends(current_user)) -> dict:
    spec = body.parsed()
    try:
        engine.validate(spec)
    except engine.WorkflowError as e:
        raise HTTPException(422, str(e)) from e
    return {"ok": True, "steps": [s["name"] for s in spec["steps"]]}


@router.get("/projects/{project_id}/workflows", response_model=list[WorkflowOut])
def list_workflows(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project_for(db, user, project_id)
    rows = db.scalars(
        select(Workflow).where(Workflow.project_id == project_id).order_by(Workflow.created_at.desc()).limit(200)
    )
    return [_wf_out(w) for w in rows]


@router.get("/workflows/{workflow_id}", response_model=WorkflowOut)
def get_workflow(workflow_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _wf_out(workflow_for(db, user, workflow_id))


class Decision(BaseModel):
    note: str | None = None


@router.post("/workflows/{workflow_id}/approve", response_model=WorkflowOut)
def approve(
    workflow_id: uuid.UUID,
    body: Decision | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    try:
        return _wf_out(
            engine.decide(db, workflow_for(db, user, workflow_id), True, user.email, (body or Decision()).note)
        )
    except engine.WorkflowError as e:
        raise HTTPException(409, str(e)) from e


@router.post("/workflows/{workflow_id}/reject", response_model=WorkflowOut)
def reject(
    workflow_id: uuid.UUID,
    body: Decision | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    try:
        return _wf_out(
            engine.decide(db, workflow_for(db, user, workflow_id), False, user.email, (body or Decision()).note)
        )
    except engine.WorkflowError as e:
        raise HTTPException(409, str(e)) from e


@router.post("/workflows/{workflow_id}/cancel", response_model=WorkflowOut)
def cancel(workflow_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    try:
        return _wf_out(engine.cancel(db, workflow_for(db, user, workflow_id)))
    except engine.WorkflowError as e:
        raise HTTPException(409, str(e)) from e


@router.post("/workflows/{workflow_id}/retry", response_model=WorkflowOut, status_code=201)
def retry(workflow_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Start the same workflow again, reusing the steps that already succeeded (iterate on a workflow)."""
    old = workflow_for(db, user, workflow_id)
    if old.status in (WorkflowStatus.running, WorkflowStatus.waiting):
        raise HTTPException(409, "the workflow is still going")
    done = [s for s in old.spec["steps"] if (old.state or {}).get(s["name"], {}).get("status") == "succeeded"]
    keep = []
    for s in old.spec["steps"]:  # only the unbroken run of finished steps from the start can be reused
        if s in done and s["type"] != "approval":
            keep.append(s["name"])
        else:
            break
    wf = Workflow(
        project_id=old.project_id,
        name=old.name,
        spec=old.spec,
        state={k: (old.state or {})[k] for k in keep},
        step_index=len(keep),
        tags=old.tags,
        user_id=user.id,
    )
    db.add(wf)
    db.commit()
    engine.advance(db)
    db.refresh(wf)
    return _wf_out(wf)


# --- deployment versions -----------------------------------------------------------------


class VersionIn(BaseModel):
    checkpoint_id: uuid.UUID | None = None
    rollback_to: int | None = None
    note: str = ""


@router.get("/deployments/{deployment_id}/versions")
def list_versions(deployment_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    d = deployment_for(db, user, deployment_id)
    ensure_first_version(db, d)
    db.commit()
    rows = db.scalars(
        select(DeploymentVersion).where(DeploymentVersion.deployment_id == d.id).order_by(DeploymentVersion.version)
    )
    return [
        {
            "version": v.version,
            "checkpoint_id": str(v.checkpoint_id),
            "note": v.note,
            "created_at": v.created_at,
            "live": v.version == (d.live_version or (d.version if d.status.value == "ready" else None)),
            "current": v.version == d.version,
        }
        for v in rows
    ]


@router.post("/deployments/{deployment_id}/versions")
def new_version(
    deployment_id: uuid.UUID, body: VersionIn, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    """Point a deployment at another checkpoint (or roll back). The old version serves until the new one loads."""
    d = deployment_for(db, user, deployment_id)
    try:
        if body.rollback_to is not None:
            rollback(db, d, body.rollback_to)
        elif body.checkpoint_id is not None:
            ck, _ = checkpoint_for(db, user, body.checkpoint_id)
            swap_checkpoint(db, d, ck, note=body.note)
        else:
            raise HTTPException(422, "give checkpoint_id or rollback_to")
    except ValueError as e:
        raise HTTPException(409, str(e)) from e
    return _out(db, d)


class DeploymentPatch(BaseModel):
    name: str | None = None
    tags: list[str] | None = None


@router.patch("/deployments/{deployment_id}/meta")
def rename_deployment(
    deployment_id: uuid.UUID, body: DeploymentPatch, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    d: Deployment = deployment_for(db, user, deployment_id)
    if body.name:
        clash = db.scalar(select(Deployment).where(Deployment.project_id == d.project_id, Deployment.name == body.name))
        if clash is not None and clash.id != d.id:
            raise HTTPException(409, f"deployment '{body.name}' already exists")
        d.name = body.name
    if body.tags is not None:
        d.tags = body.tags
    db.commit()
    return _out(db, d)
