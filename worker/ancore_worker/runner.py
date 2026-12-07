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

from ancore_api.db import SessionLocal
from ancore_api.models import Checkpoint, Dataset, DatasetStatus, Run, RunEvent, RunKind, RunStatus, User
from ancore_api.services import log, transition
from ancore_api.settings import REPO_ROOT, get_settings
from ancore_api.storage import get_storage

from .provider import Provider, ProviderError
from .settings import WorkerSettings

TRAINER_DIR = REPO_ROOT / "trainer"
SUPPORTED = {
    RunKind.sft,
    RunKind.grpo,
    RunKind.eval,
    RunKind.promote,
    RunKind.grade,
    RunKind.distill,
    RunKind.judge,
    RunKind.pipeline,
    RunKind.opsd,
    RunKind.decision,
    RunKind.hf_deploy,
}
SDK_DIR = REPO_ROOT / "sdk" / "ancore_sdk"


class RunFailed(Exception):
    pass


@lru_cache
def trainer_spec_fields() -> dict[str, frozenset[str]]:
    """The trainer's own spec fields (spec.py is standard-library only, so it imports anywhere)."""
    name = "_ancore_trainer_spec"
    spec = importlib.util.spec_from_file_location(name, TRAINER_DIR / "ancore_trainer" / "spec.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses look their module up here
    spec.loader.exec_module(mod)
    return {
        "sft": frozenset(f.name for f in fields(mod.SFTSpec)),
        "grpo": frozenset(f.name for f in fields(mod.GRPOSpec)),
        "opsd": frozenset(f.name for f in fields(mod.OPSDSpec)),
        "decision": frozenset(f.name for f in fields(mod.DecisionSpec)),
    }


def run_compute(run: Run) -> str | None:
    """The GPU machine a run belongs to (None = the default machine in .env)."""
    return (run.spec or {}).get("compute") or None


def claim_next(compute: str | None = None, pinned_only: bool = False, no_gpu_only: bool = False) -> uuid.UUID | None:
    """Atomically take the oldest queued run this worker's machine may run: one pinned to it, or one that names no
    machine (any machine in the pool takes those; pinned_only skips them). SKIP LOCKED lets several workers
    (one per GPU machine) share one queue."""
    name = compute or "default"

    with SessionLocal() as db:
        from ancore_api.models import GpuRental, Project
        from ancore_api.rentals import private_targets

        # a workspace with a default rented GPU runs there what names no GPU; a rented GPU runs only its workspace's
        private = private_targets(db)
        # workspace -> its default rented GPU (ready): runs that name no GPU go there
        rented = {
            r.org_id: r.target_name
            for r in db.scalars(select(GpuRental).where(GpuRental.status == "ready", GpuRental.is_default.is_(True)))
        }
        my_org = private.get(name)
        orgs: dict = {}

        def org_of(r: Run):
            if r.project_id not in orgs:
                p = db.get(Project, r.project_id)
                orgs[r.project_id] = p.org_id if p is not None else None
            return orgs[r.project_id]

        def mine(r: Run) -> bool:
            if no_gpu_only:
                from .gpumem import NO_GPU

                if r.kind not in NO_GPU:
                    return False
            rc = run_compute(r)
            if rc is not None:
                return rc == compute
            shared = bool((r.spec or {}).get("shared_gpu"))  # asked for the shared GPU
            if my_org is not None:  # this is a rented GPU: its workspace's runs that name no GPU, if it's the default
                return not shared and rented.get(org_of(r)) == name
            if not shared and org_of(r) in rented:  # that workspace's default GPU takes it
                return False
            return not pinned_only and name not in ((r.spec or {}).get("avoid") or [])

        rows = db.scalars(
            select(Run)
            .where(Run.status == RunStatus.queued)
            .order_by(Run.created_at)
            .limit(50)
            .with_for_update(skip_locked=True)
        ).all()
        run = next((r for r in rows if mine(r)), None)
        if run is None:
            return None
        if compute and run_compute(run) is None:  # an unpinned run lands here: remember where it runs
            run.spec = {**run.spec, "compute": compute, "auto_compute": True}
        if run.kind not in SUPPORTED:
            transition(db, run, RunStatus.failed, f"the worker can't run {run.kind.value} runs yet")
            return None
        budget = get_settings().monthly_budget_usd
        if budget and run.kind not in (RunKind.grade, RunKind.judge, RunKind.pipeline):
            from ancore_api.models import Project
            from ancore_api.routers.org import month_spend

            spent = month_spend(db, db.get(Project, run.project_id).org_id)
            if spent >= budget:
                transition(db, run, RunStatus.failed, f"monthly budget reached (${spent:.2f} of ${budget:.2f})")
                return None
        from ancore_api.credits import can_start

        ok, reason = can_start(db, db.get(User, run.user_id), run.kind) if run.user_id else (True, "")
        if not ok:
            transition(db, run, RunStatus.failed, reason)
            return None
        transition(db, run, RunStatus.provisioning)
        return run.id


# Keys the platform uses itself; never passed to the trainer.
PLATFORM_KEYS = {
    "dataset",
    "datasets",
    "mixture",
    "eval_dataset",
    "output_dir",
    "eval",
    "bundle",
    "project_dir",
    "teacher",
    "distilled_from",
    "from_checkpoint",
    "from_hf",
    "secrets",
    "workflow_id",
    "eval_checkpoints",
    "continued_from",
    "tags",
    "collection",
}


def mixture_rows(project_id: uuid.UUID, spec: dict, seed: int = 42) -> tuple[list[bytes], str]:
    """The training rows: one dataset, or spec["datasets"] mixed.

    datasets: [{name, weight?, num_tasks?}]; mixture "configured" (default) takes num_tasks rows from each
    (cycling a short dataset), "proportional" splits spec.mixture_total (or the sum of sizes) by weight.
    shuffle: false keeps the given order: dataset by dataset, a curriculum."""
    import random

    parts = spec.get("datasets") or [{"name": spec.get("dataset")}]
    loaded = []
    with SessionLocal() as db:
        for p in parts:
            ds = db.scalar(select(Dataset).where(Dataset.project_id == project_id, Dataset.name == p.get("name")))
            if ds is None or ds.status != DatasetStatus.ready:
                raise RunFailed(f"dataset '{p.get('name')}' is missing or not ready")
            loaded.append((p, list(get_storage().iter_lines(ds.r2_key))))
    if len(loaded) == 1 and not parts[0].get("num_tasks"):
        return loaded[0][1], f"{len(loaded[0][1]):,} examples of {parts[0]['name']}"
    mode = spec.get("mixture", "configured")
    total = spec.get("mixture_total") or sum(len(r) for _, r in loaded)
    wsum = sum(float(p.get("weight", 1)) for p, _ in loaded)
    rows: list[bytes] = []
    desc = []
    for p, r in loaded:
        if mode == "proportional":
            n = round(total * float(p.get("weight", 1)) / wsum)
        else:
            n = int(p.get("num_tasks") or len(r))
        take = [r[i % len(r)] for i in range(n)] if r else []  # a short dataset restarts from the top
        rows.extend(line if line.endswith(b"\n") else line + b"\n" for line in take)
        desc.append(f"{n:,} of {p['name']}")
    if spec.get("shuffle", True):
        random.Random(seed).shuffle(rows)
    return rows, "mixture: " + ", ".join(desc)


def build_spec(platform_spec: dict, run_id: uuid.UUID, allowed: set[str]) -> tuple[dict, list[str]]:
    """Platform spec -> the trainer's spec. Returns (spec, warnings about dropped keys)."""
    out, dropped = {}, []
    for k, v in platform_spec.items():
        if k in PLATFORM_KEYS:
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
    def __init__(self, provider: Provider, settings: WorkerSettings, sleep=time.sleep, name: str = "default"):
        self.p = provider
        self.s = settings
        self.sleep = sleep
        self.name = name  # this machine in the pool ("default" or a compute target)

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
        if kind == RunKind.judge:
            from .gradejob import execute_judge

            return execute_judge(run_id)
        if kind == RunKind.pipeline:
            from .pipelinejob import execute_pipeline

            return execute_pipeline(run_id)
        if kind == RunKind.promote:
            from .promote import PromoteJob

            return PromoteJob(self.p, self.s, TRAINER_DIR, self.sleep).execute(run_id)
        if kind == RunKind.hf_deploy:
            from .hfjob import execute_hf_deploy

            return execute_hf_deploy(run_id)
        return self._train(run_id)

    def _train(self, run_id: uuid.UUID) -> RunStatus:
        pid = None
        rid = run_id
        out_rel = f"outputs/run-{rid}"
        try:
            with SessionLocal() as db:
                run = db.get(Run, rid)
                kind = run.kind
                fields_for = {RunKind.grpo: "grpo", RunKind.opsd: "opsd", RunKind.decision: "decision"}.get(kind, "sft")
                spec, warnings = build_spec(run.spec, rid, trainer_spec_fields()[fields_for])
                bundle = run.spec.get("bundle")
                if kind == RunKind.grpo and not (bundle and get_storage().exists(bundle)):
                    raise RunFailed("GRPO needs your code bundle (env and grader); run ancore train run again")
                project_id, pspec = run.project_id, dict(run.spec)
                init_prefix = None
                if pspec.get("from_checkpoint"):
                    ck = db.get(Checkpoint, uuid.UUID(str(pspec["from_checkpoint"])))
                    if ck is None or not ck.r2_prefix.startswith("runs/"):
                        raise RunFailed("from_checkpoint must be a stored checkpoint (a finished run's)")
                    src_model = db.get(Run, ck.run_id).spec.get("model")
                    if src_model != pspec.get("model"):
                        raise RunFailed(
                            f"from_checkpoint was trained on {src_model}, this run uses {pspec.get('model')}"
                        )
                    init_prefix = ck.r2_prefix
                    spec["init_adapter"] = f"runs/{rid}/init_adapter"
                elif pspec.get("from_hf"):
                    spec["init_adapter"] = f"hf:{pspec['from_hf']}"
                for w in warnings:
                    log(db, run, w, "warning")
                log(db, run, f"preparing the GPU machine ({self.p.workdir})")
            rows, what = mixture_rows(project_id, pspec, int(pspec.get("seed", 42)))
            secrets = {}
            if pspec.get("secrets"):
                from .evaljob import EvalFailed, secret_env

                try:
                    secrets = secret_env(project_id, list(pspec["secrets"]))
                except EvalFailed as e:
                    raise RunFailed(str(e)) from e
                spec["secrets_file"] = f"runs/{rid}/secrets.json"

            self.p.prepare(TRAINER_DIR)
            self.p.put_dir(SDK_DIR, "ancore_sdk")  # graders import ancore_sdk on the machine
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
                    for line in rows:
                        f.write(line)
                if init_prefix:
                    from .evaljob import EvalJob

                    EvalJob(self.p, self.s, TRAINER_DIR)._download_prefix(init_prefix, Path(tmp) / "init")
                    self.p.put_dir(Path(tmp) / "init", f"runs/{rid}/init_adapter")
                if secrets:
                    sf = Path(tmp) / "secrets.json"
                    sf.write_text(json.dumps(secrets))
                    sf.chmod(0o600)
                    self.p.put_file(sf, f"runs/{rid}/secrets.json")
                specf = Path(tmp) / "spec.json"
                specf.write_text(json.dumps(spec, indent=2))
                self.p.put_file(data, f"runs/{rid}/train.jsonl")
                self.p.put_file(specf, f"runs/{rid}/spec.json")

            with SessionLocal() as db:
                run = db.get(Run, rid)
                if run.status == RunStatus.cancelled:
                    return RunStatus.cancelled
                module = {
                    RunKind.grpo: "ancore_trainer.grpo",
                    RunKind.opsd: "ancore_trainer.opsd",
                    RunKind.decision: "ancore_trainer.decision",
                }.get(kind, "ancore_trainer.sft")
                pid = self.p.start(module, ["--config", f"runs/{rid}/spec.json"], f"runs/{rid}/train.log")
                run.gpu_pid = pid  # so a stop reaches the GPU even if this worker dies
                db.commit()
                log(
                    db,
                    run,
                    f"training started (pid {pid}, {what})"
                    + (
                        f", warm start from {pspec.get('from_checkpoint') or pspec.get('from_hf')}"
                        if spec.get("init_adapter")
                        else ""
                    ),
                )
                transition(db, run, RunStatus.running)

            return self._watch(rid, pid, out_rel, "reward" if kind == RunKind.grpo else "loss")
        except (RunFailed, ProviderError, OSError) as e:
            # the GPU machine or the connection to it, not the person's training: refunded (see credits.settle)
            platform = not isinstance(e, RunFailed) or isinstance(e.__cause__, ProviderError)
            return self._fail(rid, pid, str(e), platform=platform)
        except Exception as e:  # noqa: BLE001 - a worker bug must fail the run, not leave it 'running'
            return self._fail(rid, pid, f"worker error: {e.__class__.__name__}: {e}", platform=True)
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
                    elif "eval_loss" in row:
                        log(db, run, f"step {row.get('step')}  held-out loss {row['eval_loss']:.3f}")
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
                if run.status == RunStatus.cancelled:
                    self.p.kill(pid)
                    log(db, run, "stopped the training process after cancel")
                    return RunStatus.cancelled
                if self.s.hourly_usd:
                    run.cost_estimate_usd = round(hours * self.s.hourly_usd, 4)
                    from ancore_api.credits import meter_training

                    meter_training(db, run)
                    db.commit()
                from ancore_api.credits import over_budget

                if over_budget(db, run):
                    self.p.kill(pid)
                    raise RunFailed("stopped: out of credit (buy more and continue the run)")
                if hours * 60 > self.s.max_runtime_min:
                    self.p.kill(pid)
                    raise RunFailed(f"stopped: ran longer than the {self.s.max_runtime_min} min limit")
                if self.s.hourly_usd and hours * self.s.hourly_usd > self.s.max_cost_usd:
                    self.p.kill(pid)
                    raise RunFailed(f"stopped: cost estimate passed the ${self.s.max_cost_usd} limit")
            if not alive:
                return self._finish(rid, out_rel)
            polls = getattr(self, "_polls", 0) + 1
            self._polls = polls
            if polls % 6 == 0:  # about every minute: TensorBoard files go to storage while training runs
                self._sync_tensorboard(rid, out_rel)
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
        if info.get("eval_only"):  # an OPSD eval: numbers, no adapter
            with SessionLocal() as db:
                run = db.get(Run, rid)
                run.result = {k: v for k, v in info.items() if k not in ("eval_only", "model")}
                db.commit()
                log(db, run, "result: " + ", ".join(f"{k} {v}" for k, v in run.result.items()))
                transition(db, run, RunStatus.succeeded)
            return RunStatus.succeeded
        prefix = f"runs/{rid}/adapter"
        storage = get_storage()
        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp) / "adapter"
            self.p.fetch_dir(f"{out_rel}/adapter", local)
            for f in sorted(local.rglob("*")):
                if f.is_file():
                    storage.put_file(f"{prefix}/{f.relative_to(local)}", f)
            tb = Path(tmp) / "tb"
            try:
                if self.p.list_dir(f"{out_rel}/tb"):
                    self.p.fetch_dir(f"{out_rel}/tb", tb)
                    for f in sorted(tb.rglob("*")):
                        if f.is_file():
                            storage.put_file(f"runs/{rid}/tensorboard/{f.relative_to(tb)}", f)
            except ProviderError:
                pass
            kept = self._store_step_checkpoints(rid, out_rel, Path(tmp))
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
            if run.spec.get("eval") and run.spec.get("eval_checkpoints", True):
                for step_ck in db.scalars(
                    select(Checkpoint).where(
                        Checkpoint.run_id == rid, Checkpoint.step.in_(kept), Checkpoint.id != ck.id
                    )
                ):
                    self._queue_followup_eval(db, run, step_ck)
        return RunStatus.succeeded

    def _sync_tensorboard(self, rid: uuid.UUID, out_rel: str) -> None:
        try:
            if not self.p.list_dir(f"{out_rel}/tb"):
                return
            with tempfile.TemporaryDirectory() as tmp:
                tb = Path(tmp) / "tb"
                self.p.fetch_dir(f"{out_rel}/tb", tb)
                for f in sorted(tb.rglob("*")):
                    if f.is_file():
                        get_storage().put_file(f"runs/{rid}/tensorboard/{f.relative_to(tb)}", f)
        except (ProviderError, OSError):
            pass  # next time

    def _store_step_checkpoints(self, rid: uuid.UUID, out_rel: str, tmp: Path) -> list[int]:
        """With keep_checkpoints > 1, store the adapters of the kept step checkpoints too (so each can be
        evaluated, promoted or used for a warm start). Returns their steps."""
        try:
            names = self.p.list_dir(f"{out_rel}/trainer_state")
        except ProviderError:
            return []
        steps = sorted(int(m.group(1)) for n in names if (m := re.fullmatch(r"checkpoint-(\d+)", n)))
        with SessionLocal() as db:
            if int(db.get(Run, rid).spec.get("keep_checkpoints", 1)) <= 1:
                return []
        stored = []
        storage = get_storage()
        for step in steps:
            local = tmp / f"ck-{step}"
            try:
                self.p.fetch_dir(f"{out_rel}/trainer_state/checkpoint-{step}", local)
            except ProviderError:
                continue
            prefix = f"runs/{rid}/checkpoints/step-{step}"
            for name in ("adapter_config.json", "adapter_model.safetensors"):
                if (local / name).exists():
                    storage.put_file(f"{prefix}/{name}", local / name)
            if not (local / "adapter_model.safetensors").exists():
                continue
            with SessionLocal() as db:
                c = db.scalar(select(Checkpoint).where(Checkpoint.run_id == rid, Checkpoint.step == step))
                if c is None:
                    db.add(Checkpoint(run_id=rid, step=step, r2_prefix=prefix, metrics={}))
                else:
                    c.r2_prefix = prefix
                db.commit()
            stored.append(step)
        return stored

    @staticmethod
    def _queue_followup_eval(db, run: Run, ck: Checkpoint) -> None:
        """A training run started with an eval set gets an eval run on its final checkpoint."""
        ev = run.spec.get("eval")
        if not ev:
            return
        spec = {**ev, "checkpoint_id": str(ck.id), "model": run.spec.get("model"), "source_run": str(run.id)}
        if run.spec.get("compute"):
            spec["compute"] = run.spec["compute"]  # evaluate on the machine that trained it
        follow = Run(project_id=run.project_id, kind=RunKind.eval, spec=spec, user_id=run.user_id)
        db.add(follow)
        db.flush()
        db.add(RunEvent(run_id=follow.id, message=f"eval run queued for checkpoint {ck.step} of run {str(run.id)[:8]}"))
        db.commit()
        log(db, run, f"queued eval run {str(follow.id)[:8]} on the final checkpoint")

    def _fail(self, rid: uuid.UUID, pid: int | None, msg: str, platform: bool = False) -> RunStatus:
        if pid is not None:
            try:
                self.p.kill(pid)
            except ProviderError:
                pass
        with SessionLocal() as db:
            run = db.get(Run, rid)
            if run.status in (RunStatus.provisioning, RunStatus.running):
                if platform and pid is None and self._move(db, run, msg):
                    return RunStatus.queued
                if platform:
                    run.result = {**(run.result or {}), "platform_failure": True}
                transition(db, run, RunStatus.failed, msg)
            return run.status

    def _move(self, db, run: Run, msg: str) -> bool:
        """Training never started because this machine failed: queue the run again for another machine."""
        from .pool import MAX_MOVES

        spec = dict(run.spec or {})
        if (spec.get("compute") and not spec.get("auto_compute")) or int(spec.get("moves") or 0) >= MAX_MOVES:
            return False  # pinned to this machine, or it already moved enough
        spec.pop("compute", None)
        spec.pop("auto_compute", None)
        spec["avoid"] = sorted({*(spec.get("avoid") or []), self.name})
        spec["moves"] = int(spec.get("moves") or 0) + 1
        run.spec = spec
        run.gpu_pid = None
        log(
            db,
            run,
            f"machine {self.name} failed before training started ({msg[:200]}); queued for another machine",
            "warning",
        )
        transition(db, run, RunStatus.queued)
        return True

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
        for path in (
            f"{out_rel}/trainer_state",
            f"runs/{rid}/train.jsonl",
            f"runs/{rid}/secrets.json",
            f"runs/{rid}/init_adapter",
        ):
            try:
                self.p.remove(path)
            except ProviderError:
                pass


TRAINING = (RunKind.sft, RunKind.grpo, RunKind.distill, RunKind.opsd, RunKind.decision)


def orphaned_runs(compute: str | None = None) -> list[uuid.UUID]:
    """Training runs marked running with a GPU process on this machine: a previous worker was watching them."""
    with SessionLocal() as db:
        rows = db.scalars(
            select(Run).where(Run.status == RunStatus.running, Run.gpu_pid.is_not(None), Run.kind.in_(TRAINING))
        ).all()
        return [r.id for r in rows if run_compute(r) == compute]


def reap(provider: Provider, compute: str | None = None) -> list[uuid.UUID]:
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
            if run_compute(run) != compute:
                continue  # another machine's worker handles it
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


JOB_SERVER = re.compile(r"^(\d+) .*ancore_trainer\.serve .*--adapter runs/([0-9a-f-]{36})/")


def reap_job_servers(provider: Provider) -> list[uuid.UUID]:
    """Stop eval/probe model servers left on the GPU by a worker that died mid-job (their run is already over)."""
    sh = getattr(provider, "sh", None)
    if sh is None:
        return []
    out = sh("pgrep -af '^/venv/main/bin/python -m ancore_trainer.serve ' || true", check=False)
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
