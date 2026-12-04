"""Online evals: the deployment's grader scores live traffic as it arrives (no GPU needed)."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select

from ancore_api.db import SessionLocal
from ancore_api.models import Conversation, Deployment
from ancore_api.storage import get_storage

from .evaljob import EvalFailed, clean_env, safe_extract, secret_env


def sampled(conv_id, rate: float) -> bool:
    """Deterministic sampling, so a conversation is always either in or out."""
    return int(hashlib.sha256(str(conv_id).encode()).hexdigest()[:8], 16) % 10_000 < rate * 10_000


def run_grader(
    bundle: str,
    project_file: str,
    grader: str,
    items: list[dict],
    env_extra: dict[str, str],
    timeout: float = 600,
    judge: bool = False,
) -> list[dict]:
    """Run ancore_sdk.grade on items in a separate process holding only the chosen secrets."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        code = tmp / "code"
        code.mkdir()
        get_storage().get_file(bundle, tmp / "bundle.tgz")
        safe_extract(tmp / "bundle.tgz", code)
        inp, out = tmp / "in.jsonl", tmp / "out.jsonl"
        inp.write_text("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items))
        p = subprocess.run(
            [
                sys.executable,
                "-m",
                "ancore_sdk.grade",
                "--project",
                str(code / project_file),
                "--judge" if judge else "--grader",
                grader,
                "--in",
                str(inp),
                "--out",
                str(out),
            ],
            cwd=code,
            env={**clean_env(tmp), **env_extra},
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
        if p.returncode != 0 or not out.exists():
            raise EvalFailed(f"grader process failed: {p.stderr[-800:]}")
        return [json.loads(ln) for ln in out.read_text().splitlines() if ln.strip()]


def score_conversations(batch: int = 20) -> int:
    """Score the next batch of unscored conversations of every deployment with an online eval."""
    done = 0
    with SessionLocal() as db:
        deps = db.scalars(select(Deployment).where(Deployment.online_eval.is_not(None))).all()
        jobs = []
        for d in deps:
            convs = db.scalars(
                select(Conversation)
                .where(Conversation.deployment_id == d.id, Conversation.scored_at.is_(None))
                .order_by(Conversation.created_at)
                .limit(batch)
            ).all()
            if convs:
                jobs.append((d.project_id, dict(d.online_eval), [c.id for c in convs]))
    for project_id, oe, conv_ids in jobs:
        with SessionLocal() as db:
            convs = [db.get(Conversation, i) for i in conv_ids]
            now = datetime.now(UTC)
            todo = []
            for c in convs:
                if c.status_code != 200 or not c.messages or c.response is None or not sampled(c.id, oe["sample_rate"]):
                    c.scored_at = now  # skipped: failed, zero-retention or not in the sample
                else:
                    todo.append(c)
            db.commit()
            if not todo:
                continue
            items = [
                {"id": str(c.id), "messages": [*c.messages, {"role": "assistant", "content": c.response}], "task": {}}
                for c in todo
            ]
            try:
                scores = {
                    r["id"]: r
                    for r in run_grader(
                        oe["bundle"],
                        oe.get("project_file", "ancore.yaml"),
                        oe["grader"],
                        items,
                        secret_env(project_id, oe.get("secrets")),
                    )
                }
            except (EvalFailed, OSError, subprocess.TimeoutExpired) as e:
                for c in todo:
                    c.scored_at, c.score_explanation = now, f"online eval failed: {str(e)[:500]}"
                db.commit()
                continue
            for c in todo:
                r = scores.get(str(c.id), {})
                c.score, c.scored_at = r.get("score"), now
                c.score_explanation = (r.get("error") or r.get("explanation") or "")[:2000]
                done += 1
            db.commit()
    return done
