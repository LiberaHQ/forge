"""Code bundles, eval scores, traces and training metrics."""

from __future__ import annotations

import json
import re
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import EvalScore, User
from ..security import current_user
from ..storage import LINK_TTL, get_storage
from .deps import project_for, run_for

router = APIRouter(prefix="/v1", tags=["evals"])


class BundleIn(BaseModel):
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class BundleOut(BaseModel):
    key: str
    exists: bool
    upload_url: str | None = None
    expires_in: int | None = None


def bundle_key(project_id: uuid.UUID, sha256: str) -> str:
    return f"bundles/{project_id}/{sha256}.tgz"


@router.post("/projects/{project_id}/bundles", response_model=BundleOut)
def bundle(project_id: uuid.UUID, body: BundleIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Your project code (agents, environments, graders) as a tarball named by its hash.
    Uploaded once; later runs with the same code reuse it."""
    project_for(db, user, project_id)
    key = bundle_key(project_id, body.sha256)
    st = get_storage()
    if st.exists(key):
        return BundleOut(key=key, exists=True)
    return BundleOut(key=key, exists=False, upload_url=st.upload_url(key), expires_in=LINK_TTL)


class ScoreOut(BaseModel):
    task_id: str
    score: float
    error: str | None
    explanation: str
    seconds: float
    annotations: dict | None = None
    human_score: float | None = None
    human_note: str | None = None
    rated_by: str | None = None


@router.get("/runs/{run_id}/scores", response_model=list[ScoreOut])
def scores(run_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    run_for(db, user, run_id)
    rows = db.scalars(select(EvalScore).where(EvalScore.run_id == run_id)).all()

    def natural(s: EvalScore):  # "2" before "10"
        return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", s.task_id)]

    return [
        ScoreOut(
            task_id=r.task_id,
            score=r.score,
            error=r.error,
            explanation=r.explanation,
            seconds=r.seconds,
            annotations=r.annotations,
            human_score=r.human_score,
            human_note=r.human_note,
            rated_by=r.rated_by,
        )
        for r in sorted(rows, key=natural)
    ]


class RatingIn(BaseModel):
    score: float | None = Field(default=None, ge=0, le=1)  # None clears your rating
    note: str = Field(default="", max_length=2000)


@router.put("/runs/{run_id}/scores/{task_id}/rating", response_model=ScoreOut)
def rate(
    run_id: uuid.UUID, task_id: str, body: RatingIn, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    """Your own score for one answer, kept next to the grader's."""
    from datetime import UTC, datetime

    run_for(db, user, run_id)
    row = db.scalar(select(EvalScore).where(EvalScore.run_id == run_id, EvalScore.task_id == task_id))
    if row is None:
        raise HTTPException(404, "no such task in this eval")
    row.human_score = body.score
    row.human_note = (body.note or None) if body.score is not None else None
    row.rated_by = user.email if body.score is not None else None
    row.rated_at = datetime.now(UTC) if body.score is not None else None
    db.commit()
    return ScoreOut(
        task_id=row.task_id,
        score=row.score,
        error=row.error,
        explanation=row.explanation,
        seconds=row.seconds,
        annotations=row.annotations,
        human_score=row.human_score,
        human_note=row.human_note,
        rated_by=row.rated_by,
    )


@router.get("/runs/{run_id}/agreement")
def agreement(run_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """How well the grader matches people on the answers someone rated: pass/fail agreement (both at or above 0.5,
    or both below) and the mean gap between the two scores."""
    run_for(db, user, run_id)
    rated = [r for r in db.scalars(select(EvalScore).where(EvalScore.run_id == run_id)) if r.human_score is not None]
    if not rated:
        return {"rated": 0, "agree": None, "mean_gap": None}
    agree = sum((r.score >= 0.5) == (r.human_score >= 0.5) for r in rated) / len(rated)
    gap = sum(abs(r.score - r.human_score) for r in rated) / len(rated)
    return {"rated": len(rated), "agree": round(agree, 3), "mean_gap": round(gap, 3)}


def _jsonl(key: str) -> list[dict]:
    st = get_storage()
    if not st.exists(key):
        return []
    return [json.loads(ln) for ln in st.iter_lines(key) if ln.strip()]


@router.get("/runs/{run_id}/traces")
def traces(
    run_id: uuid.UUID,
    failed_only: bool = False,
    task_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Full traces of an eval run: every message, model call, score and error."""
    run_for(db, user, run_id)
    rows = _jsonl(f"runs/{run_id}/traces.jsonl")
    if task_id is not None:
        rows = [t for t in rows if t.get("task_id") == task_id]
    if failed_only:
        rows = [t for t in rows if (t.get("score") or 0) < 1 or t.get("error")]
    return {"total": len(rows), "traces": rows[offset : offset + max(1, min(limit, 200))]}


@router.get("/runs/{run_id}/metrics")
def metrics(run_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    """Training metrics (loss, learning rate, ...) logged by the trainer, one row per logging step."""
    run_for(db, user, run_id)
    return _jsonl(f"runs/{run_id}/metrics.jsonl")


def _files(prefix: str) -> list[dict]:
    st = get_storage()
    return [
        {"path": k[len(prefix) :].lstrip("/"), "size": size, "url": st.download_url(k)}
        for k, size in st.list_keys(prefix)
    ]


@router.get("/runs/{run_id}/files")
def run_files(
    run_id: uuid.UUID, prefix: str = "", user: User = Depends(current_user), db: Session = Depends(get_db)
) -> list[dict]:
    """Files a run stored (adapter, metrics, traces, tensorboard/...), each with a short-lived download link."""
    run_for(db, user, run_id)
    if ".." in prefix:
        raise HTTPException(422, "bad prefix")
    return _files(f"runs/{run_id}/{prefix}".rstrip("/"))


# --- blobs: files that tasks refer to as "blob:<sha256>" --------------------------------


def blob_key(project_id: uuid.UUID, sha256: str) -> str:
    return f"blobs/{project_id}/{sha256}"


@router.post("/projects/{project_id}/blobs", response_model=BundleOut)
def blob(project_id: uuid.UUID, body: BundleIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """A file for tasks (a CSV, an image, a repo snapshot), named by its sha256. Tasks refer to it as
    "blob:<sha256>"; evals download it next to your code (ancore_sdk.blobs.blob_path)."""
    project_for(db, user, project_id)
    key = blob_key(project_id, body.sha256)
    st = get_storage()
    if st.exists(key):
        return BundleOut(key=key, exists=True)
    return BundleOut(key=key, exists=False, upload_url=st.upload_url(key), expires_in=LINK_TTL)


@router.get("/projects/{project_id}/blobs")
def list_blobs(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    project_for(db, user, project_id)
    return [
        {"ref": f"blob:{k.rsplit('/', 1)[-1]}", "size": n} for k, n in get_storage().list_keys(f"blobs/{project_id}/")
    ]


@router.get("/projects/{project_id}/blobs/{sha256}")
def get_blob(project_id: uuid.UUID, sha256: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    project_for(db, user, project_id)
    if not re.fullmatch(r"[0-9a-f]{64}", sha256):
        raise HTTPException(422, "bad blob id")
    key = blob_key(project_id, sha256)
    if not get_storage().exists(key):
        raise HTTPException(404, "blob not found")
    return {"ref": f"blob:{sha256}", "url": get_storage().download_url(key), "expires_in": LINK_TTL}
