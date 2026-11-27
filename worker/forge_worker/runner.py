"""Takes one queued run from start to finish on a Provider."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
import tempfile
import time
import uuid
from dataclasses import fields
from functools import lru_cache
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from forge_api.db import SessionLocal
from forge_api.models import Checkpoint, Dataset, DatasetStatus, Run, RunEvent, RunKind, RunStatus
from forge_api.services import log, transition
from forge_api.settings import REPO_ROOT
from forge_api.storage import get_storage

from .provider import Provider, ProviderError
from .settings import WorkerSettings

TRAINER_DIR = REPO_ROOT / "trainer"
SUPPORTED = {RunKind.sft, RunKind.grpo, RunKind.eval, RunKind.promote, RunKind.grade, RunKind.distill}
SDK_DIR = REPO_ROOT / "sdk" / "forge_sdk"


class RunFailed(Exception):
    pass


@lru_cache
def trainer_spec_fields() -> dict[str, frozenset[str]]:
    """The trainer's own spec fields (spec.py is standard-library only, so it imports anywhere)."""
    name = "_forge_trainer_spec"
    spec = importlib.util.spec_from_file_location(name, TRAINER_DIR / "forge_trainer" / "spec.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses look their module up here
    spec.loader.exec_module(mod)
    return {
        "sft": frozenset(f.name for f in fields(mod.SFTSpec)),
        "grpo": frozenset(f.name for f in fields(mod.GRPOSpec)),
    }


def claim_next() -> uuid.UUID | None:
    """Atomically take the oldest queued run. SKIP LOCKED lets several workers share one queue."""
    with SessionLocal() as db:
        run = db.scalars(
            select(Run)
            .where(Run.status == RunStatus.queued)
            .order_by(Run.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        ).first()
        if run is None:
            return None
        if run.kind not in SUPPORTED:
            transition(db, run, RunStatus.failed, f"the worker can't run {run.kind.value} runs yet")
            return None
        transition(db, run, RunStatus.provisioning)
        return run.id


def build_spec(platform_spec: dict, run_id: uuid.UUID, allowed: set[str]) -> tuple[dict, list[str]]:
    """Platform spec -> the trainer's spec. Returns (spec, warnings about dropped keys)."""
    out, dropped = {}, []
    for k, v in platform_spec.items():
        if k in ("dataset", "eval_dataset", "output_dir", "eval", "bundle", "project_dir", "teacher", "distilled_from"):
            continue
        (out.__setitem__(k, v) if k in allowed else dropped.append(k))
    out["dataset"] = f"runs/{run_id}/train.jsonl"
    out["output_dir"] = f"outputs/run-{run_id}"
    if "bundle" in platform_spec:
        out["project_dir"] = f"runs/{run_id}/code"
    warnings = [f"ignored spec keys the trainer doesn't know: {', '.join(sorted(dropped))}"] if dropped else []
    if "eval_dataset" in platform_spec and "eval" not in platform_spec:
        warnings.append("eval_dataset was given without --agent/--env/--grader, so no eval will run afterwards")
    return out, warnings


def _progress(info: dict) -> str:
    for k in ("loss", "reward"):
        a, b = info.get(f"first_{k}"), info.get(f"last_{k}")
        if a is not None and b is not None:
            return f"{k} {a:.2f} → {b:.2f}"
    return "done"


def _fmt_metrics(row: dict) -> str:
    parts = [f"step {row.get('step')}"]
    for k, f in (
        ("reward", "{:.3f}"),
        ("loss", "{:.3f}"),
        ("grad_norm", "{:.2f}"),
        ("learning_rate", "{:.1e}"),
        ("completions/mean_length", "{:.0f}"),
    ):
        if isinstance(row.get(k), int | float):
            name = {"learning_rate": "lr", "completions/mean_length": "answer_len"}.get(k, k)
            parts.append(f"{name} " + f.format(row[k]))
    return "  ".join(parts)


class Runner:
    def __init__(self, provider: Provider, settings: WorkerSettings, sleep=time.sleep):
        self.p = provider
        self.s = settings
        self.sleep = sleep

    def execute(self, run_id: uuid.UUID) -> RunStatus:
        with SessionLocal() as db:
            kind = db.get(Run, run_id).kind
        if kind == RunKind.eval:
            from .evaljob import EvalJob

            return EvalJob(self.p, self.s, TRAINER_DIR, self.sleep).execute(run_id)
        if kind == RunKind.distill:
            from .distill import teach

            try:
                teach(run_id)  # the teacher writes the answers; then it's ordinary fine-tuning
            except Exception as e:  # noqa: BLE001
                return self._fail(run_id, None, f"teacher step failed: {e}")
            return self._train(run_id)
        if kind == RunKind.grade:
            from .gradejob import execute_grade

            return execute_grade(run_id)
        if kind == RunKind.promote:
            from .promote import PromoteJob

            return PromoteJob(self.p, self.s, TRAINER_DIR, self.sleep).execute(run_id)
        return self._train(run_id)

    def _train(self, run_id: uuid.UUID) -> RunStatus:
        pid = None
        rid = run_id
        out_rel = f"outputs/run-{rid}"
        try:
            with SessionLocal() as db:
                run = db.get(Run, rid)
                kind = run.kind
                spec, warnings = build_spec(
                    run.spec, rid, trainer_spec_fields()["grpo" if kind == RunKind.grpo else "sft"]
                )
                bundle = run.spec.get("bundle")
                if kind == RunKind.grpo and not (bundle and get_storage().exists(bundle)):
                    raise RunFailed("GRPO needs your code bundle (env and grader); run forge train run again")
                ds = db.scalar(
                    select(Dataset).where(Dataset.project_id == run.project_id, Dataset.name == run.spec.get("dataset"))
                )
                if ds is None or ds.status != DatasetStatus.ready:
                    raise RunFailed(f"dataset '{run.spec.get('dataset')}' is missing or not ready")
                for w in warnings:
                    log(db, run, w, "warning")
                log(db, run, f"preparing the GPU machine ({self.p.workdir})")

            self.p.prepare(TRAINER_DIR)
            self.p.put_dir(SDK_DIR, "forge_sdk")  # graders import forge_sdk on the machine
            with tempfile.TemporaryDirectory() as tmp:
                if bundle:
                    from .evaljob import safe_extract

                    tgz, code = Path(tmp) / "bundle.tgz", Path(tmp) / "code"
                    get_storage().get_file(bundle, tgz)
                    code.mkdir()
                    safe_extract(tgz, code)
                    self.p.put_dir(code, f"runs/{rid}/code")
                data = Path(tmp) / "train.jsonl"
                with data.open("wb") as f:
                    for line in get_storage().iter_lines(ds.r2_key):
                        f.write(line)
                specf = Path(tmp) / "spec.json"
                specf.write_text(json.dumps(spec, indent=2))
                self.p.put_file(data, f"runs/{rid}/train.jsonl")
                self.p.put_file(specf, f"runs/{rid}/spec.json")

            with SessionLocal() as db:
                run = db.get(Run, rid)
                if run.status == RunStatus.cancelled:
                    return RunStatus.cancelled
                module = "forge_trainer.grpo" if kind == RunKind.grpo else "forge_trainer.sft"
                pid = self.p.start(module, ["--config", f"runs/{rid}/spec.json"], f"runs/{rid}/train.log")
                run.gpu_pid = pid  # so a stop reaches the GPU even if this worker dies
                db.commit()
                log(db, run, f"training started (pid {pid}, {ds.row_count:,} examples of {ds.name})")
                transition(db, run, RunStatus.running)

            return self._watch(rid, pid, out_rel, "reward" if kind == RunKind.grpo else "loss")
        except (RunFailed, ProviderError, OSError) as e:
            return self._fail(rid, pid, str(e))
        except Exception as e:  # noqa: BLE001 - a worker bug must fail the run, not leave it 'running'
            return self._fail(rid, pid, f"worker error: {e.__class__.__name__}: {e}")
        finally:
            self._cleanup(rid, out_rel)
            if pid is not None:
                self._forget_pid_if_gone(rid, pid)

    def _watch(self, rid: uuid.UUID, pid: int, out_rel: str, key: str = "loss") -> RunStatus:
        started = time.monotonic()
        seen_lines, seen_ckpts, total = 0, set(), None
        loss_at: dict[int, float] = {}  # step -> loss (or reward), so each checkpoint gets its own step's value
        hiccups = 0
        while True:
            try:
                alive = self.p.is_alive(pid)
                lines = self.p.read_lines(f"{out_rel}/metrics.jsonl", seen_lines)
            except ProviderError as e:  # a dropped SSH connection is not the end of training
                hiccups += 1
                if hiccups >= 12:
                    raise RunFailed(f"lost contact with the GPU machine: {e}") from e
                with SessionLocal() as db:
                    log(db, db.get(Run, rid), f"can't reach the GPU machine ({hiccups}/12), retrying", "warning")
                self.sleep(self.s.poll_seconds)
                continue
            hiccups = 0
            rows = []
            for x in lines:
                try:
                    rows.append(json.loads(x))
                except json.JSONDecodeError:
                    break  # a line still being written; read it next time
            lines = lines[: len(rows)]
            seen_lines += len(rows)
            ckpts = {
                int(m.group(1))
                for n in self.p.list_dir(f"{out_rel}/trainer_state")
                if (m := re.fullmatch(r"checkpoint-(\d+)", n))
            }
            hours = (time.monotonic() - started) / 3600
            with SessionLocal() as db:
                run = db.get(Run, rid)
                for row in rows:
                    if key in row:
                        loss_at[int(row.get("step", 0))] = row[key]
                        log(db, run, _fmt_metrics(row))
                    elif "train_runtime" in row:
                        log(db, run, f"training loop finished in {row['train_runtime'] / 60:.1f} min")
                if total is None:
                    tail = self.p.read_lines(f"runs/{rid}/train.log", 0)[-3:]
                    found = re.findall(r"\d+/(\d+) \[", " ".join(tail))
                    if found:
                        total = int(found[-1])
                        log(db, run, f"{total} optimizer steps to go")
                newest = max(loss_at, default=-1)
                # Wait until the loss for a checkpoint's step has been logged (or training ended).
                for step in sorted(c for c in ckpts - seen_ckpts if c <= newest or not alive):
                    loss = loss_at.get(step) or (
                        loss_at[max(k for k in loss_at if k <= step)] if any(k <= step for k in loss_at) else None
                    )
                    db.add(
                        Checkpoint(
                            run_id=rid,
                            step=step,
                            r2_prefix=f"gpu:{self.p.workdir}/{out_rel}/trainer_state/checkpoint-{step}",
                            metrics={key: loss} if loss is not None else {},
                        )
                    )
                    db.commit()
                    seen_ckpts.add(step)
                    log(
                        db,
                        run,
                        f"checkpoint saved at step {step}" + (f" ({key} {loss:.3f})" if loss is not None else ""),
                    )
                if self.s.hourly_usd:
                    run.cost_estimate_usd = round(hours * self.s.hourly_usd, 4)
                    db.commit()

                if run.status == RunStatus.cancelled:
                    self.p.kill(pid)
                    log(db, run, "stopped the training process after cancel")
                    return RunStatus.cancelled
                if hours * 60 > self.s.max_runtime_min:
                    self.p.kill(pid)
                    raise RunFailed(f"stopped: ran longer than the {self.s.max_runtime_min} min limit")
                if self.s.hourly_usd and hours * self.s.hourly_usd > self.s.max_cost_usd:
                    self.p.kill(pid)
                    raise RunFailed(f"stopped: cost estimate passed the ${self.s.max_cost_usd} limit")
            if not alive:
                return self._finish(rid, out_rel)
            self.sleep(self.s.poll_seconds)

    def _finish(self, rid: uuid.UUID, out_rel: str) -> RunStatus:
        summary = self.p.read_text(f"{out_rel}/summary.json")
        try:
            info = json.loads(summary) if summary else None
        except json.JSONDecodeError:
            info = None
        if info is None:
            tail = self.p.read_lines(f"runs/{rid}/train.log", 0)[-15:]
            err = next((ln for ln in reversed(tail) if "Error" in ln or "error" in ln), tail[-1] if tail else "")
            with SessionLocal() as db:
                run = db.get(Run, rid)
                for ln in tail:
                    log(db, run, ln[:500], "error")
            raise RunFailed(f"training exited without finishing: {err.strip()[:300]}")
        prefix = f"runs/{rid}/adapter"
        storage = get_storage()
        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp) / "adapter"
            self.p.fetch_dir(f"{out_rel}/adapter", local)
            for f in sorted(local.rglob("*")):
                if f.is_file():
                    storage.put_file(f"{prefix}/{f.relative_to(local)}", f)
            for name, text in (
                ("summary.json", summary),
                ("metrics.jsonl", self.p.read_text(f"{out_rel}/metrics.jsonl")),
            ):
                if text:
                    f = Path(tmp) / name
                    f.write_text(text)
                    storage.put_file(f"runs/{rid}/{name}", f)
        with SessionLocal() as db:
            run = db.get(Run, rid)
            metrics = {
                k: info[k]
                for k in ("first_loss", "last_loss", "first_reward", "last_reward", "runtime_min", "peak_gpu_mem_gb")
                if info.get(k) is not None
            }
            ck = db.scalar(select(Checkpoint).where(Checkpoint.run_id == rid, Checkpoint.step == info["steps"]))
            if ck is None:
                ck = Checkpoint(run_id=rid, step=info["steps"], r2_prefix=prefix, metrics=metrics)
                db.add(ck)
            else:
                ck.r2_prefix, ck.metrics = prefix, metrics
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
            log(
                db,
                run,
                f"adapter saved to storage at {prefix} ({_progress(info)}, {info.get('runtime_min')} min)",
            )
            transition(db, run, RunStatus.succeeded)
            self._queue_followup_eval(db, run, ck)
        return RunStatus.succeeded

    @staticmethod
    def _queue_followup_eval(db, run: Run, ck: Checkpoint) -> None:
        """A training run started with an eval set gets an eval run on its final checkpoint."""
        ev = run.spec.get("eval")
        if not ev:
            return
        spec = {**ev, "checkpoint_id": str(ck.id), "model": run.spec.get("model"), "source_run": str(run.id)}
        follow = Run(project_id=run.project_id, kind=RunKind.eval, spec=spec)
        db.add(follow)
        db.flush()
        db.add(RunEvent(run_id=follow.id, message=f"eval run queued for checkpoint {ck.step} of run {str(run.id)[:8]}"))
        db.commit()
        log(db, run, f"queued eval run {str(follow.id)[:8]} on the final checkpoint")

    def _fail(self, rid: uuid.UUID, pid: int | None, msg: str) -> RunStatus:
        if pid is not None:
            try:
                self.p.kill(pid)
            except ProviderError:
                pass
        with SessionLocal() as db:
            run = db.get(Run, rid)
            if run.status in (RunStatus.provisioning, RunStatus.running):
                transition(db, run, RunStatus.failed, msg)
            return run.status

    def _forget_pid_if_gone(self, rid: uuid.UUID, pid: int) -> None:
        """Keep gpu_pid while the process may still run (the reaper finishes the job), clear it once gone."""
        try:
            gone = not self.p.is_alive(pid)
        except ProviderError:
            return
        if gone:
            with SessionLocal() as db:
                run = db.get(Run, rid)
                run.gpu_pid = None
                db.commit()

    def resume(self, rid: uuid.UUID) -> RunStatus:
        """Re-attach to a training run a previous worker started (it crashed or was restarted)."""
        with SessionLocal() as db:
            run = db.get(Run, rid)
            pid, kind = run.gpu_pid, run.kind
            log(db, run, "worker restarted: watching this run again")
        out_rel = f"outputs/run-{rid}"
        try:
            return self._watch(rid, pid, out_rel, "reward" if kind == RunKind.grpo else "loss")
        except (RunFailed, ProviderError, OSError) as e:
            return self._fail(rid, pid, str(e))
        except Exception as e:  # noqa: BLE001
            return self._fail(rid, pid, f"worker error: {e.__class__.__name__}: {e}")
        finally:
            self._cleanup(rid, out_rel)
            self._forget_pid_if_gone(rid, pid)

    def _cleanup(self, rid: uuid.UUID, out_rel: str) -> None:
        """Free the machine's small disk: drop resume checkpoints and the copied dataset."""
        for path in (f"{out_rel}/trainer_state", f"runs/{rid}/train.jsonl"):
            try:
                self.p.remove(path)
            except ProviderError:
                pass


TRAINING = (RunKind.sft, RunKind.grpo, RunKind.distill)


def orphaned_runs() -> list[uuid.UUID]:
    """Training runs marked running with a GPU process: a previous worker was watching them."""
    with SessionLocal() as db:
        return list(
            db.scalars(
                select(Run.id).where(Run.status == RunStatus.running, Run.gpu_pid.is_not(None), Run.kind.in_(TRAINING))
            )
        )


def reap(provider: Provider) -> list[uuid.UUID]:
    """Stop GPU processes of runs that are already over (cancelled from the console, failed, ...).
    Returns the runs whose process was stopped."""
    stopped = []
    with SessionLocal() as db:
        rows = db.scalars(
            select(Run).where(
                Run.gpu_pid.is_not(None), Run.status.in_([RunStatus.cancelled, RunStatus.failed, RunStatus.succeeded])
            )
        ).all()
        for run in rows:
            try:
                gone = provider.kill_if(run.gpu_pid, str(run.id))
            except ProviderError:
                continue  # try again on the next pass
            if gone:
                log(db, run, f"stopped the {run.kind.value} process on the GPU (pid {run.gpu_pid})")
                run.gpu_pid = None
                db.commit()
                stopped.append(run.id)
    return stopped


JOB_SERVER = re.compile(r"^(\d+) .*forge_trainer\.serve .*--adapter runs/([0-9a-f-]{36})/")


def reap_job_servers(provider: Provider) -> list[uuid.UUID]:
    """Stop eval/probe model servers left on the GPU by a worker that died mid-job (their run is already over)."""
    sh = getattr(provider, "sh", None)
    if sh is None:
        return []
    out = sh("pgrep -af '^/venv/main/bin/python -m forge_trainer.serve ' || true", check=False)
    text = out if isinstance(out, str) else getattr(out, "stdout", "") or ""
    stopped = []
    with SessionLocal() as db:
        for line in text.splitlines():
            m = JOB_SERVER.match(line.strip())
            if not m:
                continue
            pid, rid = int(m.group(1)), uuid.UUID(m.group(2))
            run = db.get(Run, rid)
            if run is None or run.status in (RunStatus.cancelled, RunStatus.failed, RunStatus.succeeded):
                if provider.kill_if(pid, str(rid)):
                    stopped.append(rid)
                    if run is not None:
                        log(db, run, f"stopped its leftover model server on the GPU (pid {pid})")
                        db.commit()
    return stopped
