"""Where the CLI keeps your API key and current project: ~/.ancore/config.json (mode 600).
Environment variables ANCORE_API_KEY / ANCORE_API_URL / ANCORE_PROJECT win over the file."""

from __future__ import annotations

import json
import os
from pathlib import Path

DEFAULT_URL = "https://api.ancore.si"


def config_dir() -> Path:
    return Path(os.environ.get("ANCORE_CONFIG_DIR", Path.home() / ".ancore"))


def _path() -> Path:
    return config_dir() / "config.json"


def load() -> dict:
    paths = [_path()]
    if "ANCORE_CONFIG_DIR" not in os.environ:
        paths.append(Path.home() / ".forge" / "config.json")  # saved before the rename
    for p in paths:
        try:
            return json.loads(p.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            continue
    return {}


def save(cfg: dict) -> None:
    d = config_dir()
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    p = _path()
    p.write_text(json.dumps(cfg, indent=2))
    os.chmod(p, 0o600)


def api_url() -> str:
    return (os.environ.get("ANCORE_API_URL") or load().get("api_url") or DEFAULT_URL).rstrip("/")


def api_key() -> str | None:
    return os.environ.get("ANCORE_API_KEY") or load().get("api_key")


def current_project() -> str | None:
    return os.environ.get("ANCORE_PROJECT") or load().get("project")
