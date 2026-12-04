"""Code pushed from the browser: a .zip (or .tar.gz) of the folder holding ancore.yaml becomes a project version,
bundled exactly as `ancore project push` bundles it, so the same files give the same version."""

from __future__ import annotations

import io
import tarfile
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

import yaml

from ancore_common.bundle import SKIP_DIRS, make_bundle

MAX_UPLOAD = 50 * 1024 * 1024  # the archive as sent
MAX_UNPACKED = 200 * 1024 * 1024  # everything in it, unpacked (a zip bomb stops here)
MAX_FILES = 5000


class CodeUploadError(ValueError):
    pass


def _safe_name(name: str) -> PurePosixPath | None:
    p = PurePosixPath(name.replace("\\", "/"))
    if p.is_absolute() or ".." in p.parts or not p.parts:
        raise CodeUploadError(f"unsafe path in the archive: {name}")
    if p.parts[0] == "__MACOSX" or p.name == ".DS_Store":
        return None
    return p


def unpack(data: bytes, dest: Path) -> None:
    """Unpack a zip or tar.gz into dest: only regular files, no links, nothing outside dest, size-capped."""
    total, count = 0, 0

    def write(name: str, read) -> None:
        nonlocal total, count
        rel = _safe_name(name)
        if rel is None:
            return
        count += 1
        if count > MAX_FILES:
            raise CodeUploadError(f"more than {MAX_FILES} files: upload code, not data")
        body = read()
        total += len(body)
        if total > MAX_UNPACKED:
            raise CodeUploadError("the archive unpacks to more than 200 MB: upload code, not data")
        out = dest / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(body)

    if zipfile.is_zipfile(io.BytesIO(data)):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for info in z.infolist():
                if info.is_dir():
                    continue
                if (info.external_attr >> 16) & 0o170000 == 0o120000:  # a symlink
                    continue
                if info.file_size > MAX_UNPACKED:
                    raise CodeUploadError("a file in the archive is larger than 200 MB")
                write(info.filename, lambda i=info: z.read(i))
        return
    try:
        tar = tarfile.open(fileobj=io.BytesIO(data), mode="r:*")
    except tarfile.TarError as e:
        raise CodeUploadError("upload a .zip or .tar.gz of the folder that holds ancore.yaml") from e
    with tar:
        for m in tar.getmembers():
            if not m.isfile():
                continue  # directories, links and devices are skipped
            f = tar.extractfile(m)
            if f is not None:
                write(m.name, f.read)


def find_root(base: Path) -> Path:
    """The folder holding ancore.yaml: the archive's top, or the shallowest folder inside it that has one."""
    found = sorted(
        (
            p
            for name in ("ancore.yaml", "forge.yaml")  # forge.yaml: projects made before the rename
            for p in base.rglob(name)
            if not any(part in SKIP_DIRS for part in p.relative_to(base).parts)
        ),
        key=lambda p: len(p.relative_to(base).parts),
    )
    if not found:
        raise CodeUploadError("no ancore.yaml in the archive: zip the folder that holds ancore.yaml")
    return found[0].parent


def components(root: Path) -> dict[str, list[str]]:
    try:
        f = root / "ancore.yaml" if (root / "ancore.yaml").is_file() else root / "forge.yaml"
        data = yaml.safe_load(f.read_text()) or {}
    except (yaml.YAMLError, UnicodeDecodeError) as e:
        raise CodeUploadError(f"ancore.yaml isn't valid YAML: {str(e).splitlines()[0]}") from e
    if not isinstance(data, dict):
        raise CodeUploadError("ancore.yaml must be a mapping (name, agents, environments, graders, ...)")
    return {k: sorted(v) for k, v in data.items() if isinstance(v, dict) and k != "config"}


def bundle_archive(data: bytes) -> tuple[bytes, str, dict[str, list[str]], list[str]]:
    """(bundle tar.gz, sha256, ancore.yaml components, skipped big files) for an uploaded archive."""
    if len(data) > MAX_UPLOAD:
        raise CodeUploadError("the archive is larger than 50 MB: upload code, not data")
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp) / "src"
        base.mkdir()
        unpack(data, base)
        root = find_root(base)
        comps = components(root)
        blob, sha, skipped = make_bundle(root)
    return blob, sha, comps, skipped
