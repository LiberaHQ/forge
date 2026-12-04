"""Pack a project's code (the folder holding ancore.yaml) into a reproducible tarball."""

from __future__ import annotations

import hashlib
import io
import tarfile
from pathlib import Path

SKIP_DIRS = {".git", "__pycache__", ".venv", "venv", "node_modules", ".mypy_cache", ".pytest_cache", "outputs"}
MAX_FILE = 20 * 1024 * 1024  # code bundles hold code, not data: upload datasets separately


def make_bundle(root: Path) -> tuple[bytes, str, list[str]]:
    """Returns (tar.gz bytes, sha256, skipped big files). Same files in → same hash out."""
    files, skipped = [], []
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if any(part in SKIP_DIRS or part.startswith(".env") for part in rel.parts) or not p.is_file():
            continue
        if p.stat().st_size > MAX_FILE:
            skipped.append(str(rel))
            continue
        files.append((str(rel), p.read_bytes()))
    buf = io.BytesIO()
    # mtime=0 in the gzip header and every tar entry, so the hash depends only on content
    import gzip

    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz, tarfile.open(fileobj=gz, mode="w") as tar:
        for name, data in files:
            info = tarfile.TarInfo(name)
            info.size, info.mtime, info.mode, info.uid, info.gid = len(data), 0, 0o644, 0, 0
            tar.addfile(info, io.BytesIO(data))
    blob = buf.getvalue()
    return blob, hashlib.sha256(blob).hexdigest(), skipped
