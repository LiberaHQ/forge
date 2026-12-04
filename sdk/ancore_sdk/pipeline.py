"""Data pipelines: Python that writes a dataset, run by the platform (ancore pipelines run).

ancore.yaml:
    pipelines:
      make-stories: pipelines:make_stories

pipelines.py:
    def make_stories(ctx):
        for row in ctx.read("story-prompts"):              # an input dataset (--input story-prompts)
            if len(row["prompt"]) > ctx.params.get("min_len", 10):
                yield {"prompt": row["prompt"], "completion": "..."}

Rows are checked like an upload and saved as the output dataset. The function may also call models
(ChatModel with a key from ctx.secret("NAME")). It runs in its own process with only the secrets you pass.

    python -m ancore_sdk.pipeline --project ancore.yaml --pipeline make-stories --inputs dir --out rows.jsonl
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml


class Context:
    def __init__(self, params: dict[str, Any], inputs: dict[str, Path]):
        self.params = params
        self.inputs = inputs
        self.logs: list[str] = []

    def read(self, dataset: str) -> Iterator[dict]:
        if dataset not in self.inputs:
            raise KeyError(f"dataset '{dataset}' was not passed as an input (have: {', '.join(self.inputs) or 'none'})")
        with self.inputs[dataset].open(encoding="utf-8") as f:
            for ln in f:
                if ln.strip():
                    yield json.loads(ln)

    def secret(self, name: str) -> str:
        v = os.environ.get(name)
        if v is None:
            raise KeyError(f"secret {name} was not passed (--secret {name})")
        return v

    def log(self, message: str) -> None:
        print(message, file=sys.stderr, flush=True)


def load(project: Path, name: str):
    data = yaml.safe_load(project.read_text()) or {}
    ref = (data.get("pipelines") or {}).get(name)
    if isinstance(ref, dict):
        ref = ref.get("function") or ref.get("class")
    if not ref or ":" not in str(ref):
        have = ", ".join(data.get("pipelines") or {}) or "none"
        raise SystemExit(f"error: no pipeline named '{name}' in {project.name} (have: {have})")
    sys.path.insert(0, str(project.parent))
    mod, _, attr = ref.partition(":")
    return getattr(importlib.import_module(mod), attr)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", required=True)
    ap.add_argument("--pipeline", required=True)
    ap.add_argument("--inputs", help="folder of <dataset>.jsonl files")
    ap.add_argument("--params", default="{}")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    fn = load(Path(a.project).resolve(), a.pipeline)
    inputs = {p.stem: p for p in Path(a.inputs).glob("*.jsonl")} if a.inputs else {}
    ctx = Context(json.loads(a.params), inputs)
    n = 0
    with open(a.out, "w", encoding="utf-8") as f:
        for row in fn(ctx) or []:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            n += 1
            if n % 100 == 0:
                print(f"{n} rows", file=sys.stderr, flush=True)
    print(json.dumps({"rows": n}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
