"""Workflow checks: your own function decides whether a workflow may go on, polled until it says so.

ancore.yaml:
    checks:
      traffic-ok: checks:traffic_ok

checks.py:
    def traffic_ok(ctx):
        # ctx.params: the step's params; ctx.steps: earlier steps' outputs; ctx.secret("NAME")
        errors = look_up_error_rate()
        if errors is None:
            return {"done": False, "message": "no data yet"}      # ask again later
        return {"ok": errors < 0.01, "message": f"error rate {errors:.2%}"}

    python -m ancore_sdk.checks --project ancore.yaml --check traffic-ok --context ctx.json
prints one JSON line: {"ok": bool, "done": bool, "message": str}
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
from pathlib import Path

import yaml


class Context:
    def __init__(self, params: dict, steps: dict):
        self.params, self.steps = params, steps

    def secret(self, name: str) -> str:
        v = os.environ.get(name)
        if v is None:
            raise KeyError(f"secret {name} was not passed to this check")
        return v


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", required=True)
    ap.add_argument("--check", required=True)
    ap.add_argument("--context", required=True, help="JSON file {params, steps}")
    a = ap.parse_args(argv)
    project = Path(a.project).resolve()
    ref = ((yaml.safe_load(project.read_text()) or {}).get("checks") or {}).get(a.check)
    if not ref or ":" not in str(ref):
        print(json.dumps({"ok": False, "done": True, "message": f"no check named '{a.check}' in ancore.yaml"}))
        return 0
    sys.path.insert(0, str(project.parent))
    mod, _, attr = str(ref).partition(":")
    ctx_data = json.loads(Path(a.context).read_text())
    try:
        out = getattr(importlib.import_module(mod), attr)(
            Context(ctx_data.get("params", {}), ctx_data.get("steps", {}))
        )
    except Exception as e:  # noqa: BLE001 - a crashing check is a failed check, with the reason
        out = {"ok": False, "done": True, "message": f"check raised {e.__class__.__name__}: {e}"}
    if isinstance(out, bool):
        out = {"ok": out}
    out = {
        "ok": bool(out.get("ok", False)),
        "done": bool(out.get("done", True)),
        "message": str(out.get("message", "")),
    }
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
