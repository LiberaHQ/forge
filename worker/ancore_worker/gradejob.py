"""Regrade: score an eval's saved traces with a (new or fixed) grader, without calling the model."""

from __future__ import annotations

import json
import tempfile
import uuid
from pathlib import Path

from ancore_api.db import SessionLocal
from ancore_api.models import EvalScore, Run, RunStatus
from ancore_api.services import log, transition
from ancore_api.storage import get_storage

from .evaljob import EvalFailed, secret_env
from .online import run_grader


def execute_grade(rid: uuid.UUID) -> RunStatus:
    try:
        with SessionLocal() as db:
            run = db.get(Run, rid)
            spec = dict(run.spec)
            source = uuid.UUID(str(spec["source_run"]))
            project_id = run.project_id
            transition(db, run, RunStatus.running)
        st = get_storage()
        key = f"runs/{source}/traces.jsonl"
        if not st.exists(key):
            raise EvalFailed("the source eval has no saved traces")
        traces = [json.loads(ln) for ln in st.iter_lines(key) if ln.strip()]
        items = [{"id": t["task_id"], "messages": t.get("messages") or [], "task": t.get("task") or {}} for t in traces]
        with SessionLocal() as db:
            log(
                db,
                db.get(Run, rid),
                f"regrading {len(items)} saved traces of eval {str(source)[:8]} with {spec['grader']}",
            )
        scores = {
            r["id"]: r
            for r in run_grader(
                spec["bundle"],
                spec.get("project_file", "ancore.yaml"),
                spec["grader"],
                items,
                secret_env(project_id, spec.get("secrets", [])),
            )
        }
        out = []
        for t in traces:
            r = scores.get(t["task_id"], {})
            out.append(
                {
                    **t,
                    "score": r.get("score", 0.0),
                    "explanation": r.get("explanation", ""),
                    "error": r.get("error"),
                    "regraded_from": str(source),
                }
            )
        n = len(out) or 1
        threshold = float(spec.get("pass_threshold", 1.0))
        summary = {
            "tasks": len(out),
            "mean_score": round(sum(t["score"] or 0 for t in out) / n, 4),
            "pass_rate": round(sum((t["score"] or 0) >= threshold for t in out) / n, 4),
            "errors": sum(t["error"] is not None for t in out),
        }
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "traces.jsonl"
            f.write_text("".join(json.dumps(t, ensure_ascii=False, default=str) + "\n" for t in out))
            st.put_file(f"runs/{rid}/traces.jsonl", f)
        with SessionLocal() as db:
            run = db.get(Run, rid)
            for t in out:
                db.add(
                    EvalScore(
                        run_id=rid,
                        task_id=str(t["task_id"]),
                        score=t["score"] or 0.0,
                        error=t["error"],
                        explanation=t["explanation"] or "",
                        seconds=0.0,
                    )
                )
            run.result = summary
            db.commit()
            log(
                db,
                run,
                f"mean score {summary['mean_score']:.3f}, pass rate {summary['pass_rate']:.1%} "
                f"(regraded, no model calls)",
            )
            transition(db, run, RunStatus.succeeded)
        return RunStatus.succeeded
    except (EvalFailed, OSError, KeyError, ValueError) as e:
        with SessionLocal() as db:
            run = db.get(Run, rid)
            if run.status in (RunStatus.provisioning, RunStatus.running):
                transition(db, run, RunStatus.failed, str(e)[:2000])
            return run.status


def execute_judge(rid: uuid.UUID) -> RunStatus:
    """Structured annotations (labels) for an eval's saved traces. No model calls to your model; the judge
    may call its own (an LLM judge reads its key from the secrets you pass)."""
    from collections import Counter

    try:
        with SessionLocal() as db:
            run = db.get(Run, rid)
            spec = dict(run.spec)
            source = uuid.UUID(str(spec["source_run"]))
            project_id = run.project_id
            transition(db, run, RunStatus.running)
        st = get_storage()
        key = f"runs/{source}/traces.jsonl"
        if not st.exists(key):
            raise EvalFailed("the source eval has no saved traces")
        traces = [json.loads(ln) for ln in st.iter_lines(key) if ln.strip()]
        items = [
            {
                "id": t["task_id"],
                "messages": t.get("messages") or [],
                "task": t.get("task") or {},
                "metadata": {k: v for k, v in (t.get("metadata") or {}).items() if k != "sandbox"},
            }
            for t in traces
        ]
        with SessionLocal() as db:
            log(
                db,
                db.get(Run, rid),
                f"judge {spec['judge']} is annotating {len(items)} traces of eval {str(source)[:8]}",
            )
        rows = run_grader(
            spec["bundle"],
            spec.get("project_file", "ancore.yaml"),
            spec["judge"],
            items,
            secret_env(project_id, spec.get("secrets", [])),
            judge=True,
        )
        by_id = {r["id"]: r for r in rows}
        scores = {s["task_id"]: s for s in traces}
        counts: dict[str, Counter] = {}
        numbers: dict[str, list[float]] = {}
        for r in rows:
            for k, v in (r.get("annotations") or {}).items():
                if isinstance(v, int | float) and not isinstance(v, bool):
                    numbers.setdefault(k, []).append(float(v))
                elif v is not None:
                    counts.setdefault(k, Counter())[str(v)] += 1
        summary = {
            "tasks": len(rows),
            "errors": sum(1 for r in rows if r.get("error")),
            "labels": {k: dict(c) for k, c in counts.items()},
            "means": {k: round(sum(v) / len(v), 3) for k, v in numbers.items()},
        }
        with SessionLocal() as db:
            run = db.get(Run, rid)
            for tid, t in scores.items():
                r = by_id.get(tid, {})
                db.add(
                    EvalScore(
                        run_id=rid,
                        task_id=str(tid),
                        score=float(t.get("score") or 0.0),
                        error=r.get("error"),
                        explanation=", ".join(f"{k}={v}" for k, v in (r.get("annotations") or {}).items()),
                        seconds=0.0,
                        annotations=r.get("annotations") or {},
                    )
                )
            run.result = summary
            db.commit()
            log(db, run, "labels: " + "; ".join(f"{k} {dict(c)}" for k, c in counts.items()) or "no labels")
            transition(db, run, RunStatus.succeeded)
        return RunStatus.succeeded
    except (EvalFailed, OSError, KeyError, ValueError) as e:
        with SessionLocal() as db:
            run = db.get(Run, rid)
            if run.status in (RunStatus.provisioning, RunStatus.running):
                transition(db, run, RunStatus.failed, str(e)[:2000])
            return run.status
