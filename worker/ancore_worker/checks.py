"""Runs a workflow's check step: your function from ancore.yaml, in its own process with only named secrets."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from ancore_api.storage import get_storage

from .evaljob import EvalFailed, clean_env, safe_extract, secret_env


def run_check(wf, step: dict, params: dict, timeout: float = 120) -> dict:
    spec = step.get("spec") or {}
    bundle = spec.get("bundle") or "version:latest"  # no bundle: the project's latest pushed code
    if bundle.startswith("version:"):
        from sqlalchemy import select

        from ancore_api.db import SessionLocal
        from ancore_api.models import ProjectVersion

        want = bundle.split(":", 1)[1]
        with SessionLocal() as db:
            q = select(ProjectVersion).where(ProjectVersion.project_id == wf.project_id)
            q = (
                q.order_by(ProjectVersion.version.desc())
                if want == "latest"
                else q.where(ProjectVersion.version == int(want))
            )
            v = db.scalars(q).first()
        if v is None:
            return {"ok": False, "done": True, "message": f"no pushed code version {want}"}
        bundle = v.bundle
    try:
        env_extra = secret_env(wf.project_id, spec.get("secrets", []))
    except EvalFailed as e:
        return {"ok": False, "done": True, "message": str(e)}
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        code = tmp / "code"
        code.mkdir()
        try:
            get_storage().get_file(bundle, tmp / "bundle.tgz")
        except OSError:
            return {"ok": False, "done": True, "message": "the check's code bundle is missing"}
        safe_extract(tmp / "bundle.tgz", code)
        ctx = tmp / "ctx.json"
        ctx.write_text(json.dumps({"params": params, "steps": wf.state or {}}, default=str))
        try:
            p = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "ancore_sdk.checks",
                    "--project",
                    str(code / spec.get("project_file", "ancore.yaml")),
                    "--check",
                    step["check"],
                    "--context",
                    str(ctx),
                ],
                cwd=code,
                env={**clean_env(tmp), **env_extra},
                capture_output=True,
                text=True,
                timeout=timeout,
                stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "done": False, "message": f"check took longer than {timeout:g}s; trying again later"}
    try:
        return json.loads(p.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        return {"ok": False, "done": True, "message": f"check crashed: {p.stderr.strip()[-300:]}"}
