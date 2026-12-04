"""Task files. Upload a file once (ancore blobs upload data.csv -> blob:<sha256>), put the ref in a task,
and read it in your environment or grader:

    from ancore_sdk.blobs import blob_path
    rows = blob_path(task["file"]).read_text()

During a platform eval the worker downloads every blob the tasks mention into ANCORE_BLOB_DIR.
Locally (ancore eval local) blob_path also accepts a plain file path.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

REF = re.compile(r"^blob:([0-9a-f]{64})$")


def refs_in(obj: Any) -> set[str]:
    """Every blob:<sha256> string anywhere in a task."""
    if isinstance(obj, str):
        m = REF.match(obj)
        return {m.group(1)} if m else set()
    if isinstance(obj, dict):
        return set().union(*(refs_in(v) for v in obj.values())) if obj else set()
    if isinstance(obj, list):
        return set().union(*(refs_in(v) for v in obj)) if obj else set()
    return set()


def blob_path(ref: str) -> Path:
    m = REF.match(ref or "")
    if not m:
        p = Path(ref)
        if p.exists():
            return p
        raise FileNotFoundError(f"{ref!r} is not a blob:<sha256> ref or an existing file")
    root = os.environ.get("ANCORE_BLOB_DIR")
    if not root:
        raise FileNotFoundError("ANCORE_BLOB_DIR is not set (blobs are only downloaded for platform evals)")
    p = Path(root) / m.group(1)
    if not p.exists():
        raise FileNotFoundError(f"blob {m.group(1)[:12]} was not downloaded")
    return p
