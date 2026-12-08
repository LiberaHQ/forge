"""API keys and secret encryption."""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import get_db
from .models import ApiKey, User
from .settings import get_settings

KEY_PREFIX = "ancore_"


def hash_key(key: str) -> str:
    # Keys are 32 random bytes, so a plain SHA-256 is enough (no need for a slow password hash).
    return hashlib.sha256(key.encode()).hexdigest()


def new_api_key() -> tuple[str, str, str]:
    """Returns (key, prefix, hash). Show the key once; store only prefix and hash."""
    key = KEY_PREFIX + secrets.token_urlsafe(32)
    return key, key[: len(KEY_PREFIX) + 4], hash_key(key)


ROLES = ("owner", "admin", "member", "viewer")
# Viewers may still call models: these POSTs only read.
VIEWER_POSTS = ("/v1/chat/completions", "/v1/messages", "/v1/decide", "/v1/auth/logout")


def current_user(
    request: Request,
    authorization: str | None = Header(None),
    x_api_key: str | None = Header(None),  # Anthropic-style clients send the key here
    db: Session = Depends(get_db),
) -> User:
    if not authorization and x_api_key:
        authorization = f"Bearer {x_api_key}"
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing API key (Authorization: Bearer <key>)")
    row = db.scalar(select(ApiKey).where(ApiKey.key_hash == hash_key(authorization.removeprefix("Bearer "))))
    if row is None or row.revoked_at is not None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid or revoked API key")
    if row.expires_at is not None and row.expires_at < datetime.now(UTC):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "session expired: sign in again")
    if not row.user.active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "this account is deactivated")
    if (
        row.user.role == "viewer"
        and request.method not in ("GET", "HEAD", "OPTIONS")
        and not request.url.path.startswith(VIEWER_POSTS)
        and "/h/" not in request.url.path  # hosted harness protocol
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "viewers can look but not change anything")
    row.last_used_at = datetime.now(UTC)
    db.commit()
    user = row.user
    user.api_key = row  # which key made this request (keys scoped to "own" see only their projects)
    return user


def is_limited(user: User) -> bool:
    """A key that only sees its own projects: it gets nothing org-wide (members, invites, org secrets, admin)."""
    key = getattr(user, "api_key", None)
    return key is not None and key.scope == "own"


def require_full_key(user: User = Depends(current_user)) -> User:
    if is_limited(user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "this key only sees its own projects; use a full key for this")
    return user


def require_admin(user: User = Depends(current_user)) -> User:
    if is_limited(user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "this key only sees its own projects; it can't manage the org")
    if user.role not in ("owner", "admin"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only an org owner or admin can do this")
    return user


_PQ_SECRET_PREFIX = b"PQ2:"
_PQ_NONCE_LEN = 12


def _master_key() -> str:
    key = get_settings().master_key
    if not key:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "ANCORE_MASTER_KEY is not set on the server")
    return key


def _fernet() -> Fernet:
    return Fernet(_master_key().encode())


def _aes256_key() -> bytes:
    """Derive a 256-bit key for AES-256-GCM (~128-bit post-quantum security against Grover's algorithm)."""
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"ancore-secret-salt-v2",
        info=b"ancore-secret-aes256gcm",
    ).derive(_master_key().encode())


def encrypt(value: str) -> bytes:
    """Encrypt a secret using AES-256-GCM (256-bit post-quantum symmetric strength)."""
    nonce = secrets.token_bytes(_PQ_NONCE_LEN)
    ct = AESGCM(_aes256_key()).encrypt(nonce, value.encode(), _PQ_SECRET_PREFIX)
    return _PQ_SECRET_PREFIX + nonce + ct


def decrypt(token: bytes) -> str:
    """Decrypt AES-256-GCM secrets, with fallback to legacy Fernet (AES-128-CBC) tokens."""
    if token.startswith(_PQ_SECRET_PREFIX):
        body = token[len(_PQ_SECRET_PREFIX) :]
        nonce, ct = body[:_PQ_NONCE_LEN], body[_PQ_NONCE_LEN:]
        try:
            return AESGCM(_aes256_key()).decrypt(nonce, ct, _PQ_SECRET_PREFIX).decode()
        except Exception as e:
            raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "cannot decrypt secret") from e
    try:
        return _fernet().decrypt(token).decode()
    except InvalidToken as e:  # master key changed
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "cannot decrypt secret") from e
