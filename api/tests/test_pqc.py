"""Tests for post-quantum cryptography: AES-256-GCM secret encryption and ML-DSA-65 (FIPS 204) signing."""

from __future__ import annotations

import json
import tempfile
import uuid
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException

from ancore_api import db
from ancore_api.models import Checkpoint, PromotionStatus, Run, RunKind, RunStatus
from ancore_api.pqc import public_key_info, sign_manifest, verify_manifest
from ancore_api.security import decrypt, encrypt
from ancore_api.settings import get_settings
from ancore_api.storage import get_storage
from ancore_worker.hfjob import execute_hf_deploy


def test_aes256_gcm_secret_encryption_and_fernet_compat(monkeypatch):
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("ANCORE_MASTER_KEY", key)
    get_settings.cache_clear()
    try:
        ct = encrypt("hf_secret_token_123")
        assert ct.startswith(b"PQ2:")
        assert decrypt(ct) == "hf_secret_token_123"

        # Legacy Fernet tokens still decrypt seamlessly
        legacy = Fernet(key.encode()).encrypt(b"legacy_token_456")
        assert decrypt(legacy) == "legacy_token_456"

        # Tampered ciphertext fails
        tampered = ct[:-1] + bytes([ct[-1] ^ 0xFF])
        with pytest.raises(HTTPException):
            decrypt(tampered)
    finally:
        get_settings.cache_clear()


def test_mldsa65_sign_and_verify(monkeypatch):
    monkeypatch.setenv("ANCORE_MASTER_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    try:
        pk_info = public_key_info()
        assert pk_info["algorithm"] == "ML-DSA-65"
        assert pk_info["standard"] == "FIPS-204"
        assert len(pk_info["key_id"]) == 16

        signed = sign_manifest({"kind": "checkpoint", "step": 42, "model": "Qwen/Qwen3-0.6B"})
        assert verify_manifest(signed)["valid"] is True

        # Tampered payload fails
        bad_payload = dict(signed, payload={"kind": "checkpoint", "step": 99, "model": "Qwen/Qwen3-0.6B"})
        assert verify_manifest(bad_payload)["valid"] is False

        # Tampered signature fails
        bad_sig = dict(signed, signature="A" + signed["signature"][1:])
        assert verify_manifest(bad_sig)["valid"] is False
    finally:
        get_settings.cache_clear()


def test_pqc_endpoints_and_checkpoint_attestation(client, make_user, monkeypatch):
    monkeypatch.setenv("ANCORE_MASTER_KEY", Fernet.generate_key().decode())
    get_settings.cache_clear()
    try:
        h = make_user()
        p = client.post("/v1/projects", json={"name": "pqc-proj"}, headers=h).json()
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
                step=25,
                r2_prefix="runs/pqc/adapter",
                metrics={"last_loss": 0.31},
                promotion_status=PromotionStatus.available,
                promoted=True,
            )
            s.add(ck)
            s.commit()
            ck_id = ck.id

        pk_res = client.get("/v1/pqc/public-key")
        assert pk_res.status_code == 200
        assert pk_res.json()["algorithm"] == "ML-DSA-65"

        sample_res = client.get("/v1/pqc/sample")
        assert sample_res.status_code == 200
        assert client.post("/v1/pqc/verify", json=sample_res.json()).json()["valid"] is True

        att_res = client.get(f"/v1/checkpoints/{ck_id}/attestation", headers=h)
        assert att_res.status_code == 200
        att = att_res.json()
        assert att["algorithm"] == "ML-DSA-65"
        assert att["payload"]["checkpoint_id"] == str(ck_id)
        assert att["payload"]["step"] == 25

        ver_res = client.post("/v1/pqc/verify", json=att)
        assert ver_res.status_code == 200
        assert ver_res.json()["valid"] is True

        # Other user cannot fetch attestation for another org's checkpoint
        other = make_user("other@example.com", "OtherOrg")
        assert client.get(f"/v1/checkpoints/{ck_id}/attestation", headers=other).status_code == 404
    finally:
        get_settings.cache_clear()


class _FakeHfApi:
    def __init__(self, token: str):
        self.files: dict[str, str] = {}

    def create_repo(self, repo_id: str, private: bool = True, exist_ok: bool = True) -> None:
        return None

    def upload_folder(self, folder_path: str, repo_id: str, commit_message: str = "") -> None:
        for p in Path(folder_path).rglob("*"):
            if p.is_file():
                self.files[p.name] = p.read_text()


def test_hf_deploy_includes_mldsa65_attestation(client, make_user, monkeypatch):
    monkeypatch.setenv("ANCORE_MASTER_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("ANCORE_HF_ORG", "ancoreSI")
    monkeypatch.setenv("ANCORE_HF_TOKEN", "hf_platform_tok")
    get_settings.cache_clear()
    try:
        h = make_user()
        p = client.post("/v1/projects", json={"name": "hf-pqc"}, headers=h).json()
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
                r2_prefix="runs/hf-pqc/adapter",
                metrics={"last_loss": 0.42},
                promotion_status=PromotionStatus.available,
                promoted=True,
            )
            s.add(ck)
            s.commit()
            ck_id = ck.id

        st = get_storage()
        with tempfile.TemporaryDirectory() as tmp:
            w = Path(tmp) / "adapter_model.safetensors"
            c = Path(tmp) / "adapter_config.json"
            w.write_bytes(b"weights")
            c.write_text('{"peft_type": "LORA"}')
            st.put_file("runs/hf-pqc/adapter/adapter_model.safetensors", w)
            st.put_file("runs/hf-pqc/adapter/adapter_config.json", c)

        dep = client.post(
            f"/v1/checkpoints/{ck_id}/huggingface",
            json={"name": "pqc-model"},
            headers=h,
        ).json()
        captured: list[_FakeHfApi] = []

        def factory(tok: str) -> _FakeHfApi:
            api = _FakeHfApi(tok)
            captured.append(api)
            return api

        st_run = execute_hf_deploy(uuid.UUID(dep["id"]), api_factory=factory)
        assert st_run == RunStatus.succeeded
        assert "ancore-attestation.json" in captured[0].files
        att = json.loads(captured[0].files["ancore-attestation.json"])
        assert att["algorithm"] == "ML-DSA-65"
        assert verify_manifest(att)["valid"] is True
    finally:
        get_settings.cache_clear()
