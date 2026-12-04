"""Promotion: copy a checkpoint's adapter to a stable storage path and prove it loads and answers."""

from __future__ import annotations

import json
import shlex
import tempfile
import time
import uuid
from pathlib import Path

from ancore_api.db import SessionLocal
from ancore_api.models import Checkpoint, PromotionStatus, Run, RunStatus
from ancore_api.services import log, transition
from ancore_api.storage import get_storage

from .provider import Provider, ProviderError
from .settings import WorkerSettings

PROBE_PORT = 8011
ADAPTER_FILES = (
    "adapter_config.json",
    "adapter_model.safetensors",
    "tokenizer.json",
    "tokenizer_config.json",
    "chat_template.jinja",
    "special_tokens_map.json",
    "decision.json",
)


class PromoteFailed(Exception):
    pass


def copy_prefix(src: str, dest_prefix: str | None, local: Path) -> None:
    """Fetch an adapter's files from storage into `local` (and copy them under dest_prefix if given)."""
    st = get_storage()
    local.mkdir(parents=True, exist_ok=True)
    for name in ADAPTER_FILES:
        if st.exists(f"{src}/{name}"):
            st.get_file(f"{src}/{name}", local / name)
            if dest_prefix:
                st.put_file(f"{dest_prefix}/{name}", local / name)
    if not (local / "adapter_model.safetensors").exists():
        raise PromoteFailed(f"no adapter weights at {src}")


class PromoteJob:
    def __init__(self, provider: Provider, settings: WorkerSettings, trainer_dir: Path, sleep=time.sleep):
        self.p, self.s, self.trainer_dir = provider, settings, trainer_dir

    def execute(self, rid: uuid.UUID) -> RunStatus:
        pid = None
        ck_id = None
        try:
            with SessionLocal() as db:
                run = db.get(Run, rid)
                ck_id = uuid.UUID(run.spec["checkpoint_id"])
                ck = db.get(Checkpoint, ck_id)
                src, model = ck.r2_prefix, run.spec["model"]
                transition(db, run, RunStatus.running)
            stable = f"promoted/{ck_id}"
            with tempfile.TemporaryDirectory() as tmp:
                local = Path(tmp) / "adapter"
                copy_prefix(src, stable, local)
                with SessionLocal() as db:
                    log(db, db.get(Run, rid), f"copied adapter to {stable}; test-loading it on the GPU machine")
                self.p.prepare(self.trainer_dir)
                self.p.put_dir(local, f"runs/{rid}/adapter")
            pid = self.p.start(
                "ancore_trainer.serve",
                ["--base", model, "--adapter", f"runs/{rid}/adapter", "--name", "probe", "--port", str(PROBE_PORT)],
                f"runs/{rid}/serve.log",
            )
            if not self.p.wait_http(PROBE_PORT, "/health", timeout=600):
                tail = "\n".join(self.p.read_lines(f"runs/{rid}/serve.log", 0)[-5:])
                raise PromoteFailed(f"the adapter did not load:\n{tail}")
            body = json.dumps(
                {
                    "model": "probe",
                    "messages": [{"role": "user", "content": "Say hello."}],
                    "max_tokens": 16,
                    "temperature": 0,
                }
            )
            out = self.p.sh(
                f"curl -s -m 120 -H 'Content-Type: application/json' -d {shlex.quote(body)} "
                f"localhost:{PROBE_PORT}/v1/chat/completions",
                timeout=180,
                check=False,
            )
            try:
                reply = json.loads(out)["choices"][0]["message"]["content"]
            except (ValueError, KeyError, IndexError) as e:
                raise PromoteFailed(f"sample request failed: {out[:300]}") from e
            with SessionLocal() as db:
                ck = db.get(Checkpoint, ck_id)
                ck.promotion_status, ck.promoted_prefix, ck.promoted, ck.promotion_error = (
                    PromotionStatus.available,
                    stable,
                    True,
                    None,
                )
                run = db.get(Run, rid)
                run.result = {"sample_reply": reply[:200]}
                db.commit()
                log(db, run, f"sample request answered: {reply[:120]!r}")
                log(db, run, "checkpoint is available for deployment")
                transition(db, run, RunStatus.succeeded)
            return RunStatus.succeeded
        except (PromoteFailed, ProviderError, OSError, KeyError, ValueError) as e:
            with SessionLocal() as db:
                if ck_id:
                    ck = db.get(Checkpoint, ck_id)
                    ck.promotion_status, ck.promotion_error = PromotionStatus.failed, str(e)[:2000]
                    db.commit()
                run = db.get(Run, rid)
                if run.status in (RunStatus.provisioning, RunStatus.running):
                    transition(db, run, RunStatus.failed, str(e))
                return run.status
        finally:
            if pid is not None:
                self.p.kill(pid)
            self.p.remove(f"runs/{rid}/adapter")
