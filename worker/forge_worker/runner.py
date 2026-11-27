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
SUPPORTED = {RunKind.sft, RunKind.eval}


class RunFailed(Exception):
    pass


@lru_cache
def trainer_spec_fields() -> frozenset[str]:
    """The trainer's own spec fields (spec.py is standard-library only, so it imports anywhere)."""
    name = "_forge_trainer_spec"
    spec = importlib.util.spec_from_file_location(name, TRAINER_DIR / "forge_trainer" / "spec.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses look their module up here
    spec.loader.exec_module(mod)
    return frozenset(f.name for f in fields(mod.SFTSpec))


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
        if k in ("dataset", "eval_dataset", "output_dir", "eval"):
            continue
        (out.__setitem__(k, v) if k in allowed else dropped.append(k))
    out["dataset"] = f"runs/{run_id}/train.jsonl"
    out["output_dir"] = f"outputs/run-{run_id}"
    warnings = [f"ignored spec keys the trainer doesn't know: {', '.join(sorted(dropped))}"] if dropped else []
    if "eval_dataset" in platform_spec and "eval" not in platform_spec:
        warnings.append("eval_dataset was given without --agent/--env/--grader, so no eval will run afterwards")
    return out, warnings


def _fmt_metrics(row: dict) -> str:
    parts = [f"step {row.get('step')}"]
    for k, f in (("loss", "{:.3f}"), ("grad_norm", "{:.2f}"), ("learning_rate", "{:.1e}")):
        if isinstance(row.get(k), int | float):
            parts.append(f"{k.replace('learning_rate', 'lr')} " + f.format(row[k]))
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
        return self._train(run_id)

    def _train(self, run_id: uuid.UUID) -> RunStatus:
        pid = None
        rid = run_id
        out_rel = f"outputs/run-{rid}"
        try:
            with SessionLocal() as db:
                run = db.get(Run, rid)
                spec, warnings = build_spec(run.spec, rid, trainer_spec_fields())
                ds = db.scalar(
                    select(Dataset).where(Dataset.project_id == run.project_id, Dataset.name == run.spec.get("dataset"))
                )
                if ds is None or ds.status != DatasetStatus.ready:
                    raise RunFailed(f"dataset '{run.spec.get('dataset')}' is missing or not ready")
                for w in warnings:
                    log(db, run, w, "warning")
                log(db, run, f"preparing the GPU machine ({self.p.workdir})")

            self.p.prepare(TRAINER_DIR)
            with tempfile.TemporaryDirectory() as tmp:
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
                pid = self.p.start("forge_trainer.sft", ["--config", f"runs/{rid}/spec.json"], f"runs/{rid}/train.log")
                log(db, run, f"training started (pid {pid}, {ds.row_count:,} examples of {ds.name})")
                transition(db, run, RunStatus.running)

            return self._watch(rid, pid, out_rel)
        except (RunFailed, ProviderError, OSError) as e:
            return self._fail(rid, pid, str(e))
        finally:
            self._cleanup(rid, out_rel)

    def _watch(self, rid: uuid.UUID, pid: int, out_rel: str) -> RunStatus:
        started = time.monotonic()
        seen_lines, seen_ckpts, total = 0, set(), None
        loss_at: dict[int, float] = {}  # step -> loss, so each checkpoint gets its own step's loss
        while True:
            alive = self.p.is_alive(pid)
            rows = [json.loads(x) for x in self.p.read_lines(f"{out_rel}/metrics.jsonl", seen_lines)]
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
                    if "loss" in row:
                        loss_at[int(row.get("step", 0))] = row["loss"]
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
                            metrics={"loss": loss} if loss is not None else {},
                        )
                    )
                    db.commit()
                    seen_ckpts.add(step)
                    log(db, run, f"checkpoint saved at step {step}" + (f" (loss {loss:.3f})" if loss else ""))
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
        if summary is None:
            tail = self.p.read_lines(f"runs/{rid}/train.log", 0)[-15:]
            err = next((ln for ln in reversed(tail) if "Error" in ln or "error" in ln), tail[-1] if tail else "")
            with SessionLocal() as db:
                run = db.get(Run, rid)
                for ln in tail:
                    log(db, run, ln[:500], "error")
            raise RunFailed(f"training exited without finishing: {err.strip()[:300]}")
        info = json.loads(summary)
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
            metrics = {k: info[k] for k in ("first_loss", "last_loss", "runtime_min", "peak_gpu_mem_gb") if k in info}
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
                f"adapter saved to storage at {prefix} (loss {info.get('first_loss', 0):.2f} → "
                f"{info.get('last_loss', 0):.2f}, {info.get('runtime_min')} min)",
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

    def _cleanup(self, rid: uuid.UUID, out_rel: str) -> None:
        """Free the machine's small disk: drop resume checkpoints and the copied dataset."""
        for path in (f"{out_rel}/trainer_state", f"runs/{rid}/train.jsonl"):
            try:
                self.p.remove(path)
            except ProviderError:
                pass
