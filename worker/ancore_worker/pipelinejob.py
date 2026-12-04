"""Pipeline runs: your Python writes a dataset. Runs here (no GPU) in its own process with only the
secrets you named; the rows are checked like an upload and stored as a new dataset."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ancore_api.db import SessionLocal
from ancore_api.models import Dataset, DatasetKind, DatasetStatus, Run, RunStatus
from ancore_api.services import log, transition
from ancore_api.storage import get_storage
from ancore_common.jsonl import BadLine, validate_lines

from .evaljob import EvalFailed, clean_env, safe_extract, secret_env


def execute_pipeline(rid: uuid.UUID, timeout: float = 3600) -> RunStatus:
    st = get_storage()
    try:
        with SessionLocal() as db:
            run = db.get(Run, rid)
            spec, project_id = dict(run.spec), run.project_id
            inputs = {}
            for name in spec.get("inputs") or []:
                ds = db.scalar(select(Dataset).where(Dataset.project_id == project_id, Dataset.name == name))
                if ds is None or ds.status != DatasetStatus.ready:
                    raise EvalFailed(f"input dataset '{name}' is missing or not ready")
                inputs[name] = ds.r2_key
            transition(db, run, RunStatus.running)
            log(db, run, f"running pipeline {spec['pipeline']} → dataset {spec['output']}")
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            code, ins = tmp / "code", tmp / "inputs"
            code.mkdir()
            ins.mkdir()
            st.get_file(spec["bundle"], tmp / "bundle.tgz")
            safe_extract(tmp / "bundle.tgz", code)
            for name, key in inputs.items():
                st.get_file(key, ins / f"{name}.jsonl")
            out = tmp / "rows.jsonl"
            p = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "ancore_sdk.pipeline",
                    "--project",
                    str(code / spec.get("project_file", "ancore.yaml")),
                    "--pipeline",
                    spec["pipeline"],
                    "--inputs",
                    str(ins),
                    "--params",
                    json.dumps(spec.get("params") or {}),
                    "--out",
                    str(out),
                ],
                cwd=code,
                env={**clean_env(tmp), **secret_env(project_id, spec.get("secrets", []))},
                capture_output=True,
                text=True,
                timeout=timeout,
                stdin=subprocess.DEVNULL,
            )
            with SessionLocal() as db:
                run = db.get(Run, rid)
                for ln in p.stderr.strip().splitlines()[-20:]:
                    log(db, run, ln[:500], "error" if p.returncode else "info")
            if p.returncode != 0:
                raise EvalFailed(f"pipeline failed: {p.stderr.strip()[-600:]}")
            try:
                rows = validate_lines(out.open("rb"), spec.get("output_kind", "train"))
            except BadLine as e:
                raise EvalFailed(f"pipeline output is not a valid dataset: {e}") from e
            with SessionLocal() as db:
                existing = db.scalar(
                    select(Dataset).where(Dataset.project_id == project_id, Dataset.name == spec["output"])
                )
                if existing is not None and not spec.get("overwrite"):
                    raise EvalFailed(f"dataset '{spec['output']}' already exists (set overwrite)")
                d = existing or Dataset(
                    project_id=project_id, name=spec["output"], kind=DatasetKind(spec.get("output_kind", "train"))
                )
                if existing is None:
                    db.add(d)
                    try:
                        db.flush()
                    except IntegrityError as e:
                        raise EvalFailed(f"dataset '{spec['output']}' already exists") from e
                d.r2_key = f"datasets/{project_id}/{d.id}.jsonl"
                st.put_file(d.r2_key, out)
                d.row_count, d.status, d.error = rows, DatasetStatus.ready, None
                run = db.get(Run, rid)
                run.result = {"dataset": d.name, "rows": rows}
                db.commit()
                log(db, run, f"wrote {rows} rows to dataset {d.name}")
                transition(db, run, RunStatus.succeeded)
        return RunStatus.succeeded
    except (EvalFailed, OSError, KeyError, ValueError, subprocess.TimeoutExpired) as e:
        with SessionLocal() as db:
            run = db.get(Run, rid)
            if run.status in (RunStatus.provisioning, RunStatus.running):
                transition(db, run, RunStatus.failed, str(e)[:2000])
            return run.status
