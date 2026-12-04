"""Everything that's in progress or just finished, for the console's activity tray: runs, workflows, deployments
loading, serving starting or stopping, deposits being confirmed. Only what this key may see."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Deployment, DeploymentStatus, Deposit, Project, Run, RunStatus, User, Workflow, WorkflowStatus
from ..security import current_user
from .deps import visible_projects

router = APIRouter(prefix="/v1", tags=["activity"])

RECENT = timedelta(hours=2)
KIND = {
    "sft": "Training (SFT)",
    "grpo": "Training (GRPO)",
    "distill": "Distillation",
    "opsd": "Training (OPSD)",
    "decision": "Decision model",
    "eval": "Eval",
    "grade": "Regrade",
    "judge": "Judge",
    "promote": "Promotion",
    "pipeline": "Pipeline",
}
ACTIVE_RUN = (RunStatus.queued, RunStatus.provisioning, RunStatus.running)


def _iso(t: datetime | None) -> str | None:
    return t.isoformat() if t else None


@router.get("/activity")
def activity(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    now = datetime.now(UTC)
    since = now - RECENT
    projects = {p.id: p for p in db.scalars(select(Project).where(visible_projects(user)))}
    ids = list(projects)
    items: list[dict] = []

    if ids:
        runs = db.scalars(
            select(Run)
            .where(
                Run.project_id.in_(ids),
                or_(Run.status.in_(ACTIVE_RUN), Run.finished_at >= since),
            )
            .order_by(Run.created_at.desc())
            .limit(30)
        )
        for r in runs:
            p = projects[r.project_id]
            ck = r.spec.get("checkpoint_id")
            model = r.spec.get("model") or (f"checkpoint {str(ck)[:8]}" if ck else "")
            items.append(
                {
                    "id": f"run:{r.id}",
                    "type": "run",
                    "title": f"{KIND.get(r.kind.value, r.kind.value)} {str(r.id)[:8]}",
                    "detail": model,
                    "status": r.status.value,
                    "active": r.status in ACTIVE_RUN,
                    "project_id": str(p.id),
                    "project": p.name,
                    "href": f"/runs/{r.id}",
                    "started_at": _iso(r.started_at or r.created_at),
                    "finished_at": _iso(r.finished_at),
                    "error": r.error,
                }
            )
        wfs = db.scalars(
            select(Workflow)
            .where(
                Workflow.project_id.in_(ids),
                or_(
                    Workflow.status.in_([WorkflowStatus.running, WorkflowStatus.waiting]),
                    Workflow.finished_at >= since,
                ),
            )
            .order_by(Workflow.created_at.desc())
            .limit(10)
        )
        for w in wfs:
            p = projects[w.project_id]
            steps = w.spec.get("steps") or []
            step = steps[w.step_index]["name"] if w.step_index < len(steps) else None
            items.append(
                {
                    "id": f"workflow:{w.id}",
                    "type": "workflow",
                    "title": f"Workflow {w.name}",
                    "detail": (
                        "waiting for your approval"
                        if w.status == WorkflowStatus.waiting
                        else f"step {w.step_index + 1} of {len(steps)}: {step}"
                        if step and w.status == WorkflowStatus.running
                        else ""
                    ),
                    "status": w.status.value,
                    "active": w.status in (WorkflowStatus.running, WorkflowStatus.waiting),
                    "project_id": str(p.id),
                    "project": p.name,
                    "href": f"/projects/{p.id}/workflows",
                    "started_at": _iso(w.created_at),
                    "finished_at": _iso(w.finished_at),
                    "error": w.error,
                }
            )
        deps = db.scalars(
            select(Deployment).where(
                Deployment.project_id.in_(ids),
                or_(
                    Deployment.status == DeploymentStatus.provisioning,
                    (Deployment.status == DeploymentStatus.failed) & (Deployment.updated_at >= since),
                ),
            )
        )
        from ..serving_switch import deployment_on

        for d in deps:
            p = projects[d.project_id]
            if d.status == DeploymentStatus.provisioning and not deployment_on(db, d):
                continue  # waits for serving to start; the serving item says so
            items.append(
                {
                    "id": f"deployment:{d.id}",
                    "type": "deployment",
                    "title": f"Deployment {p.name}/{d.name}",
                    "detail": "loading onto the GPU" if d.status == DeploymentStatus.provisioning else "",
                    "status": d.status.value,
                    "active": d.status == DeploymentStatus.provisioning,
                    "project_id": str(p.id),
                    "project": p.name,
                    "href": f"/projects/{p.id}/inference",
                    "started_at": _iso(d.updated_at or d.created_at),
                    "finished_at": None if d.status == DeploymentStatus.provisioning else _iso(d.updated_at),
                    "error": d.error,
                }
            )

    from .serving import _node, _status

    st = _status(db, _node(db, user), user)
    if st["state"] in ("starting", "stopping"):
        items.append(
            {
                "id": "serving",
                "type": "serving",
                "title": "Serving is starting" if st["state"] == "starting" else "Serving is stopping",
                "detail": f"about {max(1, round((st.get('eta_seconds') or st['stop_seconds'] or 60) / 60))} min left",
                "status": st["state"],
                "active": True,
                "project_id": None,
                "project": None,
                "href": "inference",  # the console opens it in the current project
                "started_at": _iso(st.get("changed_at")) if isinstance(st.get("changed_at"), datetime) else None,
                "finished_at": None,
                "error": None,
            }
        )

    for dp in db.scalars(
        select(Deposit)
        .where(Deposit.user_id == user.id, Deposit.status == "pending")
        .order_by(Deposit.created_at.desc())
    ):
        items.append(
            {
                "id": f"deposit:{dp.id}",
                "type": "deposit",
                "title": f"Deposit of {dp.amount_units / 1e6:g} on {dp.chain}",
                "detail": "waiting for the network to confirm it",
                "status": "pending",
                "active": True,
                "project_id": None,
                "project": None,
                "href": "/credits",
                "started_at": _iso(dp.created_at),
                "finished_at": None,
                "error": None,
            }
        )

    def when(i: dict) -> float:
        return datetime.fromisoformat(i["finished_at"] or i["started_at"] or now.isoformat()).timestamp()

    items.sort(key=lambda i: (not i["active"], -when(i)))
    return {"serving": st["state"], "items": items, "active": sum(1 for i in items if i["active"])}
