"""Dataset upload/finalize, plus the signed links that stand in for presigned
URLs when storage is the local disk."""

from __future__ import annotations

import itertools
import json
import os
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from ancore_common.jsonl import BadLine, validate_lines

from ..db import get_db
from ..models import Dataset, DatasetStatus, User
from ..schemas import DatasetOut, LinkOut
from ..security import current_user
from ..settings import get_settings
from ..storage import LINK_TTL, LocalStorage, get_storage
from .deps import dataset_for

router = APIRouter(prefix="/v1", tags=["datasets"])


def dataset_key(d: Dataset) -> str:
    return f"datasets/{d.project_id}/{d.id}.jsonl"


@router.post("/datasets/{dataset_id}/upload", response_model=LinkOut)
def upload_link(dataset_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """A short-lived link to PUT the JSONL file to. Then call finalize."""
    d = dataset_for(db, user, dataset_id)
    d.r2_key, d.status, d.error, d.row_count = dataset_key(d), DatasetStatus.pending, None, None
    db.commit()
    return LinkOut(url=get_storage().upload_url(d.r2_key), method="PUT", expires_in=LINK_TTL)


@router.post("/datasets/{dataset_id}/finalize", response_model=DatasetOut)
def finalize(dataset_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Check every line of the uploaded file, count rows, and mark the dataset ready or failed."""
    d = dataset_for(db, user, dataset_id)
    storage = get_storage()
    if not d.r2_key or not storage.exists(d.r2_key):
        raise HTTPException(409, "nothing uploaded yet: request an upload link and PUT the file first")
    try:
        d.row_count = validate_lines(storage.iter_lines(d.r2_key), d.kind.value)
        d.status, d.error = DatasetStatus.ready, None
    except BadLine as e:
        d.row_count, d.status, d.error = None, DatasetStatus.failed, str(e)
    db.commit()
    db.refresh(d)
    return d


@router.get("/datasets/{dataset_id}/preview")
def preview(
    dataset_id: uuid.UUID, limit: int = 20, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> list[dict]:
    """The first rows of a ready dataset."""
    d = dataset_for(db, user, dataset_id)
    if d.status != DatasetStatus.ready:
        raise HTTPException(409, f"dataset is {d.status.value}, not ready")
    lines = (ln for ln in get_storage().iter_lines(d.r2_key) if ln.strip())
    return [json.loads(ln) for ln in itertools.islice(lines, max(1, min(limit, 100)))]


@router.get("/datasets/{dataset_id}/download", response_model=LinkOut)
def download_link(dataset_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """A short-lived link to GET the file (the trainer uses this)."""
    d = dataset_for(db, user, dataset_id)
    if d.status != DatasetStatus.ready:
        raise HTTPException(409, f"dataset is {d.status.value}, not ready")
    return LinkOut(url=get_storage().download_url(d.r2_key), method="GET", expires_in=LINK_TTL)


# --- signed links for the local-disk backend --------------------------------------


def _local() -> LocalStorage:
    s = get_storage()
    if not isinstance(s, LocalStorage):
        raise HTTPException(404, "not found")
    return s


@router.put("/storage/{token}", status_code=204)
async def local_put(token: str, request: Request):
    storage = _local()
    try:
        key = storage.verify(token, "PUT")
    except ValueError as e:
        raise HTTPException(403, "invalid or expired upload link") from e
    path = storage.path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    limit, size = get_settings().max_upload_bytes, 0
    try:
        with tmp.open("wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"file is larger than {limit:,} bytes")
                f.write(chunk)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@router.get("/storage/{token}")
def local_get(token: str):
    storage = _local()
    try:
        key = storage.verify(token, "GET")
    except ValueError as e:
        raise HTTPException(403, "invalid or expired download link") from e
    path = storage.path(key)
    if not path.is_file():
        raise HTTPException(404, "not found")
    return FileResponse(path, media_type="application/x-ndjson")
