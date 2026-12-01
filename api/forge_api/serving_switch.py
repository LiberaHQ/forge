"""Serving is switched on and off per workspace (org). The GPU pool runs one model server, kept up while any
workspace has serving on; only the deployments of workspaces that switched it on are loaded and answered, and each
of those workspaces pays for its own serving time."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Deployment, Project, ServingNode, ServingSwitch

NODE = "default"


def node(db: Session) -> ServingNode:
    n = db.get(ServingNode, NODE)
    if n is None:
        n = ServingNode(id=NODE, base_model="Qwen/Qwen3-0.6B", healthy=False, desired=False)
        db.add(n)
        db.flush()
    return n


def switch(db: Session, org_id: uuid.UUID) -> ServingSwitch | None:
    return db.get(ServingSwitch, org_id)


def orgs_on(db: Session) -> set[uuid.UUID]:
    return set(db.scalars(select(ServingSwitch.org_id).where(ServingSwitch.desired.is_(True))))


def is_on(db: Session, org_id: uuid.UUID) -> bool:
    s = db.get(ServingSwitch, org_id)
    return bool(s and s.desired)


def deployment_on(db: Session, d: Deployment) -> bool:
    """Is this deployment's workspace serving?"""
    p = db.get(Project, d.project_id)
    return p is not None and is_on(db, p.org_id)


def sync(db: Session) -> ServingNode:
    """The model server is wanted while any workspace has serving on. Remembers when that last changed (no
    commit; the caller commits)."""
    n = node(db)
    want = bool(orgs_on(db))
    if want != n.desired:
        n.changed_at = datetime.now(UTC)
        n.desired = want
        n.message = "start requested" if want else "stop requested"
    return n


def set_on(db: Session, org_id: uuid.UUID, user_id: uuid.UUID | None, on: bool) -> ServingSwitch:
    s = db.get(ServingSwitch, org_id)
    if s is None:
        s = ServingSwitch(org_id=org_id, desired=False)
        db.add(s)
    if on != s.desired:
        s.changed_at = datetime.now(UTC)
        s.billed_at = None
    s.desired = on
    s.started_by = user_id if on else None
    db.flush()
    sync(db)
    return s
