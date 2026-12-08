"""Push a trained checkpoint's LoRA adapter to Hugging Face Hub (no GPU needed)."""

from __future__ import annotations

import json
import tempfile
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sqlalchemy import select

from ancore_api.db import SessionLocal
from ancore_api.models import Checkpoint, Run, RunStatus, Secret
from ancore_api.pqc import sign_manifest
from ancore_api.security import decrypt
from ancore_api.services import log, transition
from ancore_api.settings import get_settings
from ancore_api.storage import get_storage


class HfDeployFailed(Exception):
    pass


def _hf_token(project_id: uuid.UUID, secret_name: str, token_source: str = "auto") -> str:
    if token_source != "platform":
        with SessionLocal() as db:
            row = db.scalar(select(Secret).where(Secret.project_id == project_id, Secret.key == secret_name))
            if row is not None:
                token = decrypt(row.value_encrypted).strip()
                if token:
                    return token
        if token_source == "secret":
            raise HfDeployFailed(
                f"secret '{secret_name}' is not set in this project (add it with: ancore secrets put -k {secret_name})"
            )
    token = get_settings().hf_token.strip()
    if not token:
        raise HfDeployFailed(
            f"secret '{secret_name}' is not set in this project and ANCORE_HF_TOKEN is not configured"
        )
    return token


def _frontmatter(base_model: str | None) -> list[str]:
    lines = ["---"]
    if base_model:
        lines.append(f"base_model: {base_model}")
    lines.extend(["library_name: peft", "tags:", "- ancore", "- lora", "---", ""])
    return lines


def _model_card(
    repo_id: str,
    base_model: str | None,
    metrics: dict | None,
    run_id: uuid.UUID,
    step: int,
    custom_card: str | None = None,
) -> str:
    if custom_card:
        text = custom_card.strip()
        if text.startswith("---"):
            return text + "\n"
        return "\n".join(_frontmatter(base_model)) + "\n" + text + "\n"
    lines = _frontmatter(base_model)
    lines.append(f"# {repo_id}\n")
    if base_model:
        lines.append(
            f"LoRA adapter fine-tuned from `{base_model}` with Ancore (run `{str(run_id)[:8]}`, step {step}).\n"
        )
    else:
        lines.append(f"LoRA adapter trained with Ancore (run `{str(run_id)[:8]}`, step {step}).\n")
    if metrics:
        shown = [
            f"- **{k}**: {v:.4f}" if isinstance(v, float) else f"- **{k}**: {v}"
            for k, v in metrics.items()
            if k.startswith("last_") or k in ("runtime_min", "steps")
        ]
        if shown:
            lines.append("## Training metrics\n")
            lines.extend(shown)
            lines.append("")
    return "\n".join(lines)


def _default_hf_api(token: str) -> Any:
    try:
        from huggingface_hub import HfApi
    except ImportError as e:
        raise HfDeployFailed("huggingface-hub is not installed in the worker environment") from e
    return HfApi(token=token)


def execute_hf_deploy(rid: uuid.UUID, api_factory: Callable[[str], Any] | None = None) -> RunStatus:
    try:
        with SessionLocal() as db:
            run = db.get(Run, rid)
            spec = dict(run.spec)
            project_id = run.project_id
            ck_id = uuid.UUID(str(spec["checkpoint_id"]))
            ck = db.get(Checkpoint, ck_id)
            if ck is None:
                raise HfDeployFailed("checkpoint not found")
            src = ck.promoted_prefix or ck.r2_prefix
            if not src.startswith(("runs/", "promoted/")):
                raise HfDeployFailed("checkpoint is not stored in object storage")
            parent = db.get(Run, ck.run_id)
            base_model = spec.get("model") or (parent.spec.get("model") if parent else None)
            metrics = dict(ck.metrics or {})
            parent_run_id = ck.run_id
            step = ck.step
            if run.status == RunStatus.queued:
                transition(db, run, RunStatus.provisioning)
            transition(db, run, RunStatus.running)

        repo_id = str(spec["repo_id"])
        private = bool(spec.get("private", True))
        secret_name = str(spec.get("secret", "HF_TOKEN"))
        token_source = str(spec.get("token_source", "auto"))
        commit_message = str(spec.get("commit_message") or "ancore: upload LoRA adapter")
        token = _hf_token(project_id, secret_name, token_source)
        api = (api_factory or _default_hf_api)(token)

        st = get_storage()
        keys = st.list_keys(f"{src}/")
        if not keys:
            raise HfDeployFailed(f"no adapter files found at {src}")

        with SessionLocal() as db:
            log(db, db.get(Run, rid), f"downloading {len(keys)} adapter file(s) from {src}")

        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp) / "adapter"
            local.mkdir(parents=True, exist_ok=True)
            prefix_slash = f"{src.rstrip('/')}/"
            for key, _ in keys:
                rel = key[len(prefix_slash) :] if key.startswith(prefix_slash) else Path(key).name
                if not rel or rel.endswith("/"):
                    continue
                dest = local / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                st.get_file(key, dest)

            if not (local / "adapter_model.safetensors").exists() and not (local / "adapter_config.json").exists():
                raise HfDeployFailed(f"no adapter weights or config found at {src}")

            custom_card = spec.get("model_card")
            readme = local / "README.md"
            if custom_card or not readme.exists():
                readme.write_text(_model_card(repo_id, base_model, metrics, parent_run_id, step, custom_card))

            attestation: dict[str, Any] | None = None
            if get_settings().master_key or getattr(get_settings(), "pqc_signing_seed", ""):
                attestation = sign_manifest(
                    {
                        "kind": "hf_deploy",
                        "checkpoint_id": str(ck_id),
                        "run_id": str(parent_run_id),
                        "project_id": str(project_id),
                        "repo_id": repo_id,
                        "base_model": base_model,
                        "step": step,
                        "adapter_prefix": src,
                    }
                )
                (local / "ancore-attestation.json").write_text(json.dumps(attestation, indent=2) + "\n")

            with SessionLocal() as db:
                log(
                    db,
                    db.get(Run, rid),
                    f"uploading adapter to https://huggingface.co/{repo_id} ({'private' if private else 'public'})",
                )

            api.create_repo(repo_id, private=private, exist_ok=True)
            api.upload_folder(folder_path=str(local), repo_id=repo_id, commit_message=commit_message)

        url = f"https://huggingface.co/{repo_id}"
        result: dict[str, Any] = {"repo_id": repo_id, "url": url, "private": private}
        if attestation is not None:
            result["pqc_algorithm"] = attestation["algorithm"]
            result["pqc_key_id"] = attestation["key_id"]
        with SessionLocal() as db:
            run = db.get(Run, rid)
            run.result = result
            db.commit()
            log(db, run, f"deployed to {url}")
            transition(db, run, RunStatus.succeeded)
        return RunStatus.succeeded
    except Exception as e:  # noqa: BLE001
        with SessionLocal() as db:
            run = db.get(Run, rid)
            if run is not None and run.status in (RunStatus.provisioning, RunStatus.running):
                transition(db, run, RunStatus.failed, str(e)[:2000])
            return run.status if run is not None else RunStatus.failed
