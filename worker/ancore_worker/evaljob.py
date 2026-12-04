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

from ancore_api.db import SessionLocal
from ancore_api.models import Checkpoint, Dataset, EvalScore, Run, RunStatus
from ancore_api.services import log, transition
from ancore_api.storage import get_storage

from .provider import Provider, ProviderError
from .settings import WorkerSettings

SERVE_PORT = 8010
SERVED_NAME = "ancore-eval-model"


class EvalFailed(Exception):
    pass


def safe_extract(tgz: Path, dest: Path) -> None:
    """Extract a code bundle without letting it write outside dest."""
    with tarfile.open(tgz) as tar:
        tar.extractall(dest, filter="data")


def clean_env(home: Path) -> dict[str, str]:
    """Only what Python needs: none of ANCORE_*, cloud keys or tokens from the worker's environment."""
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
    from ancore_api.models import ApiKey, OrgSecret, Project, Secret
    from ancore_api.security import decrypt

    with SessionLocal() as db:
        proj = db.get(Project, project_id)
        org_id = proj.org_id
        maker = db.get(ApiKey, proj.created_by_key_id) if proj.created_by_key_id else None
        limited = maker is not None and maker.scope == "own"  # a limited key's projects don't get org secrets
        shared = (
            []
            if limited
            else db.scalars(select(OrgSecret).where(OrgSecret.org_id == org_id, OrgSecret.key.in_(names))).all()
        )
        found = {r.key: decrypt(r.value_encrypted) for r in shared}  # org-wide secrets...
        rows = db.scalars(select(Secret).where(Secret.project_id == project_id, Secret.key.in_(names))).all()
        found.update({r.key: decrypt(r.value_encrypted) for r in rows})  # ...a project secret of the same name wins
    missing = [n for n in names if n not in found]
    if missing:
        raise EvalFailed(f"secrets not found in the project: {', '.join(missing)}")
    return found


SET_KEYS = (
    "harness",
    "orchestrator",
    "hinter",
    "agent",
    "env",
    "grader",
    "user",
    "dataset",
    "limit",
    "concurrency",
    "max_tokens",
    "temperature",
    "pass_threshold",
    "episode_timeout",
    "num_samples",
    "max_retries",
    "on_error",
)


def eval_sets(spec: dict) -> list[dict]:
    """One eval set, or spec["sets"]: [{name, agent, env, grader, dataset, ...}] run against the same model.
    Each set falls back to the top-level values for anything it leaves out."""
    base = {k: spec[k] for k in SET_KEYS if k in spec}
    if not spec.get("sets"):
        return [{"name": "main", **base}]
    return [{**base, **{k: v for k, v in s.items() if k in (*SET_KEYS, "name")}} for s in spec["sets"]]


def combine(summaries: dict[str, dict]) -> dict:
    if len(summaries) == 1:
        return next(iter(summaries.values()))
    vals = list(summaries.values())
    return {
        "tasks": sum(v["tasks"] for v in vals),
        "mean_score": round(sum(v["mean_score"] for v in vals) / len(vals), 4),  # each set counts equally
        "pass_rate": round(sum(v["pass_rate"] for v in vals) / len(vals), 4),
        "errors": sum(v["errors"] for v in vals),
        "sets": summaries,
    }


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
                for es in eval_sets(spec):
                    ds = db.scalar(
                        select(Dataset).where(Dataset.project_id == run.project_id, Dataset.name == es.get("dataset"))
                    )
                    if ds is None or ds.r2_key is None or not storage.exists(ds.r2_key):
                        raise EvalFailed(f"dataset '{es.get('dataset')}' has no uploaded file")
                if not storage.exists(spec["bundle"]):
                    raise EvalFailed("the code bundle is missing from storage; run ancore eval run again")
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
                server_pid = self.p.start("ancore_trainer.serve", args, f"runs/{rid}/serve.log")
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
                sets = eval_sets(spec)
                env = {**clean_env(tmp), **secret_env(project_id, spec.get("secrets", []))}
                out = tmp / "traces.jsonl"
                out.write_text("")
                summaries: dict[str, dict] = {}
                started = False
                for es in sets:
                    with SessionLocal() as db:
                        ds = db.scalar(
                            select(Dataset).where(Dataset.project_id == project_id, Dataset.name == es["dataset"])
                        )
                    if ds is None or ds.r2_key is None or not storage.exists(ds.r2_key):
                        raise EvalFailed(f"dataset '{es['dataset']}' has no uploaded file")
                    data = tmp / f"tasks-{es['name']}.jsonl"
                    self._download(ds.r2_key, data)
                    if spec.get("task_ids"):  # a resumed eval reruns only these tasks
                        keep = {str(t) for t in spec["task_ids"]}
                        prefix = f"{es['name']}/" if len(sets) > 1 else ""
                        rows = [
                            ln
                            for i, ln in enumerate(data.read_text(encoding="utf-8").splitlines())
                            if ln.strip() and f"{prefix}{json.loads(ln).get('id', i)}".split("#")[0] in keep
                        ]
                        data.write_text("".join(r + "\n" for r in rows), encoding="utf-8")
                    self._fetch_blobs(project_id, data, tmp / "blobs")
                    env["ANCORE_BLOB_DIR"] = str(tmp / "blobs")
                    part, summary = tmp / f"traces-{es['name']}.jsonl", tmp / f"summary-{es['name']}.json"
                    cmd = [
                        sys.executable,
                        "-m",
                        "ancore_sdk.run",
                        "--project",
                        str(code / spec.get("project_file", "ancore.yaml")),
                        *(["--harness", es["harness"]] if es.get("harness") else []),
                        *[x for k in ("agent", "env", "grader") if es.get(k) for x in (f"--{k}", es[k])],
                        *(["--orchestrator", es["orchestrator"]] if es.get("orchestrator") else []),
                        *(["--hinter", es["hinter"]] if es.get("hinter") else []),
                        "--dataset",
                        str(data),
                        "--base-url",
                        f"http://127.0.0.1:{local_port}/v1",
                        "--model",
                        model_name,
                        "--out",
                        str(part),
                        "--summary",
                        str(summary),
                        "--concurrency",
                        str(es.get("concurrency", 4)),
                        "--max-tokens",
                        str(es.get("max_tokens", 512)),
                        "--temperature",
                        str(es.get("temperature", 0.7 if int(es.get("num_samples", 1)) > 1 else 0.0)),
                        "--pass-threshold",
                        str(es.get("pass_threshold", 1.0)),
                        "--episode-timeout",
                        str(es.get("episode_timeout", 300)),
                        "--num-samples",
                        str(es.get("num_samples", 1)),
                        "--max-retries",
                        str(es.get("max_retries", 2)),
                        "--on-error",
                        es.get("on_error", "record"),
                    ]
                    if es.get("user"):
                        cmd += ["--user", es["user"]]
                    if es.get("limit"):
                        cmd += ["--limit", str(es["limit"])]
                    n_rows = sum(1 for ln in data.read_text(encoding="utf-8").splitlines() if ln.strip())
                    total = min(n_rows, es.get("limit") or 10**9) * int(es.get("num_samples", 1))
                    with SessionLocal() as db:
                        run = db.get(Run, rid)
                        log(
                            db,
                            run,
                            f"running {total} episodes"
                            + (f" of set {es['name']}" if len(sets) > 1 else "")
                            + (
                                f" (harness {es['harness']})"
                                if es.get("harness")
                                else f" (agent={es.get('agent')} env={es.get('env')} grader={es.get('grader')})"
                            ),
                        )
                        if not started:
                            transition(db, run, RunStatus.running)
                            started = True
                    stderr = tmp / "stderr.txt"
                    with stderr.open("w") as err:
                        proc = subprocess.Popen(
                            cmd,
                            cwd=code,
                            env=env,
                            stdout=subprocess.DEVNULL,
                            stderr=err,
                            stdin=subprocess.DEVNULL,
                        )
                        status = self._watch(rid, proc, part, total)
                    if status is not None:
                        return status
                    if proc.returncode != 0 or not summary.exists():
                        raise EvalFailed(f"eval process failed: {stderr.read_text()[-800:]}")
                    summaries[es["name"]] = json.loads(summary.read_text())
                    with out.open("a", encoding="utf-8") as f:
                        for ln in part.read_text(encoding="utf-8").splitlines():
                            if ln.strip():
                                t = json.loads(ln)
                                if len(sets) > 1:
                                    t["task_id"] = f"{es['name']}/{t['task_id']}"
                                    t.setdefault("metadata", {})["set"] = es["name"]
                                f.write(json.dumps(t, ensure_ascii=False) + "\n")
                return self._finish(rid, out, combine(summaries))
        except (EvalFailed, ProviderError, OSError, KeyError, tarfile.TarError) as e:
            with SessionLocal() as db:
                run = db.get(Run, rid)
                if run.status in (RunStatus.provisioning, RunStatus.running):
                    if isinstance(e, (ProviderError, OSError)):  # our machine, not their eval: refunded
                        run.result = {**(run.result or {}), "platform_failure": True}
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
                from ancore_api.credits import meter_training

                meter_training(db, run)  # the person's balance and history show the eval's cost as it runs
                db.commit()
                if run.status == RunStatus.cancelled:
                    proc.kill()
                    log(db, run, "stopped the eval after cancel")
                    return RunStatus.cancelled
                from ancore_api.credits import over_budget

                if over_budget(db, run):
                    proc.kill()
                    raise EvalFailed("stopped: out of credit")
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

    def _fetch_blobs(self, project_id: uuid.UUID, tasks: Path, dest: Path) -> None:
        """Download every blob:<sha256> the tasks mention, for ancore_sdk.blobs.blob_path."""
        from ancore_sdk.blobs import refs_in

        dest.mkdir(exist_ok=True)
        shas: set[str] = set()
        for ln in tasks.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                shas |= refs_in(json.loads(ln))
        for sha in sorted(shas):
            if (dest / sha).exists():
                continue
            key = f"blobs/{project_id}/{sha}"
            if not get_storage().exists(key):
                raise EvalFailed(f"task file blob:{sha[:12]}… was never uploaded (ancore blobs upload)")
            self._download(key, dest / sha)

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
            "decision.json",
        ):
            key = f"{prefix}/{name}"
            if st.exists(key):
                self._download(key, dest / name)
        if not (dest / "adapter_model.safetensors").exists():
            raise EvalFailed(f"no adapter weights at {prefix}")
