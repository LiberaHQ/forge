"""Serving is switched on and off per workspace and GPU node. A node stays up while a workspace assigned to it has
serving on; only that workspace's deployments for that GPU are loaded and answered.

A workspace can rent GPUs of its own (GpuRental, status ready), each with its own model server (node id = the
rental's compute target name). Serving on rented GPUs is included in the rental price. A deployment is served on the
GPU it names (Deployment.gpu), else on the workspace's default GPU, else on the shared one."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Checkpoint, Deployment, DeploymentStatus, GpuRental, Project, Run, ServingNode, ServingSwitch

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


def training_node_id_for_deployment(db: Session, d: Deployment, org_id: uuid.UUID) -> str | None:
    """Return the known GPU node used by the run that produced this deployment's checkpoint."""
    if d.checkpoint_id is None:
        return None
    checkpoint = db.get(Checkpoint, d.checkpoint_id)
    run = db.get(Run, checkpoint.run_id) if checkpoint is not None else None
    if run is None:
        return None
    spec = run.spec or {}
    if spec.get("shared_gpu") or spec.get("compute") in (NODE, SHARED):
        return NODE
    compute = spec.get("compute")
    return compute if compute in ready_gpus(db, org_id) else None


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


def switch(db: Session, org_id: uuid.UUID, node_id: str = NODE) -> ServingSwitch | None:
    return db.get(ServingSwitch, (org_id, node_id))


def orgs_on(db: Session, node_id: str | None = None) -> set[uuid.UUID]:
    """Workspaces with serving on; with node_id, only those serving on that GPU."""
    query = select(ServingSwitch.org_id).where(ServingSwitch.desired.is_(True))
    if node_id is not None:
        query = query.where(ServingSwitch.node_id == node_id)
    return set(db.scalars(query))


def is_on(db: Session, org_id: uuid.UUID, node_id: str | None = None) -> bool:
    if node_id is not None:
        s = switch(db, org_id, node_id)
        return bool(s and s.desired)
    return bool(
        db.scalar(
            select(ServingSwitch.org_id)
            .where(ServingSwitch.org_id == org_id, ServingSwitch.desired.is_(True))
            .limit(1)
        )
    )


def deployment_on(db: Session, d: Deployment) -> bool:
    """Is this deployment's workspace serving on its assigned GPU?"""
    p = db.get(Project, d.project_id)
    return (
        d.serving_enabled
        and p is not None
        and is_on(db, p.org_id, node_id_for_deployment(db, d, p.org_id))
    )


def sync(db: Session) -> ServingNode:
    """Set each model server's desired state from workspaces serving on that GPU."""
    ids = {NODE} | set(db.scalars(select(GpuRental.target_name).where(GpuRental.status == "ready")))
    for nid in ids:
        n = node(db, nid)
        want = bool(orgs_on(db, nid))
        if want != n.desired:
            n.changed_at = datetime.now(UTC)
            n.desired = want
            n.message = "start requested" if want else "stop requested"
    return node(db)


def set_on(
    db: Session, org_id: uuid.UUID, node_id: str, user_id: uuid.UUID | None, on: bool
) -> ServingSwitch:
    s = switch(db, org_id, node_id)
    if s is None:
        s = ServingSwitch(org_id=org_id, node_id=node_id, desired=False)
        db.add(s)
    if on != s.desired:
        s.changed_at = datetime.now(UTC)
        s.billed_at = None
    s.desired = on
    s.started_by = user_id if on else None
    db.flush()
    sync(db)
    return s


def has_enabled_deployments_on(db: Session, org_id: uuid.UUID, node_id: str) -> bool:
    deployments = db.scalars(
        select(Deployment)
        .join(Project, Project.id == Deployment.project_id)
        .where(
            Project.org_id == org_id,
            Deployment.serving_enabled.is_(True),
            Deployment.status != DeploymentStatus.failed,
        )
    )
    return any(node_id_for_deployment(db, d, org_id) == node_id for d in deployments)


def stop_if_idle(db: Session, org_id: uuid.UUID, node_id: str, user_id: uuid.UUID | None) -> None:
    if not has_enabled_deployments_on(db, org_id, node_id) and is_on(db, org_id, node_id):
        set_on(db, org_id, node_id, user_id, False)


def placements(db: Session, org_id: uuid.UUID) -> dict[uuid.UUID, str]:
    """Where each of the workspace's enabled deployments is served right now: deployment id -> node id."""
    deployments = db.scalars(
        select(Deployment)
        .join(Project, Project.id == Deployment.project_id)
        .where(
            Project.org_id == org_id,
            Deployment.serving_enabled.is_(True),
            Deployment.status != DeploymentStatus.failed,
        )
    )
    return {d.id: node_id_for_deployment(db, d, org_id) for d in deployments}


def carry(db: Session, org_id: uuid.UUID, before: dict[uuid.UUID, str]) -> None:
    """After deployments changed GPUs (one was moved, a GPU became ready or was given back, the default changed):
    a deployment that was being served keeps being served on its new GPU, and a GPU left with nothing to serve is
    switched off. No commit."""
    db.flush()
    after = placements(db, org_id)
    was_on = {n for n in set(before.values()) if is_on(db, org_id, n)}
    for dep_id, old in before.items():
        new = after.get(dep_id)
        if new is not None and new != old and old in was_on and not is_on(db, org_id, new):
            sw = switch(db, org_id, old)
            set_on(db, org_id, new, sw.started_by if sw else None, True)
    for n in was_on:
        stop_if_idle(db, org_id, n, None)
    sync(db)
