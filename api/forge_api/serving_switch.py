"""Serving is switched on and off per workspace (org). The GPU pool runs one model server ("default"), kept up while
any workspace has serving on; only the deployments of workspaces that switched it on are loaded and answered, and each
of those workspaces pays for its own serving time.

A workspace can rent GPUs of its own (GpuRental, status ready), each with its own model server (node id = the
rental's compute target name) that serves only that workspace's deployments, with no serving charge (the rental is
billed). Each deployment is served on the GPU it names (Deployment.gpu), else on the workspace's default GPU, else on
the shared one."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Deployment, GpuRental, Project, ServingNode, ServingSwitch

NODE = "default"


def node(db: Session, node_id: str = NODE) -> ServingNode:
    n = db.get(ServingNode, node_id)
    if n is None:
        n = ServingNode(id=node_id, base_model="Qwen/Qwen3-0.6B", healthy=False, desired=False)
        if node_id != NODE:
            n.machine = node_id  # a rented GPU serves on itself
        db.add(n)
        db.flush()
    return n


SHARED = "shared"  # Deployment.gpu / run spec value: the shared GPU even when the workspace has a default GPU


def own_gpu(db: Session, org_id: uuid.UUID) -> GpuRental | None:
    """The workspace's default rented GPU, once it's connected."""
    return db.scalar(
        select(GpuRental)
        .where(GpuRental.org_id == org_id, GpuRental.status == "ready", GpuRental.is_default.is_(True))
        .limit(1)
    )


def ready_gpus(db: Session, org_id: uuid.UUID) -> dict[str, GpuRental]:
    """The workspace's connected rented GPUs, by compute target name."""
    return {
        r.target_name: r
        for r in db.scalars(select(GpuRental).where(GpuRental.org_id == org_id, GpuRental.status == "ready"))
    }


def node_id_for(db: Session, org_id: uuid.UUID) -> str:
    """Where the workspace's work goes when it doesn't name a GPU: its default GPU, else the shared one."""
    r = own_gpu(db, org_id)
    return r.target_name if r is not None else NODE


def node_id_for_deployment(db: Session, d: Deployment, org_id: uuid.UUID | None = None) -> str:
    """The model server that serves this deployment: the GPU it names if that's connected, else the default."""
    if org_id is None:
        p = db.get(Project, d.project_id)
        org_id = p.org_id if p is not None else None
    if org_id is None:
        return NODE
    if d.gpu == SHARED:
        return NODE
    if d.gpu and d.gpu in ready_gpus(db, org_id):
        return d.gpu
    return node_id_for(db, org_id)


def nodes_for_org(db: Session, org_id: uuid.UUID) -> set[str]:
    """Every model server this workspace needs while its serving is on: its default, and each GPU its deployments
    name."""
    ids = {node_id_for(db, org_id)}
    for d in db.scalars(
        select(Deployment).join(Project, Project.id == Deployment.project_id).where(Project.org_id == org_id)
    ):
        ids.add(node_id_for_deployment(db, d, org_id))
    return ids


def node_for_org(db: Session, org_id: uuid.UUID) -> ServingNode:
    return node(db, node_id_for(db, org_id))


def switch(db: Session, org_id: uuid.UUID) -> ServingSwitch | None:
    return db.get(ServingSwitch, org_id)


def orgs_on(db: Session, node_id: str | None = None) -> set[uuid.UUID]:
    """Workspaces with serving on; with node_id, only those that node serves (some of their deployments)."""
    on = set(db.scalars(select(ServingSwitch.org_id).where(ServingSwitch.desired.is_(True))))
    if node_id is None:
        return on
    return {o for o in on if node_id in nodes_for_org(db, o)}


def is_on(db: Session, org_id: uuid.UUID) -> bool:
    s = db.get(ServingSwitch, org_id)
    return bool(s and s.desired)


def deployment_on(db: Session, d: Deployment) -> bool:
    """Is this deployment's workspace serving?"""
    p = db.get(Project, d.project_id)
    return p is not None and is_on(db, p.org_id)


def sync(db: Session) -> ServingNode:
    """Each model server is wanted while a workspace it serves has serving on: the shared one for workspaces
    without their own GPU, a rented GPU's for its workspace. Remembers when that last changed (no commit; the
    caller commits). Returns the shared node."""
    ids = {NODE} | set(db.scalars(select(GpuRental.target_name).where(GpuRental.status == "ready")))
    for nid in ids:
        n = node(db, nid)
        want = bool(orgs_on(db, nid))
        if want != n.desired:
            n.changed_at = datetime.now(UTC)
            n.desired = want
            n.message = "start requested" if want else "stop requested"
    return node(db)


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
