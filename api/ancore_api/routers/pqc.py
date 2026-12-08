"""Post-quantum cryptographic attestation endpoints (ML-DSA-65 / NIST FIPS 204)."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Checkpoint, ProjectVersion, Run, User
from ..pqc import public_key_info, sign_manifest, verify_manifest
from ..security import current_user
from .deps import project_for

router = APIRouter(prefix="/v1", tags=["pqc"])


@router.get("/pqc/public-key")
def get_pqc_public_key() -> dict[str, str]:
    """Return Ancore's active ML-DSA-65 (NIST FIPS 204) public key."""
    return public_key_info()


@router.get("/pqc/sample")
def get_pqc_sample() -> dict[str, Any]:
    """Return a live ML-DSA-65 signed demo manifest for homepage verification."""
    return sign_manifest(
        {
            "kind": "demo",
            "service": "ancore.si",
            "base_model": "Qwen/Qwen3-0.6B",
            "step": 125,
            "artifact_prefix": "promoted/qwen3-0.6b/step-125",
        }
    )


@router.post("/pqc/verify")
def verify_pqc_attestation(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Verify an ML-DSA-65 signed attestation manifest."""
    return verify_manifest(body)


@router.get("/checkpoints/{checkpoint_id}/attestation")
def attest_checkpoint(
    checkpoint_id: uuid.UUID,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return a post-quantum ML-DSA-65 signed provenance attestation for a checkpoint."""
    cp = db.get(Checkpoint, checkpoint_id)
    if cp is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "checkpoint not found")
    run = db.get(Run, cp.run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "run not found")
    project_for(db, user, run.project_id)
    payload = {
        "kind": "checkpoint",
        "checkpoint_id": str(cp.id),
        "run_id": str(cp.run_id),
        "project_id": str(run.project_id),
        "base_model": run.spec.get("model"),
        "step": cp.step,
        "artifact_prefix": cp.promoted_prefix or cp.r2_prefix,
        "metrics": cp.metrics or {},
        "created_at": cp.created_at.isoformat() if cp.created_at else None,
    }
    return sign_manifest(payload)


@router.get("/projects/{project_id}/versions/{version}/attestation")
def attest_version(
    project_id: uuid.UUID,
    version: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Return a post-quantum ML-DSA-65 signed provenance attestation for a project bundle version."""
    project_for(db, user, project_id)
    row = db.scalar(
        select(ProjectVersion).where(ProjectVersion.project_id == project_id, ProjectVersion.version == version)
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "version not found")
    payload = {
        "kind": "project_version",
        "project_id": str(project_id),
        "version": row.version,
        "sha256": row.sha256,
        "bundle_key": row.bundle_key,
        "message": row.message,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }
    return sign_manifest(payload)
