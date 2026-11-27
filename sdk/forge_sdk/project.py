"""forge.yaml: registers a project's Agent / Environment / Grader / SimulatedUser classes by name.

agents:
  math: math_example:MathAgent
environments:
  math: math_example:MathEnvironment
graders:
  math:
    class: math_example:MathGrader
    config: {tolerance: 1.0e-6}
users: {}
"""

from __future__ import annotations

import importlib
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

KINDS = ("agents", "environments", "graders", "users")


class ProjectError(ValueError):
    pass


@dataclass
class Entry:
    cls: type
    config: dict[str, Any]

    def make(self, *args: Any, **overrides: Any) -> Any:
        return self.cls(*args, **{**self.config, **overrides})


class ForgeProject:
    def __init__(self, path: str | Path):
        self.path = Path(path).resolve()
        if not self.path.is_file():
            raise ProjectError(f"{self.path} not found")
        data = yaml.safe_load(self.path.read_text()) or {}
        self.name = data.get("name", self.path.parent.name)
        root = str(self.path.parent)
        if root not in sys.path:
            sys.path.insert(0, root)  # project modules import like normal Python files
        self.entries: dict[str, dict[str, Entry]] = {k: {} for k in KINDS}
        for kind in KINDS:
            for name, spec in (data.get(kind) or {}).items():
                ref, config = (spec, {}) if isinstance(spec, str) else (spec.get("class"), spec.get("config") or {})
                self.entries[kind][name] = Entry(self._load(ref, kind, name), config)

    @staticmethod
    def _load(ref: str | None, kind: str, name: str) -> type:
        if not ref or ":" not in ref:
            raise ProjectError(f"{kind}.{name}: expected 'module:Class', got {ref!r}")
        mod, _, attr = ref.partition(":")
        try:
            return getattr(importlib.import_module(mod), attr)
        except (ImportError, AttributeError) as e:
            raise ProjectError(f"{kind}.{name}: can't load {ref} ({e})") from e

    def get(self, kind: str, name: str) -> Entry:
        try:
            return self.entries[kind][name]
        except KeyError:
            have = ", ".join(self.entries.get(kind, {})) or "none"
            raise ProjectError(f"no {kind[:-1]} named '{name}' in {self.path.name} (have: {have})") from None
