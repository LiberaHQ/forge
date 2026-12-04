"""Score saved conversations or traces with a Grader, without calling any model.
Used for regrading old evals and for online evals of live traffic.

    python -m ancore_sdk.grade --project ancore.yaml --grader math --in items.jsonl --out scores.jsonl

Each input line: {"id": "...", "messages": [...], "task": {...}}; messages should end with the
assistant's answer. Each output line: {"id", "score", "explanation", "error"}.
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path

from .project import AncoreProject, ProjectError
from .trace import Trace


def grade_items(grader, items: list[dict]) -> list[dict]:
    out = []
    for it in items:
        task = dict(it.get("task") or {})
        params = {**task, **(task.get("grader_params") or {})}
        trace = Trace(task_id=str(it.get("id", "")), task=task, messages=list(it.get("messages") or []))
        try:
            g = grader.grade(trace, params)
            out.append(
                {
                    "id": it.get("id"),
                    "score": max(0.0, min(1.0, float(g.score))),
                    "explanation": g.explanation,
                    "error": None,
                }
            )
        except Exception as e:  # noqa: BLE001 - one bad item must not stop the rest
            out.append(
                {
                    "id": it.get("id"),
                    "score": 0.0,
                    "explanation": "grader failed",
                    "error": f"{e.__class__.__name__}: {e}\n" + "".join(traceback.format_tb(e.__traceback__)[-2:]),
                }
            )
    return out


def judge_items(judge, items: list[dict]) -> list[dict]:
    out = []
    for it in items:
        task = dict(it.get("task") or {})
        trace = Trace(task_id=str(it.get("id", "")), task=task, messages=list(it.get("messages") or []))
        trace.metadata.update(it.get("metadata") or {})
        try:
            out.append({"id": it.get("id"), "annotations": judge.annotate(trace, task), "error": None})
        except Exception as e:  # noqa: BLE001
            out.append({"id": it.get("id"), "annotations": {}, "error": f"{e.__class__.__name__}: {e}"})
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", required=True)
    ap.add_argument("--grader")
    ap.add_argument("--judge", help="a judge from ancore.yaml: write annotations instead of scores")
    ap.add_argument("--in", dest="inp", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    try:
        proj = AncoreProject(a.project)
        maker = proj.get("judges", a.judge) if a.judge else proj.get("graders", a.grader or "")
        obj = maker.make()
    except ProjectError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    items = [json.loads(ln) for ln in Path(a.inp).read_text(encoding="utf-8").splitlines() if ln.strip()]
    with open(a.out, "w") as f:
        for row in (judge_items if a.judge else grade_items)(obj, items):
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
