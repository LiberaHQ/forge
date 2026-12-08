"""Ancore API.  uv run uvicorn ancore_api.main:app --port 8800 --reload"""

from __future__ import annotations

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.orm import Session

from .db import get_db
from .models import User
from .routers import (
    access,
    activity,
    auth,
    conversations,
    credits,
    deploy,
    evals,
    gpus,
    harnesses,
    org,
    pqc,
    projects,
    routing,
    runs,
    scim,
    serving,
    storage,
    workflows,
)
from .schemas import MeOut
from .security import current_user
from .settings import get_settings

app = FastAPI(title="Ancore", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in get_settings().cors_origins.split(",") if o.strip()],
    allow_methods=["*"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "X-Ancore-Trace-Id",
        "X-Trace-Id",
        "traceparent",
        "x-api-key",
        "anthropic-version",
    ],
    expose_headers=["X-Ancore-Trace-Id", "X-Ancore-Routed-To", "Retry-After"],  # the playground shows these
)
app.include_router(projects.router)
app.include_router(runs.router)
app.include_router(storage.router)
app.include_router(evals.router)
app.include_router(deploy.router)
app.include_router(routing.router)
app.include_router(serving.router)
app.include_router(auth.router)
app.include_router(conversations.router)
app.include_router(workflows.router)
app.include_router(org.router)
app.include_router(harnesses.router)
app.include_router(scim.router)
app.include_router(access.router)
app.include_router(credits.router)
app.include_router(activity.router)
app.include_router(gpus.router)
app.include_router(pqc.router)


@app.get("/health")
def health(db: Session = Depends(get_db)):
    db.execute(text("select 1"))
    return {"status": "ok"}


@app.get("/v1/me", response_model=MeOut)
def me(user: User = Depends(current_user)):
    from .security import is_limited

    org = f"{user.org.name} · this key's projects" if is_limited(user) else user.org.name
    return MeOut(user_id=user.id, email=user.email, org_id=user.org_id, org_name=org)
