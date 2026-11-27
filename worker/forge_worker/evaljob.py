"""Eval runs: serve the model (base or base + checkpoint adapter) on the GPU machine, then run
the user's Agent / Environment / Grader in a separate local process that holds no platform
secrets, talking to the model through an SSH tunnel. Scores go to Postgres, traces to storage."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid
from pathlib import Path

from sqlalchemy import select

from forge_api.db import SessionLocal
from forge_api.models import Checkpoint, Dataset, EvalScore, Run, RunStatus
from forge_api.services import log, transition
from forge_api.storage import get_storage

from .provider import Provider, ProviderError
from .settings import WorkerSettings

SERVE_PORT = 8010
SERVED_NAME = "forge-eval-model"


class EvalFailed(Exception):
    pass


def safe_extract(tgz: Path, dest: Path) -> None:
    """Extract a code bundle without letting it write outside dest."""
    with tarfile.open(tgz) as tar:
        tar.extractall(dest, filter="data")


def clean_env(home: Path) -> dict[str, str]:
    """Only what Python needs: none of FORGE_*, cloud keys or tokens from the worker's environment."""
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home),
        "PYTHONUNBUFFERED": "1",
        "LANG": os.environ.get("LANG", "C.UTF-8"),
    }


def secret_env(project_id: uuid.UUID, names: list[str]) -> dict[str, str]:
    """Only the project secrets a job asked for by name (for example an LLM judge's API key)."""
    if not names:
        return {}
    from forge_api.models import Secret
    from forge_api.security import decrypt

    with SessionLocal() as db:
        rows = db.scalars(select(Secret).where(Secret.project_id == project_id, Secret.key.in_(names))).all()
        found = {r.key: decrypt(r.value_encrypted) for r in rows}
    missing = [n for n in names if n not in found]
    if missing:
        raise EvalFailed(f"secrets not found in the project: {', '.join(missing)}")
    return found


class EvalJob:
    def __init__(self, provider: Provider, settings: WorkerSettings, trainer_dir: Path, sleep=time.sleep):
        self.p, self.s, self.trainer_dir, self.sleep = provider, settings, trainer_dir, sleep

    def execute(self, rid: uuid.UUID) -> RunStatus:
        server_pid, tunnel, proc = None, None, None
        storage = get_storage()
        try:
            with SessionLocal() as db:
                run = db.get(Run, rid)
                spec = dict(run.spec)
                project_id = run.project_id
                ds = db.scalar(
                    select(Dataset).where(Dataset.project_id == run.project_id, Dataset.name == spec["dataset"])
                )
                if ds is None or ds.r2_key is None or not storage.exists(ds.r2_key):
                    raise EvalFailed(f"dataset '{spec['dataset']}' has no uploaded file")
                if not storage.exists(spec["bundle"]):
                    raise EvalFailed("the code bundle is missing from storage; run forge eval run again")
                adapter_prefix = None
                if spec.get("checkpoint_id"):
                    ck = db.get(Checkpoint, uuid.UUID(str(spec["checkpoint_id"])))
                    adapter_prefix = ck.r2_prefix
                what = (
                    f"checkpoint {str(spec['checkpoint_id'])[:8]} of {spec['model']}"
                    if adapter_prefix
                    else spec["model"]
                )
                log(db, run, f"serving {what} on the GPU machine")

            with tempfile.TemporaryDirectory() as tmp:
                tmp = Path(tmp)
                # 1. model server on the GPU
                self.p.prepare(self.trainer_dir)
                args = ["--base", spec["model"], "--name", SERVED_NAME, "--port", str(SERVE_PORT)]
                if adapter_prefix:
                    local_adapter = tmp / "adapter"
                    self._download_prefix(adapter_prefix, local_adapter)
                    self.p.put_dir(local_adapter, f"runs/{rid}/adapter")
                    args += ["--adapter", f"runs/{rid}/adapter"]
                server_pid = self.p.start("forge_trainer.serve", args, f"runs/{rid}/serve.log")
                if not self.p.wait_http(SERVE_PORT, "/health", timeout=600):
                    tail = "\n".join(self.p.read_lines(f"runs/{rid}/serve.log", 0)[-5:])
                    raise EvalFailed(f"model server did not start:\n{tail}")
                local_port, tunnel = self.p.tunnel(SERVE_PORT)
                model_name = SERVED_NAME if adapter_prefix else spec["model"]

                # 2. user code in its own process, without secrets
                code = tmp / "code"
                code.mkdir()
                bundle = tmp / "bundle.tgz"
                self._download(spec["bundle"], bundle)
                safe_extract(bundle, code)
                data = tmp / "tasks.jsonl"
                self._download(ds.r2_key, data)
                if spec.get("task_ids"):  # a resumed eval reruns only these tasks
                    keep = {str(t) for t in spec["task_ids"]}
                    rows = [
                        ln
                        for i, ln in enumerate(data.read_text(encoding="utf-8").splitlines())
                        if ln.strip() and str(json.loads(ln).get("id", i)) in keep
                    ]
                    data.write_text("".join(r + "\n" for r in rows), encoding="utf-8")
                out, summary = tmp / "traces.jsonl", tmp / "summary.json"
                cmd = [
                    sys.executable,
                    "-m",
                    "forge_sdk.run",
                    "--project",
                    str(code / spec.get("project_file", "forge.yaml")),
                    "--agent",
                    spec["agent"],
                    "--env",
                    spec["env"],
                    "--grader",
                    spec["grader"],
                    "--dataset",
                    str(data),
                    "--base-url",
                    f"http://127.0.0.1:{local_port}/v1",
                    "--model",
                    model_name,
                    "--out",
                    str(out),
                    "--summary",
                    str(summary),
                    "--concurrency",
                    str(spec.get("concurrency", 4)),
                    "--max-tokens",
                    str(spec.get("max_tokens", 512)),
                    "--temperature",
                    str(spec.get("temperature", 0.0)),
                    "--pass-threshold",
                    str(spec.get("pass_threshold", 1.0)),
                    "--episode-timeout",
                    str(spec.get("episode_timeout", 300)),
                ]
                if spec.get("user"):
                    cmd += ["--user", spec["user"]]
                if spec.get("limit"):
                    cmd += ["--limit", str(spec["limit"])]
                total = min(
                    len(spec["task_ids"]) if spec.get("task_ids") else (ds.row_count or 0), spec.get("limit") or 10**9
                )
                with SessionLocal() as db:
                    run = db.get(Run, rid)
                    log(
                        db,
                        run,
                        f"running {total} tasks (agent={spec['agent']} env={spec['env']} grader={spec['grader']})",
                    )
                    transition(db, run, RunStatus.running)
                stderr = tmp / "stderr.txt"
                # only the secrets this eval asked for by name (for example an LLM judge's key)
                env = {**clean_env(tmp), **secret_env(project_id, spec.get("secrets", []))}
                with stderr.open("w") as err:
                    proc = subprocess.Popen(
                        cmd,
                        cwd=code,
                        env=env,
                        stdout=subprocess.DEVNULL,
                        stderr=err,
                        stdin=subprocess.DEVNULL,
                    )
                    status = self._watch(rid, proc, out, total)
                if status is not None:
                    return status
                if proc.returncode != 0 or not summary.exists():
                    raise EvalFailed(f"eval process failed: {stderr.read_text()[-800:]}")
                return self._finish(rid, out, json.loads(summary.read_text()))
        except (EvalFailed, ProviderError, OSError, KeyError, tarfile.TarError) as e:
            with SessionLocal() as db:
                run = db.get(Run, rid)
                if run.status in (RunStatus.provisioning, RunStatus.running):
                    transition(db, run, RunStatus.failed, str(e))
                return run.status
        finally:
            if proc is not None and proc.poll() is None:
                proc.kill()
            self.p.close_tunnel(tunnel)
            self._cleanup(rid, server_pid)

    def _cleanup(self, rid: uuid.UUID, server_pid: int | None) -> None:
        """Stop the eval's model server and drop its adapter copy. An SSH hiccup here must not crash the worker."""
        for attempt in range(6):
            try:
                if server_pid is not None:
                    self.p.kill(server_pid)
                    server_pid = None
                self.p.remove(f"runs/{rid}/adapter")
                return
            except ProviderError:
                self.sleep(10 * (attempt + 1))

    def _watch(self, rid: uuid.UUID, proc: subprocess.Popen, out: Path, total: int) -> RunStatus | None:
        started, reported = time.monotonic(), 0
        while proc.poll() is None:
            self.sleep(self.s.poll_seconds)
            done = sum(1 for _ in out.open()) if out.exists() else 0
            minutes = (time.monotonic() - started) / 60
            with SessionLocal() as db:
                run = db.get(Run, rid)
                if done > reported:
                    scores = [json.loads(ln).get("score") or 0 for ln in out.open() if ln.strip()]
                    log(db, run, f"{done}/{total} tasks done, mean score so far {sum(scores) / len(scores):.3f}")
                    reported = done
                if self.s.hourly_usd:
                    run.cost_estimate_usd = round(minutes / 60 * self.s.hourly_usd, 4)
                    db.commit()
                if run.status == RunStatus.cancelled:
                    proc.kill()
                    log(db, run, "stopped the eval after cancel")
                    return RunStatus.cancelled
                if minutes > self.s.max_runtime_min:
                    proc.kill()
                    raise EvalFailed(f"stopped: ran longer than the {self.s.max_runtime_min} min limit")
        return None

    def _finish(self, rid: uuid.UUID, out: Path, summary: dict) -> RunStatus:
        traces = [json.loads(ln) for ln in out.open() if ln.strip()]
        get_storage().put_file(f"runs/{rid}/traces.jsonl", out)
        with SessionLocal() as db:
            run = db.get(Run, rid)
            for t in traces:
                db.add(
                    EvalScore(
                        run_id=rid,
                        task_id=str(t["task_id"]),
                        score=t.get("score") or 0.0,
                        error=t.get("error"),
                        explanation=t.get("explanation") or "",
                        seconds=t.get("seconds") or 0.0,
                    )
                )
            run.result = summary
            db.commit()
            log(
                db,
                run,
                f"mean score {summary['mean_score']:.3f}, pass rate {summary['pass_rate']:.1%}, "
                f"{summary['errors']} errors over {summary['tasks']} tasks",
            )
            transition(db, run, RunStatus.succeeded)
        return RunStatus.succeeded

    def _download(self, key: str, dest: Path) -> None:
        get_storage().get_file(key, dest)

    def _download_prefix(self, prefix: str, dest: Path) -> None:
        """Adapters are a handful of files: the trainer writes these names."""
        dest.mkdir(parents=True, exist_ok=True)
        st = get_storage()
        for name in (
            "adapter_config.json",
            "adapter_model.safetensors",
            "tokenizer.json",
            "tokenizer_config.json",
            "chat_template.jinja",
            "special_tokens_map.json",
        ):
            key = f"{prefix}/{name}"
            if st.exists(key):
                self._download(key, dest / name)
        if not (dest / "adapter_model.safetensors").exists():
            raise EvalFailed(f"no adapter weights at {prefix}")
