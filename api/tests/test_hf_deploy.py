"""Tests for deploying custom checkpoints to Hugging Face Hub."""

from __future__ import annotations

import tempfile
import uuid
from pathlib import Path

from ancore_api import db
from ancore_api.models import Checkpoint, PromotionStatus, Run, RunKind, RunStatus
from ancore_api.storage import get_storage
from ancore_worker.hfjob import execute_hf_deploy


class FakeHfApi:
    def __init__(self, token: str):
        self.token = token
        self.created: list[tuple[str, bool, bool]] = []
        self.uploaded: list[dict] = []

    def create_repo(self, repo_id: str, private: bool = True, exist_ok: bool = True) -> None:
        self.created.append((repo_id, private, exist_ok))

    def upload_folder(self, folder_path: str, repo_id: str, commit_message: str = "") -> None:
        files = sorted(p.name for p in Path(folder_path).rglob("*") if p.is_file())
        readme = (Path(folder_path) / "README.md").read_text() if (Path(folder_path) / "README.md").exists() else ""
        self.uploaded.append({"repo_id": repo_id, "commit_message": commit_message, "files": files, "readme": readme})


def _seed_checkpoint(client, make_user, prefix: str = "runs/test/adapter") -> tuple[dict, str, uuid.UUID, uuid.UUID]:
    h = make_user()
    p = client.post("/v1/projects", json={"name": "hf-proj"}, headers=h).json()
    pid = uuid.UUID(p["id"])
    with db.SessionLocal() as s:
        run = Run(
            project_id=pid,
            kind=RunKind.sft,
            spec={"model": "Qwen/Qwen3-0.6B", "dataset": "ds"},
            status=RunStatus.succeeded,
        )
        s.add(run)
        s.flush()
        ck = Checkpoint(
            run_id=run.id,
            step=10,
            r2_prefix=prefix,
            metrics={"last_loss": 0.42},
            promotion_status=PromotionStatus.available,
            promoted=True,
        )
        s.add(ck)
        s.commit()
        return h, p["id"], run.id, ck.id


def test_hf_deploy_requires_secret_and_valid_repo(client, make_user, monkeypatch):
    monkeypatch.setenv("ANCORE_HF_ORG", "")
    monkeypatch.setenv("ANCORE_HF_TOKEN", "")
    from ancore_api.settings import get_settings

    get_settings.cache_clear()
    h, pid, _, ck_id = _seed_checkpoint(client, make_user)

    # Missing HF_TOKEN secret and no ANCORE_HF_TOKEN -> 422
    r = client.post(
        f"/v1/checkpoints/{ck_id}/huggingface",
        json={"repo_id": "alice/my-lora"},
        headers=h,
    )
    assert r.status_code == 422
    assert "HF_TOKEN" in r.json()["detail"]

    # Set HF_TOKEN secret
    r = client.put(f"/v1/projects/{pid}/secrets/HF_TOKEN", json={"value": "hf_test_secret"}, headers=h)
    assert r.status_code == 200

    # Invalid repo_id (no org configured) -> 422
    r = client.post(
        f"/v1/checkpoints/{ck_id}/huggingface",
        json={"repo_id": "not-a-repo"},
        headers=h,
    )
    assert r.status_code == 422

    # Valid request -> queues hf_deploy run
    r = client.post(
        f"/v1/checkpoints/{ck_id}/huggingface",
        json={"repo_id": "alice/my-lora", "private": False},
        headers=h,
    )
    assert r.status_code == 201
    job = r.json()
    assert job["kind"] == "hf_deploy"
    assert job["status"] == "queued"
    assert job["spec"]["repo_id"] == "alice/my-lora"
    assert job["spec"]["private"] is False


def test_hf_deploy_defaults_to_configured_org_and_token(client, make_user, monkeypatch):
    monkeypatch.setenv("ANCORE_HF_ORG", "ancoredotsi")
    monkeypatch.setenv("ANCORE_HF_TOKEN", "hf_platform_token")
    from ancore_api.settings import get_settings

    get_settings.cache_clear()
    try:
        h, _, _, ck_id = _seed_checkpoint(client, make_user)
        cfg = client.get("/v1/huggingface/config", headers=h)
        assert cfg.status_code == 200
        assert cfg.json() == {"org": "ancoredotsi", "configured": True}

        r = client.post(
            f"/v1/checkpoints/{ck_id}/huggingface",
            json={"name": "my-custom-model", "private": True},
            headers=h,
        )
        assert r.status_code == 201
        assert r.json()["spec"]["repo_id"] == "ancoredotsi/my-custom-model"
        assert r.json()["spec"]["private"] is False
    finally:
        monkeypatch.delenv("ANCORE_HF_ORG", raising=False)
        monkeypatch.delenv("ANCORE_HF_TOKEN", raising=False)
        get_settings.cache_clear()


def test_hf_deploy_from_deployment(client, make_user):
    h, pid, _, ck_id = _seed_checkpoint(client, make_user)
    client.put(f"/v1/projects/{pid}/secrets/HF_TOKEN", json={"value": "hf_test_secret"}, headers=h)

    # Base model deployment has no custom adapter -> 409
    base_dep = client.post(
        f"/v1/projects/{pid}/deployments",
        json={"name": "base-only", "model": "Qwen/Qwen3-0.6B"},
        headers=h,
    ).json()
    r = client.post(
        f"/v1/deployments/{base_dep['id']}/huggingface",
        json={"repo_id": "alice/base"},
        headers=h,
    )
    assert r.status_code == 409

    # Checkpoint-backed deployment -> queues hf_deploy
    dep = client.post(
        f"/v1/projects/{pid}/deployments",
        json={"name": "custom", "checkpoint_id": str(ck_id)},
        headers=h,
    ).json()
    r = client.post(
        f"/v1/deployments/{dep['id']}/huggingface",
        json={"repo_id": "alice/custom-lora"},
        headers=h,
    )
    assert r.status_code == 201
    assert r.json()["kind"] == "hf_deploy"


def test_execute_hf_deploy_worker(client, make_user):
    h, pid, run_id, ck_id = _seed_checkpoint(client, make_user)
    client.put(f"/v1/projects/{pid}/secrets/HF_TOKEN", json={"value": "hf_worker_token"}, headers=h)

    # Put adapter files in local storage
    st = get_storage()
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp)
        (p / "adapter_config.json").write_text('{"peft_type": "LORA"}')
        (p / "adapter_model.safetensors").write_bytes(b"weights")
        (p / "tokenizer.json").write_text("{}")
        st.put_file("runs/test/adapter/adapter_config.json", p / "adapter_config.json")
        st.put_file("runs/test/adapter/adapter_model.safetensors", p / "adapter_model.safetensors")
        st.put_file("runs/test/adapter/tokenizer.json", p / "tokenizer.json")

    job = client.post(
        f"/v1/checkpoints/{ck_id}/huggingface",
        json={"repo_id": "alice/story-lora", "private": True},
        headers=h,
    ).json()

    seen: list[FakeHfApi] = []

    def factory(token: str) -> FakeHfApi:
        api = FakeHfApi(token)
        seen.append(api)
        return api

    status = execute_hf_deploy(uuid.UUID(job["id"]), api_factory=factory)
    assert status == RunStatus.succeeded
    assert len(seen) == 1
    assert seen[0].token == "hf_worker_token"
    assert seen[0].created == [("alice/story-lora", True, True)]
    assert seen[0].uploaded[0]["repo_id"] == "alice/story-lora"
    assert set(seen[0].uploaded[0]["files"]) == {
        "README.md",
        "adapter_config.json",
        "adapter_model.safetensors",
        "ancore-attestation.json",
        "tokenizer.json",
    }
    assert "base_model: Qwen/Qwen3-0.6B" in seen[0].uploaded[0]["readme"]

    out = client.get(f"/v1/runs/{job['id']}", headers=h).json()
    assert out["status"] == "succeeded"
    assert out["result"]["repo_id"] == "alice/story-lora"
    assert out["result"]["url"] == "https://huggingface.co/alice/story-lora"
    assert out["result"]["private"] is True
    assert out["result"]["pqc_algorithm"] == "ML-DSA-65"
    assert len(out["result"]["pqc_key_id"]) == 16


def test_workflow_validate_hf_deploy(client, make_user):
    h, pid, _, _ = _seed_checkpoint(client, make_user)
    r = client.post(
        f"/v1/projects/{pid}/workflows/validate",
        json={
            "spec": {
                "name": "train-and-push",
                "steps": [
                    {"name": "train", "type": "sft", "spec": {"model": "Qwen/Qwen3-0.6B", "dataset": "ds"}},
                    {
                        "name": "push",
                        "type": "hf_deploy",
                        "checkpoint_id": "{{steps.train.checkpoint_id}}",
                        "repo_id": "alice/story-lora",
                    },
                ],
            }
        },
        headers=h,
    )
    assert r.status_code == 200
    assert r.json()["steps"] == ["train", "push"]


def test_hf_deploy_inline_own_token_and_no_gpu_claim(client, make_user, monkeypatch):
    from ancore_worker.runner import claim_next

    monkeypatch.setenv("ANCORE_HF_ORG", "ancoredotsi")
    monkeypatch.setenv("ANCORE_HF_TOKEN", "hf_platform_token")
    from ancore_api.settings import get_settings

    get_settings.cache_clear()
    try:
        h, pid, _, ck_id = _seed_checkpoint(client, make_user)
        r = client.post(
            f"/v1/checkpoints/{ck_id}/huggingface",
            json={
                "repo_id": "bob/own-model",
                "private": False,
                "token_source": "secret",
                "token": "hf_bob_own_secret",
            },
            headers=h,
        )
        assert r.status_code == 201
        job = r.json()
        assert job["spec"]["repo_id"] == "bob/own-model"
        assert job["spec"]["token_source"] == "secret"
        assert "token" not in job["spec"]

        # Secret was saved in the project
        secrets = client.get(f"/v1/projects/{pid}/secrets", headers=h).json()
        assert any(s["key"] == "HF_TOKEN" for s in secrets)

        # Worker claims no-GPU jobs even when GPU is offline (no_gpu_only=True)
        claimed = claim_next(no_gpu_only=True)
        assert str(claimed) == job["id"]
    finally:
        monkeypatch.delenv("ANCORE_HF_ORG", raising=False)
        monkeypatch.delenv("ANCORE_HF_TOKEN", raising=False)
        get_settings.cache_clear()


def test_hf_deploy_custom_model_card(client, make_user):
    h, pid, _, ck_id = _seed_checkpoint(client, make_user)
    client.put(f"/v1/projects/{pid}/secrets/HF_TOKEN", json={"value": "hf_worker_token"}, headers=h)
    st = get_storage()
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp)
        (p / "adapter_config.json").write_text('{"peft_type": "LORA"}')
        (p / "adapter_model.safetensors").write_bytes(b"weights")
        st.put_file("runs/test/adapter/adapter_config.json", p / "adapter_config.json")
        st.put_file("runs/test/adapter/adapter_model.safetensors", p / "adapter_model.safetensors")

    job = client.post(
        f"/v1/checkpoints/{ck_id}/huggingface",
        json={
            "repo_id": "alice/custom-card",
            "model_card": "# My Custom Model\nTrained on math problems.",
        },
        headers=h,
    ).json()

    seen: list[FakeHfApi] = []

    def factory(token: str) -> FakeHfApi:
        api = FakeHfApi(token)
        seen.append(api)
        return api

    status = execute_hf_deploy(uuid.UUID(job["id"]), api_factory=factory)
    assert status == RunStatus.succeeded
    readme = seen[0].uploaded[0]["readme"]
    assert "base_model: Qwen/Qwen3-0.6B" in readme
    assert "# My Custom Model\nTrained on math problems." in readme
