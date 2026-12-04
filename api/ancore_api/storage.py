"""Object storage behind one small interface, so moving from the laptop's disk to
Cloudflare R2 is a settings change. Clients never get storage credentials: they
get short-lived signed links (S3 presigned URLs, or signed API links for local)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import shutil
import time
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from .settings import Settings, get_settings

LINK_TTL = 3600


class Storage(Protocol):
    def upload_url(self, key: str) -> str: ...
    def download_url(self, key: str) -> str: ...
    def iter_lines(self, key: str) -> Iterator[bytes]: ...
    def exists(self, key: str) -> bool: ...
    def delete(self, key: str) -> None: ...
    def put_file(self, key: str, path: Path) -> None: ...
    def get_file(self, key: str, path: Path) -> None: ...
    def list_keys(self, prefix: str) -> list[tuple[str, int]]: ...  # (key, size)


# --- local disk ---------------------------------------------------------------


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class LocalStorage:
    def __init__(self, settings: Settings):
        self.root = Path(settings.storage_dir).resolve()
        self.public_url = settings.public_url.rstrip("/")
        # Separate signing key derived from the master key (never the master key itself).
        self._secret = hashlib.sha256(b"forge-storage-links:" + settings.master_key.encode()).digest()

    def path(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if self.root not in p.parents:
            raise ValueError("bad storage key")
        return p

    def sign(self, key: str, method: str, ttl: int = LINK_TTL) -> str:
        body = _b64(json.dumps({"k": key, "m": method, "e": int(time.time()) + ttl}).encode())
        mac = _b64(hmac.new(self._secret, body.encode(), hashlib.sha256).digest())
        return f"{body}.{mac}"

    def verify(self, token: str, method: str) -> str:
        """Returns the storage key, or raises ValueError."""
        body, _, mac = token.partition(".")
        good = _b64(hmac.new(self._secret, body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(mac, good):
            raise ValueError("bad signature")
        data = json.loads(_unb64(body))
        if data["m"] != method or data["e"] < time.time():
            raise ValueError("link expired or wrong method")
        return data["k"]

    def upload_url(self, key: str) -> str:
        return f"{self.public_url}/v1/storage/{self.sign(key, 'PUT')}"

    def download_url(self, key: str) -> str:
        return f"{self.public_url}/v1/storage/{self.sign(key, 'GET')}"

    def iter_lines(self, key: str) -> Iterator[bytes]:
        with self.path(key).open("rb") as f:
            yield from f

    def exists(self, key: str) -> bool:
        return self.path(key).is_file()

    def delete(self, key: str) -> None:
        self.path(key).unlink(missing_ok=True)

    def put_file(self, key: str, path: Path) -> None:
        dest = self.path(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)

    def get_file(self, key: str, path: Path) -> None:
        shutil.copyfile(self.path(key), path)

    def list_keys(self, prefix: str) -> list[tuple[str, int]]:
        base = self.path(prefix.rstrip("/"))
        if base.is_file() and not prefix.endswith("/"):
            return [(prefix, base.stat().st_size)]
        if not base.is_dir():
            return []
        return sorted((str(f.relative_to(self.root)), f.stat().st_size) for f in base.rglob("*") if f.is_file())


# --- S3 / R2 -----------------------------------------------------------------


class S3Storage:
    def __init__(self, settings: Settings):
        import boto3
        from botocore.config import Config

        if not settings.s3_bucket:
            raise RuntimeError("ANCORE_S3_BUCKET is not set")
        self.bucket = settings.s3_bucket
        self.s3 = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url or None,
            aws_access_key_id=settings.s3_access_key_id or None,
            aws_secret_access_key=settings.s3_secret_access_key or None,
            region_name=settings.s3_region,
            config=Config(signature_version="s3v4"),
        )

    def upload_url(self, key: str) -> str:
        return self.s3.generate_presigned_url(
            "put_object", Params={"Bucket": self.bucket, "Key": key}, ExpiresIn=LINK_TTL
        )

    def download_url(self, key: str) -> str:
        return self.s3.generate_presigned_url(
            "get_object", Params={"Bucket": self.bucket, "Key": key}, ExpiresIn=LINK_TTL
        )

    def iter_lines(self, key: str) -> Iterator[bytes]:
        body = self.s3.get_object(Bucket=self.bucket, Key=key)["Body"]
        yield from body.iter_lines(keepends=True)

    def exists(self, key: str) -> bool:
        from botocore.exceptions import ClientError

        try:
            self.s3.head_object(Bucket=self.bucket, Key=key)
            return True
        except ClientError:
            return False

    def delete(self, key: str) -> None:
        self.s3.delete_object(Bucket=self.bucket, Key=key)

    def put_file(self, key: str, path: Path) -> None:
        self.s3.upload_file(str(path), self.bucket, key)

    def get_file(self, key: str, path: Path) -> None:
        self.s3.download_file(self.bucket, key, str(path))

    def list_keys(self, prefix: str) -> list[tuple[str, int]]:
        out = []
        for page in self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix):
            out += [(o["Key"], o["Size"]) for o in page.get("Contents", [])]
        return sorted(out)


@lru_cache
def get_storage() -> Storage:
    s = get_settings()
    if s.storage_backend == "local":
        return LocalStorage(s)
    if s.storage_backend == "s3":
        return S3Storage(s)
    raise RuntimeError(f"unknown ANCORE_STORAGE_BACKEND '{s.storage_backend}' (use local or s3)")
