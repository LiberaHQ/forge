"""Deployment versions: point a deployment at a new checkpoint without taking it down."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Checkpoint, Deployment, DeploymentStatus, DeploymentVersion, PromotionStatus, Run


def ensure_first_version(db: Session, d: Deployment) -> None:
    if d.checkpoint_id is None:
        return  # a base-model deployment has no checkpoint versions yet
    if db.scalar(select(DeploymentVersion).where(DeploymentVersion.deployment_id == d.id)) is None:
        db.add(DeploymentVersion(deployment_id=d.id, version=d.version or 1, checkpoint_id=d.checkpoint_id))


def swap_checkpoint(db: Session, d: Deployment, ck: Checkpoint, note: str = "") -> Deployment:
    """New version on ck. If the old version is live it keeps serving until the new one is loaded."""
    if ck.promotion_status != PromotionStatus.available:
        raise ValueError("checkpoint is not promoted")
    base = db.get(Run, ck.run_id).spec.get("model", "")
    if base != d.base_model:
        raise ValueError(f"checkpoint is on {base}, this deployment serves {d.base_model}")
    ensure_first_version(db, d)
    if d.serving_enabled and d.status == DeploymentStatus.ready:
        d.live_version = d.live_version or d.version
    else:
        d.status = DeploymentStatus.provisioning
    d.version = (d.version or 1) + 1
    d.checkpoint_id, d.error = ck.id, None
    db.add(DeploymentVersion(deployment_id=d.id, version=d.version, checkpoint_id=ck.id, note=note))
    db.commit()
    return d


def rollback(db: Session, d: Deployment, version: int) -> Deployment:
    """Serve an earlier version's checkpoint again (as a new version)."""
    v = db.scalar(
        select(DeploymentVersion).where(DeploymentVersion.deployment_id == d.id, DeploymentVersion.version == version)
    )
    if v is None:
        raise ValueError(f"version {version} not found")
    return swap_checkpoint(db, d, db.get(Checkpoint, v.checkpoint_id), note=f"rollback to v{version}")
