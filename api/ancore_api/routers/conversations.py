"""Conversations (production traffic), deployment settings (zero retention, online eval), and
turning good conversations into a training dataset: the "Improve" loop."""

from __future__ import annotations

import json
import tempfile
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ancore_common.jsonl import BadLine, validate_lines

from ..db import get_db
from ..models import Conversation, Dataset, DatasetKind, DatasetStatus, Deployment, Router, Secret, User
from ..security import current_user
from ..storage import get_storage
from .deploy import deployment_for
from .deps import project_for

router = APIRouter(prefix="/v1", tags=["conversations"])


class ConversationOut(BaseModel):
    id: uuid.UUID
    deployment: str
    router: str | None
    trace_id: str
    messages: list | None
    response: str | None
    status_code: int
    stream: bool
    latency_ms: int
    first_token_ms: int | None
    prompt_tokens: int
    completion_tokens: int
    score: float | None
    score_explanation: str | None
    created_at: datetime


@router.get("/projects/{project_id}/conversations")
def list_conversations(
    project_id: uuid.UUID,
    deployment: str | None = None,
    router_name: str | None = None,
    min_score: float | None = None,
    max_score: float | None = None,
    scored: bool | None = None,
    limit: int = 50,
    offset: int = 0,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Requests that went through the gateway, newest first, with filters."""
    project_for(db, user, project_id)
    deps = {d.id: d.name for d in db.scalars(select(Deployment).where(Deployment.project_id == project_id))}
    routers = {r.id: r.name for r in db.scalars(select(Router).where(Router.project_id == project_id))}
    q = select(Conversation).where(Conversation.deployment_id.in_(list(deps) or [uuid.uuid4()]))
    if deployment:
        ids = [i for i, n in deps.items() if n == deployment]
        q = q.where(Conversation.deployment_id.in_(ids or [uuid.uuid4()]))
    if router_name:
        ids = [i for i, n in routers.items() if n == router_name]
        q = q.where(Conversation.router_id.in_(ids or [uuid.uuid4()]))
    if min_score is not None:
        q = q.where(Conversation.score >= min_score)
    if max_score is not None:
        q = q.where(Conversation.score <= max_score)
    if scored is not None:
        q = q.where(Conversation.score.is_not(None) if scored else Conversation.score.is_(None))
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.scalars(q.order_by(Conversation.created_at.desc()).offset(offset).limit(max(1, min(limit, 200))))
    items = [
        ConversationOut(
            id=c.id,
            deployment=deps.get(c.deployment_id, "?"),
            router=routers.get(c.router_id) if c.router_id else None,
            trace_id=c.trace_id,
            messages=c.messages,
            response=c.response,
            status_code=c.status_code,
            stream=c.stream,
            latency_ms=c.latency_ms,
            first_token_ms=c.first_token_ms,
            prompt_tokens=c.prompt_tokens,
            completion_tokens=c.completion_tokens,
            score=c.score,
            score_explanation=c.score_explanation,
            created_at=c.created_at,
        )
        for c in rows
    ]
    return {"total": total, "items": items}


class DeploymentSettings(BaseModel):
    zdr: bool | None = None
    online_eval: dict[str, Any] | None = None
    clear_online_eval: bool = False
    # Sampling defaults applied when a request leaves them out. {} clears them.
    defaults: dict[str, Any] | None = None


# key: (lowest, highest) allowed
SAMPLING_KEYS: dict[str, tuple[float, float]] = {
    "temperature": (0, 2),
    "top_p": (0, 1),
    "max_tokens": (1, 8192),
    "repetition_penalty": (1, 2),
    "frequency_penalty": (0, 2),
    "presence_penalty": (0, 2),
}


def check_defaults(raw: dict[str, Any]) -> dict[str, float | int]:
    out: dict[str, float | int] = {}
    for k, v in raw.items():
        if k not in SAMPLING_KEYS:
            raise HTTPException(422, f"unknown default '{k}'; allowed: {', '.join(SAMPLING_KEYS)}")
        if v is None:
            continue
        lo, hi = SAMPLING_KEYS[k]
        try:
            num = float(v)
        except (TypeError, ValueError):
            raise HTTPException(422, f"{k} must be a number") from None
        if not lo <= num <= hi:
            raise HTTPException(422, f"{k} must be between {lo:g} and {hi:g}")
        out[k] = int(num) if k == "max_tokens" else num
    return out


@router.patch("/deployments/{deployment_id}")
def update_deployment(
    deployment_id: uuid.UUID,
    body: DeploymentSettings,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict:
    """zdr: stop storing request/response text. online_eval: {bundle, grader, project_file?, sample_rate?, secrets?}."""
    d = deployment_for(db, user, deployment_id)
    if body.zdr is not None:
        d.zdr = body.zdr
    if body.defaults is not None:
        d.defaults = check_defaults(body.defaults) or None
    if body.clear_online_eval:
        d.online_eval = None
    elif body.online_eval is not None:
        oe = dict(body.online_eval)
        for k in ("bundle", "grader"):
            if not oe.get(k):
                raise HTTPException(422, f"online_eval needs {k}")
        if not get_storage().exists(oe["bundle"]):
            raise HTTPException(422, "code bundle not found; upload it first (ancore inference online-eval does this)")
        rate = float(oe.get("sample_rate", 1.0))
        if not 0 < rate <= 1:
            raise HTTPException(422, "sample_rate must be between 0 and 1")
        from ..models import OrgSecret, Project

        names = set(db.scalars(select(Secret.key).where(Secret.project_id == d.project_id)))
        names |= set(db.scalars(select(OrgSecret.key).where(OrgSecret.org_id == db.get(Project, d.project_id).org_id)))
        missing = [s for s in oe.get("secrets", []) if s not in names]
        if missing:
            raise HTTPException(422, f"secrets not found in this project: {', '.join(missing)}")
        d.online_eval = {
            "bundle": oe["bundle"],
            "grader": oe["grader"],
            "project_file": oe.get("project_file", "ancore.yaml"),
            "sample_rate": rate,
            "secrets": list(oe.get("secrets", [])),
            "since": datetime.now().astimezone().isoformat(),
        }
    db.commit()
    return {"id": str(d.id), "zdr": d.zdr, "online_eval": d.online_eval, "defaults": d.defaults}


class FromConversations(BaseModel):
    name: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,99}$")
    kind: DatasetKind = DatasetKind.train
    conversation_ids: list[uuid.UUID] | None = None
    deployment: str | None = None
    min_score: float | None = None
    limit: int = Field(default=1000, ge=1, le=100_000)
    # Training data for a classifier router: {"input": the user's last message, "label": the deployment that
    # answered it}. Use with min_score so each request is labeled with a deployment that handled it well.
    as_decision: bool = False
    deployments: list[str] | None = None


@router.post("/projects/{project_id}/datasets/from-conversations", status_code=201)
def dataset_from_conversations(
    project_id: uuid.UUID, body: FromConversations, user: User = Depends(current_user), db: Session = Depends(get_db)
) -> dict:
    """Turn chosen (or filtered) conversations into a chat dataset ready for training or evals."""
    project_for(db, user, project_id)
    deps = {d.id: d.name for d in db.scalars(select(Deployment).where(Deployment.project_id == project_id))}
    q = select(Conversation).where(
        Conversation.deployment_id.in_(list(deps) or [uuid.uuid4()]),
        Conversation.status_code == 200,
        Conversation.messages.is_not(None),
        Conversation.response.is_not(None),
    )
    if body.conversation_ids:
        q = q.where(Conversation.id.in_(body.conversation_ids))
    if body.deployment:
        q = q.where(
            Conversation.deployment_id.in_([i for i, n in deps.items() if n == body.deployment] or [uuid.uuid4()])
        )
    if body.deployments:
        q = q.where(
            Conversation.deployment_id.in_([i for i, n in deps.items() if n in body.deployments] or [uuid.uuid4()])
        )
    if body.min_score is not None:
        q = q.where(Conversation.score >= body.min_score)
    rows = db.scalars(q.order_by(Conversation.created_at).limit(body.limit)).all()
    rows = [c for c in rows if c.response and c.response.strip()]
    if not rows:
        raise HTTPException(422, "no conversations match (zero-retention or failed requests have no text to keep)")
    d = Dataset(project_id=project_id, name=body.name, kind=body.kind)
    db.add(d)
    try:
        db.flush()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(409, f"dataset '{body.name}' already exists") from e
    d.r2_key = f"datasets/{project_id}/{d.id}.jsonl"
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "data.jsonl"
        with f.open("w", encoding="utf-8") as out:
            for c in rows:
                msgs = [{"role": m.get("role", "user"), "content": _text(m.get("content"))} for m in c.messages]
                if body.as_decision:
                    last = next((m["content"] for m in reversed(msgs) if m["role"] == "user"), "")
                    out.write(json.dumps({"input": last, "label": deps[c.deployment_id]}, ensure_ascii=False) + "\n")
                    continue
                out.write(
                    json.dumps({"messages": [*msgs, {"role": "assistant", "content": c.response}]}, ensure_ascii=False)
                    + "\n"
                )
        try:
            d.row_count = validate_lines(f.open("rb"))
            d.status = DatasetStatus.ready
        except BadLine as e:
            d.status, d.error = DatasetStatus.failed, str(e)
        get_storage().put_file(d.r2_key, f)
    db.commit()
    return {"id": str(d.id), "name": d.name, "rows": d.row_count, "status": d.status.value}


def _text(content: Any) -> str:
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if isinstance(p, dict))
    return str(content or "")


@router.get("/deployments/{deployment_id}/metrics")
def deployment_metrics(
    deployment_id: uuid.UUID,
    minutes: int = 60,
    bucket_seconds: int = 60,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Requests, errors, latency (p50/p95), time to first token and output speed, per time bucket."""
    from datetime import UTC, timedelta

    deployment_for(db, user, deployment_id)
    minutes = max(1, min(minutes, 7 * 24 * 60))
    bucket_seconds = max(10, min(bucket_seconds, 86400))
    since = datetime.now(UTC) - timedelta(minutes=minutes)
    rows = db.execute(
        select(
            Conversation.created_at,
            Conversation.status_code,
            Conversation.latency_ms,
            Conversation.first_token_ms,
            Conversation.completion_tokens,
        )
        .where(Conversation.deployment_id == deployment_id, Conversation.created_at >= since)
        .order_by(Conversation.created_at)
    ).all()

    def pct(xs: list[int], p: float) -> int | None:
        if not xs:
            return None
        xs = sorted(xs)
        return xs[min(len(xs) - 1, int(round(p * (len(xs) - 1))))]

    buckets: dict[int, list] = {}
    for r in rows:
        b = int(r.created_at.timestamp()) // bucket_seconds * bucket_seconds
        buckets.setdefault(b, []).append(r)
    out = []
    for b in sorted(buckets):
        rs = buckets[b]
        ok = [r for r in rs if r.status_code == 200]
        lat = [r.latency_ms for r in ok]
        ttft = [r.first_token_ms for r in ok if r.first_token_ms is not None]
        secs = sum(r.latency_ms for r in ok) / 1000
        toks = sum(r.completion_tokens for r in ok)
        out.append(
            {
                "t": datetime.fromtimestamp(b, UTC).isoformat(),
                "requests": len(rs),
                "errors": len(rs) - len(ok),
                "p50_ms": pct(lat, 0.5),
                "p95_ms": pct(lat, 0.95),
                "ttft_p50_ms": pct(ttft, 0.5),
                "tokens_out": toks,
                "tokens_per_s": round(toks / secs, 1) if secs else None,
            }
        )
    all_ok = [r for r in rows if r.status_code == 200]
    total = {
        "requests": len(rows),
        "errors": len(rows) - len(all_ok),
        "p50_ms": pct([r.latency_ms for r in all_ok], 0.5),
        "p95_ms": pct([r.latency_ms for r in all_ok], 0.95),
        "ttft_p50_ms": pct([r.first_token_ms for r in all_ok if r.first_token_ms is not None], 0.5),
    }
    return {"minutes": minutes, "bucket_seconds": bucket_seconds, "total": total, "buckets": out}
