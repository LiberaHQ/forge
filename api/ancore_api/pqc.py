"""Post-quantum cryptographic attestation (NIST FIPS 204 ML-DSA-65)."""

from __future__ import annotations

import base64
import hashlib
import json
from functools import lru_cache
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from dilithium_py.ml_dsa import ML_DSA_65
from fastapi import HTTPException, status

from .settings import get_settings

ALGORITHM = "ML-DSA-65"
STANDARD = "FIPS-204"


def _b64u_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_decode(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + pad)


def _canonical_json(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


@lru_cache(maxsize=4)
def _keypair_for_secret(secret_material: str) -> tuple[bytes, bytes, str]:
    seed = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"ancore-pqc-salt-v1",
        info=b"ancore-mldsa65-signing-v1",
    ).derive(secret_material.encode("utf-8"))
    pk, sk = ML_DSA_65.key_derive(seed)
    key_id = hashlib.sha256(pk).hexdigest()[:16]
    return pk, sk, key_id


def _signing_keys() -> tuple[bytes, bytes, str]:
    settings = get_settings()
    material = getattr(settings, "pqc_signing_seed", "") or settings.master_key
    if not material:
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "ANCORE_MASTER_KEY is not set on the server for ML-DSA-65 signing",
        )
    return _keypair_for_secret(material)


def public_key_info() -> dict[str, str]:
    """Return the active ML-DSA-65 public key metadata for external verification."""
    pk, _, key_id = _signing_keys()
    return {
        "algorithm": ALGORITHM,
        "standard": STANDARD,
        "key_id": key_id,
        "public_key": _b64u_encode(pk),
    }


def sign_manifest(payload: dict[str, Any]) -> dict[str, Any]:
    """Sign a canonical JSON manifest with ML-DSA-65 (NIST FIPS 204)."""
    pk, sk, key_id = _signing_keys()
    canonical = _canonical_json(payload)
    payload_sha256 = hashlib.sha256(canonical).hexdigest()
    sig = ML_DSA_65.sign(sk, canonical)
    return {
        "algorithm": ALGORITHM,
        "standard": STANDARD,
        "key_id": key_id,
        "public_key": _b64u_encode(pk),
        "payload": payload,
        "payload_sha256": payload_sha256,
        "signature": _b64u_encode(sig),
    }


def _fail_verify(reason: str, algo: str = ALGORITHM, key_id: str = "") -> dict[str, Any]:
    return {"valid": False, "algorithm": algo, "standard": STANDARD, "key_id": key_id, "reason": reason}


def verify_manifest(signed: dict[str, Any]) -> dict[str, Any]:
    """Verify an ML-DSA-65 signed manifest."""
    algo = signed.get("algorithm")
    key_id_hint = str(signed.get("key_id", ""))
    if algo != ALGORITHM:
        return _fail_verify(f"unsupported algorithm {algo!r}", algo=str(algo or ""), key_id=key_id_hint)

    payload = signed.get("payload")
    if not isinstance(payload, dict):
        return _fail_verify("payload must be a JSON object", key_id=key_id_hint)

    canonical = _canonical_json(payload)
    expected_sha = hashlib.sha256(canonical).hexdigest()
    if signed.get("payload_sha256") != expected_sha:
        return _fail_verify("payload_sha256 mismatch", key_id=key_id_hint)

    try:
        pk_b64 = signed.get("public_key")
        if pk_b64:
            pk = _b64u_decode(pk_b64)
        else:
            pk, _, _ = _signing_keys()
        sig = _b64u_decode(str(signed.get("signature", "")))
        key_id = hashlib.sha256(pk).hexdigest()[:16]
        ok = bool(ML_DSA_65.verify(pk, canonical, sig))
    except Exception as e:
        return _fail_verify(f"invalid encoding: {e}", key_id=key_id_hint)

    return {
        "valid": ok,
        "algorithm": ALGORITHM,
        "standard": STANDARD,
        "key_id": key_id,
        "reason": "ok" if ok else "signature verification failed",
    }
