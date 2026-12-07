"""Workflows: steps that run in order, each waiting for the last.

A workflow spec looks like this (YAML or JSON):

    name: story-v3
    steps:
      - {name: data, type: pipeline, pipeline: make-stories, params: {count: 500}}     # a data pipeline run
      - {name: train, type: sft, spec: {model: Qwen/Qwen3-0.6B, dataset: "{{steps.data.dataset}}"}}
      - {name: baseline, type: eval, spec: {agent: story, env: story, grader: judge, dataset: story-prompts,
                                            model: Qwen/Qwen3-0.6B}}
      - {name: eval, type: eval, spec: {agent: story, env: story, grader: judge, dataset: story-prompts,
                                        checkpoint_id: "{{steps.train.checkpoint_id}}"},
         gate: {metric: mean_score, min: 0.2, beat: baseline}}
      - {name: ok, type: approval, message: "Ship v3?"}
      - {name: promote, type: promote, checkpoint_id: "{{steps.train.checkpoint_id}}"}
      - {name: deploy, type: deploy, deployment: story-model-v3, checkpoint_id: "{{steps.train.checkpoint_id}}"}
    hooks:
      on_success: [{webhook: https://example.com/hook}]
      on_failure: [{webhook: https://example.com/hook}]

Step types: sft, grpo, distill, opsd, decision, eval, grade, pipeline (runs), promote, deploy, approval,
gate, wait_for (another workflow). A step's outputs ({{steps.NAME.run_id}}, .checkpoint_id, .dataset,
.result.mean_score, .deployment) can be used by later steps. The worker calls advance() every few seconds.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import (
    TERMINAL,
    Checkpoint,
    Dataset,
    Deployment,
    PromotionStatus,
    Run,
    RunEvent,
    RunKind,
    RunStatus,
    Workflow,
    WorkflowStatus,
)

RUN_STEPS = {"sft", "grpo", "distill", "eval", "grade", "pipeline", "opsd", "decision"}
OTHER_STEPS = {"promote", "deploy", "hf_deploy", "approval", "gate", "check"}
STEP_TYPES = RUN_STEPS | OTHER_STEPS
CODE_STEPS = {"eval", "grpo", "pipeline"}  # without spec.bundle they use the project's latest pushed code
REF = re.compile(r"\{\{\s*steps\.([A-Za-z0-9_-]+)\.([A-Za-z0-9_.]+)\s*\}\}")


class WorkflowError(ValueError):
    pass


def validate(spec: dict) -> dict:
    steps = spec.get("steps")
    if not isinstance(steps, list) or not steps:
        raise WorkflowError("a workflow needs a non-empty 'steps' list")
    seen: set[str] = set()
    for i, st in enumerate(steps):
        if not isinstance(st, dict):
            raise WorkflowError(f"step {i + 1} must be a mapping")
        name, typ = st.get("name"), st.get("type")
        if not name or not re.fullmatch(r"[A-Za-z0-9_-]{1,60}", str(name)):
            raise WorkflowError(f"step {i + 1} needs a name (letters, digits, _ or -)")
        if name in seen:
            raise WorkflowError(f"two steps are called '{name}'")
        if typ not in STEP_TYPES:
            raise WorkflowError(f"step '{name}': type must be one of {', '.join(sorted(STEP_TYPES))}")
        for ref, _ in REF.findall(json.dumps(st)):
            if ref not in seen:
                raise WorkflowError(f"step '{name}' uses steps.{ref} before that step has run")
        if typ in RUN_STEPS and not isinstance(st.get("spec"), dict):
            raise WorkflowError(f"step '{name}' ({typ}) needs a 'spec' mapping (the run spec)")
        if typ == "deploy" and not st.get("deployment"):
            raise WorkflowError(f"step '{name}': deploy needs 'deployment' (a name)")
        if typ in ("promote", "deploy", "hf_deploy") and not st.get("checkpoint_id"):
            raise WorkflowError(f"step '{name}': {typ} needs checkpoint_id")
        if typ == "hf_deploy" and not st.get("repo_id") and not st.get("name"):
            raise WorkflowError(f"step '{name}': hf_deploy needs 'name' or 'repo_id'")
        gate = st.get("gate") if typ != "gate" else st
        if gate is not None and typ != "gate" and not isinstance(gate, dict):
            raise WorkflowError(f"step '{name}': gate must be a mapping")
        if typ == "gate" and not st.get("step"):
            raise WorkflowError(f"step '{name}': a gate step needs 'step' (whose result it checks)")
        if typ == "check" and not st.get("check"):
            raise WorkflowError(f"step '{name}': a check step needs 'check' (a name from ancore.yaml)")
        seen.add(name)
    for key, hooks in (spec.get("hooks") or {}).items():
        if key not in ("on_start", "on_success", "on_failure", "on_finish", "on_step"):
            raise WorkflowError(f"unknown hook '{key}'")
        for h in hooks or []:
            if not str((h or {}).get("webhook", "")).startswith(("http://", "https://")):
                raise WorkflowError(f"hook {key}: each entry needs webhook: <http(s) url>")
    return spec


def _lookup(state: dict, step: str, path: str) -> Any:
    cur: Any = state.get(step, {})
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise WorkflowError(f"steps.{step}.{path} is not available")
        cur = cur[part]
    return cur


def resolve(obj: Any, state: dict) -> Any:
    """Fill {{steps.X.y}} references from earlier steps' outputs."""
    if isinstance(obj, str):
        whole = REF.fullmatch(obj.strip())
        if whole:
            return _lookup(state, whole.group(1), whole.group(2))
        return REF.sub(lambda m: str(_lookup(state, m.group(1), m.group(2))), obj)
    if isinstance(obj, list):
        return [resolve(v, state) for v in obj]
    if isinstance(obj, dict):
        return {k: resolve(v, state) for k, v in obj.items()}
    return obj


def _path(obj: Any, path: str) -> Any:
    for part in path.split("."):
        if not isinstance(obj, dict) or part not in obj:
            return None
        obj = obj[part]
    return obj


def check_gate(gate: dict, result: dict | None, state: dict, outputs: dict | None = None) -> tuple[bool, str]:
    """Score gates (min/max/beat on a metric of the step's result) and output checks (field + equals/min/max/
    exists on any output of the step, e.g. {"field": "result.rows", "min": 500} or {"field": "dataset",
    "exists": true})."""
    if gate.get("field"):
        value = _path({**(outputs or {}), "result": result or {}}, gate["field"])
        if gate.get("exists") and value in (None, "", [], {}):
            return False, f"output check failed: {gate['field']} is missing"
        if "equals" in gate and value != gate["equals"]:
            return False, f"output check failed: {gate['field']} is {value!r}, not {gate['equals']!r}"
        for k, op, cmp in (("min", "below", lambda v, x: v < x), ("max", "above", lambda v, x: v > x)):
            if k in gate:
                try:
                    if cmp(float(value), float(gate[k])):
                        return False, f"output check failed: {gate['field']} {value} is {op} {gate[k]}"
                except (TypeError, ValueError):
                    return False, f"output check failed: {gate['field']} is not a number ({value!r})"
        return True, f"output check passed: {gate['field']} = {value!r}"
    metric = gate.get("metric", "mean_score")
    value = (result or {}).get(metric)
    if value is None:
        return False, f"gate: the step has no '{metric}' to check"
    value = float(value)
    if "min" in gate and value < float(gate["min"]):
        return False, f"gate failed: {metric} {value:.3f} is below {float(gate['min']):g}"
    if "max" in gate and value > float(gate["max"]):
        return False, f"gate failed: {metric} {value:.3f} is above {float(gate['max']):g}"
    if gate.get("beat"):
        other = ((state.get(gate["beat"]) or {}).get("result") or {}).get(metric)
        if other is None:
            return False, f"gate: step '{gate['beat']}' has no {metric} to beat"
        margin = float(gate.get("margin", 0))
        if value < float(other) + margin:
            return False, f"gate failed: {metric} {value:.3f} does not beat {gate['beat']} ({float(other):.3f})"
    return True, f"gate passed: {metric} {value:.3f}"


def final_checkpoint(db: Session, run_id: uuid.UUID) -> Checkpoint | None:
    """The run's stored (not on-GPU) checkpoint with the highest step."""
    rows = db.scalars(select(Checkpoint).where(Checkpoint.run_id == run_id).order_by(Checkpoint.step.desc()))
    return next((c for c in rows if c.r2_prefix.startswith("runs/")), None)


def _now() -> datetime:
    return datetime.now(UTC)


def _finish(db: Session, wf: Workflow, status: WorkflowStatus, error: str | None = None) -> None:
    wf.status, wf.error, wf.finished_at = status, error, _now()
    db.commit()
    hook = {WorkflowStatus.succeeded: "on_success", WorkflowStatus.failed: "on_failure"}.get(status)
    for key in filter(None, (hook, "on_finish")):
        fire_hooks(wf, key)


def fire_hooks(wf: Workflow, key: str, extra: dict | None = None) -> None:
    """POST a small JSON summary to each webhook. A broken hook never stops the workflow."""
    for h in (wf.spec.get("hooks") or {}).get(key) or []:
        body = {
            "event": key,
            "workflow_id": str(wf.id),
            "name": wf.name,
            "status": wf.status.value,
            "error": wf.error,
            "steps": wf.state,
            **(extra or {}),
        }
        try:
            httpx.post(h["webhook"], json=body, timeout=10)
        except httpx.HTTPError:
            pass


def _set(db: Session, wf: Workflow, step: str, **values: Any) -> None:
    state = dict(wf.state or {})
    state[step] = {**state.get(step, {}), **values}
    wf.state = state  # reassign so SQLAlchemy sees the JSON change
    db.commit()


def _start_run(db: Session, wf: Workflow, st: dict) -> Run:
    typ = st["type"]
    spec = resolve(st["spec"], wf.state)
    if typ in CODE_STEPS and not spec.get("bundle"):  # steps that run your code use the latest pushed version
        spec["bundle"] = "version:latest"
        spec.setdefault("project_file", "ancore.yaml")
    if str(spec.get("bundle", "")).startswith("version:"):  # pushed code: "version:latest" or "version:3"
        from .models import ProjectVersion

        want = spec["bundle"].split(":", 1)[1]
        q = select(ProjectVersion).where(ProjectVersion.project_id == wf.project_id)
        q = (
            q.order_by(ProjectVersion.version.desc())
            if want == "latest"
            else q.where(ProjectVersion.version == int(want))
        )
        v = db.scalars(q).first()
        if v is None:
            raise WorkflowError(f"step '{st['name']}': no pushed code version {want} (ancore project push)")
        spec["bundle"] = v.bundle
    if typ == "eval" and spec.get("checkpoint_id") and not spec.get("model"):
        ck = db.get(Checkpoint, uuid.UUID(str(spec["checkpoint_id"])))
        if ck is None:
            raise WorkflowError(f"step '{st['name']}': checkpoint not found")
        spec["model"] = db.get(Run, ck.run_id).spec.get("model")
    kind = RunKind(typ)
    run = Run(project_id=wf.project_id, kind=kind, spec={**spec, "workflow_id": str(wf.id)}, user_id=wf.user_id)
    db.add(run)
    db.flush()
    db.add(RunEvent(run_id=run.id, message=f"{typ} run queued by workflow {wf.name} (step {st['name']})"))
    db.commit()
    return run


def _step_outputs(db: Session, run: Run) -> dict:
    out: dict[str, Any] = {"run_id": str(run.id), "result": run.result or {}}
    if run.kind in (RunKind.sft, RunKind.grpo, RunKind.distill, RunKind.opsd, RunKind.decision):
        ck = final_checkpoint(db, run.id)
        if ck is not None:
            out["checkpoint_id"] = str(ck.id)
    if run.kind == RunKind.pipeline and (run.result or {}).get("dataset"):
        out["dataset"] = run.result["dataset"]
    return out


def _advance_one(db: Session, wf: Workflow, run_check=None) -> bool:
    """Move a workflow forward as far as it can go right now. True if anything changed."""
    steps = wf.spec["steps"]
    if wf.step_index >= len(steps):
        _finish(db, wf, WorkflowStatus.succeeded)
        return True
    st = steps[wf.step_index]
    name, typ = st["name"], st["type"]
    cur = (wf.state or {}).get(name, {})

    def done(msg: str, **values: Any) -> bool:
        _set(db, wf, name, status="succeeded", message=msg, finished_at=_now().isoformat(), **values)
        fire_hooks(wf, "on_step", {"step": name})
        wf.step_index += 1
        db.commit()
        return True

    def fail(msg: str) -> bool:
        _set(db, wf, name, status="failed", message=msg)
        _finish(db, wf, WorkflowStatus.failed, f"step '{name}': {msg}")
        return True

    try:
        if typ in RUN_STEPS:
            if not cur.get("run_id"):
                run = _start_run(db, wf, st)
                _set(db, wf, name, status="running", run_id=str(run.id), started_at=_now().isoformat())
                return True
            run = db.get(Run, uuid.UUID(cur["run_id"]))
            if run is None or run.status not in TERMINAL:
                return False
            if run.status != RunStatus.succeeded:
                return fail(f"run {str(run.id)[:8]} {run.status.value}" + (f": {run.error}" if run.error else ""))
            outs = _step_outputs(db, run)
            if st.get("gate"):
                ok, msg = check_gate(st["gate"], outs["result"], wf.state or {}, outs)
                if not ok:
                    _set(db, wf, name, **outs)
                    return fail(msg)
                return done(msg, **outs)
            return done(f"run {str(run.id)[:8]} succeeded", **outs)

        if typ == "gate":
            src = (wf.state or {}).get(st["step"]) or {}
            ok, msg = check_gate(st, src.get("result"), wf.state or {}, src)
            return done(msg) if ok else fail(msg)

        if typ == "check":
            if run_check is None:
                return False  # only the worker runs your code
            now = _now()
            started = cur.get("started_at")
            if started is None:
                _set(db, wf, name, status="running", started_at=now.isoformat(), polls=0)
                cur = (wf.state or {})[name]
            last = cur.get("last_poll")
            interval = float(st.get("interval", 60))
            if last and (now - datetime.fromisoformat(last)).total_seconds() < interval:
                return False
            res = run_check(wf, st, resolve(st.get("params") or {}, wf.state))
            _set(db, wf, name, last_poll=now.isoformat(), polls=int(cur.get("polls", 0)) + 1, message=res["message"])
            if res["done"]:
                return done(res["message"] or "check passed") if res["ok"] else fail(res["message"] or "check failed")
            if (now - datetime.fromisoformat(cur["started_at"])).total_seconds() > float(st.get("timeout", 3600)):
                return fail(f"check timed out: {res['message']}")
            return True

        if typ == "approval":
            if cur.get("decision") == "approved":
                return done(f"approved by {cur.get('by', 'someone')}")
            if cur.get("decision") == "rejected":
                return fail(f"rejected by {cur.get('by', 'someone')}" + (f": {cur['note']}" if cur.get("note") else ""))
            if wf.status != WorkflowStatus.waiting:
                wf.status = WorkflowStatus.waiting
                _set(db, wf, name, status="waiting", message=st.get("message", "waiting for approval"))
                fire_hooks(wf, "on_step", {"step": name, "waiting_for_approval": True})
                return True
            return False

        if typ == "promote":
            ck = db.get(Checkpoint, uuid.UUID(str(resolve(st["checkpoint_id"], wf.state))))
            if ck is None:
                return fail("checkpoint not found")
            if ck.promotion_status == PromotionStatus.available:
                return done("checkpoint promoted", checkpoint_id=str(ck.id))
            if ck.promotion_status == PromotionStatus.failed and cur.get("run_id"):
                return fail(f"promotion failed: {ck.promotion_error}")
            if not cur.get("run_id"):
                run = db.get(Run, ck.run_id)
                ck.promotion_status, ck.promotion_error = PromotionStatus.pending, None
                job = Run(
                    project_id=wf.project_id,
                    user_id=wf.user_id,
                    kind=RunKind.promote,
                    spec={"checkpoint_id": str(ck.id), "model": run.spec.get("model"), "workflow_id": str(wf.id)},
                )
                db.add(job)
                db.flush()
                db.add(RunEvent(run_id=job.id, message=f"promotion queued by workflow {wf.name}"))
                db.commit()
                _set(db, wf, name, status="running", run_id=str(job.id))
                return True
            return False

        if typ == "hf_deploy":
            if not cur.get("run_id"):
                ck = db.get(Checkpoint, uuid.UUID(str(resolve(st["checkpoint_id"], wf.state))))
                if ck is None:
                    return fail("checkpoint not found")
                run = db.get(Run, ck.run_id)
                repo_id = str(resolve(st.get("repo_id") or st.get("name"), wf.state))
                if "/" not in repo_id:
                    from .settings import get_settings

                    org = get_settings().hf_org.strip()
                    if not org:
                        return fail("hf_deploy needs '<org>/<name>' (ANCORE_HF_ORG is not configured)")
                    repo_id = f"{org}/{repo_id}"
                private = bool(st.get("private", True))
                secret = str(st.get("secret", "HF_TOKEN"))
                job = Run(
                    project_id=wf.project_id,
                    user_id=wf.user_id,
                    kind=RunKind.hf_deploy,
                    spec={
                        "checkpoint_id": str(ck.id),
                        "repo_id": repo_id,
                        "private": private,
                        "secret": secret,
                        "model": run.spec.get("model") if run else None,
                        "workflow_id": str(wf.id),
                    },
                )
                db.add(job)
                db.flush()
                db.add(
                    RunEvent(run_id=job.id, message=f"Hugging Face deploy queued by workflow {wf.name} -> {repo_id}")
                )
                db.commit()
                _set(db, wf, name, status="running", run_id=str(job.id), started_at=_now().isoformat())
                return True
            job = db.get(Run, uuid.UUID(cur["run_id"]))
            if job is None or job.status not in TERMINAL:
                return False
            if job.status != RunStatus.succeeded:
                return fail(f"hf_deploy {str(job.id)[:8]} {job.status.value}" + (f": {job.error}" if job.error else ""))
            res = job.result or {}
            return done(f"pushed to {res.get('url', res.get('repo_id', 'Hugging Face'))}", result=res, **res)

        if typ == "deploy":
            ck = db.get(Checkpoint, uuid.UUID(str(resolve(st["checkpoint_id"], wf.state))))
            if ck is None or ck.promotion_status != PromotionStatus.available:
                return fail("checkpoint is not promoted; add a promote step before deploy")
            dep_name = resolve(st["deployment"], wf.state)
            existing = db.scalar(
                select(Deployment).where(Deployment.project_id == wf.project_id, Deployment.name == dep_name)
            )
            if existing is not None:
                if not st.get("replace", True):
                    return fail(f"deployment '{dep_name}' already exists")
                from .versions import swap_checkpoint  # new version in place, keeps the name

                swap_checkpoint(db, existing, ck, note=f"workflow {wf.name}")
                return done(f"deployment {dep_name} now serves this checkpoint", deployment=dep_name)
            d = Deployment(
                project_id=wf.project_id,
                name=dep_name,
                checkpoint_id=ck.id,
                base_model=db.get(Run, ck.run_id).spec.get("model", ""),
                defaults=st.get("defaults"),
            )
            db.add(d)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                return fail(f"could not create deployment '{dep_name}'")
            return done(f"deployed as {dep_name}", deployment=dep_name)
    except (WorkflowError, ValueError) as e:
        db.rollback()
        return fail(str(e))
    return False


def advance(db: Session, run_check=None) -> int:
    """Advance every active workflow. Returns how many changed. run_check(wf, step, params) -> {ok, done,
    message} runs a user check; only the worker passes it (the API never runs your code)."""
    changed = 0
    for wf in db.scalars(
        select(Workflow).where(Workflow.status.in_([WorkflowStatus.running, WorkflowStatus.waiting]))
    ).all():
        for _ in range(len(wf.spec["steps"]) + 1):  # instant steps (gates, deploys) chain in one pass
            if wf.status not in (WorkflowStatus.running, WorkflowStatus.waiting):
                break
            if not _advance_one(db, wf, run_check):
                break
            changed += 1
    return changed


def start(
    db: Session, project_id: uuid.UUID, spec: dict, name: str | None = None, user_id: uuid.UUID | None = None
) -> Workflow:
    validate(spec)
    for st in spec["steps"]:
        ds = (st.get("spec") or {}).get("dataset")
        if isinstance(ds, str) and "{{" not in ds:
            if not db.scalar(select(Dataset).where(Dataset.project_id == project_id, Dataset.name == ds)):
                raise WorkflowError(f"step '{st['name']}': dataset '{ds}' not found in this project")
    wf = Workflow(
        project_id=project_id,
        name=name or spec.get("name") or "workflow",
        spec=spec,
        state={},
        tags=spec.get("tags"),
        user_id=user_id,
    )
    db.add(wf)
    db.commit()
    db.refresh(wf)
    fire_hooks(wf, "on_start")
    return wf


def decide(db: Session, wf: Workflow, approve: bool, by: str, note: str | None = None) -> Workflow:
    st = wf.spec["steps"][wf.step_index] if wf.step_index < len(wf.spec["steps"]) else None
    if wf.status != WorkflowStatus.waiting or st is None or st["type"] != "approval":
        raise WorkflowError("this workflow is not waiting for an approval")
    _set(db, wf, st["name"], decision="approved" if approve else "rejected", by=by, note=note)
    wf.status = WorkflowStatus.running
    db.commit()
    advance(db)
    db.refresh(wf)
    return wf


def cancel(db: Session, wf: Workflow) -> Workflow:
    if wf.status not in (WorkflowStatus.running, WorkflowStatus.waiting):
        raise WorkflowError(f"workflow is already {wf.status.value}")
    from .services import transition

    for v in (wf.state or {}).values():
        if v.get("run_id"):
            run = db.get(Run, uuid.UUID(v["run_id"]))
            if run is not None and run.status not in TERMINAL:
                transition(db, run, RunStatus.cancelled)
    _finish(db, wf, WorkflowStatus.cancelled, "cancelled")
    return wf
