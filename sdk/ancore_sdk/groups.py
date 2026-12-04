"""Grading several answers to one task together (GRPO groups, evals with several samples per task)."""

from __future__ import annotations

from typing import Any

from .base import Grade, Grader
from .trace import Trace


def grade_one(grader: Grader, trace: Trace, params: dict[str, Any]) -> Grade:
    try:
        g = grader.grade(trace, params)
        return Grade(float(g.score), g.explanation)
    except Exception as e:  # noqa: BLE001 - a grader crash is a zero, not a dead run
        return Grade(0.0, f"grader error: {e.__class__.__name__}: {e}")


def grade_group(grader: Grader, traces: list[Trace], params: dict[str, Any]) -> list[Grade]:
    grades = [grade_one(grader, t, params) for t in traces]
    fn = getattr(grader, "grade_group", None)
    if fn is None or len(traces) < 2:
        return grades
    try:
        out = fn(traces, params, grades)
    except Exception as e:  # noqa: BLE001
        return [Grade(g.score, f"{g.explanation} (group grading failed: {e})") for g in grades]
    if len(out) != len(traces):
        raise ValueError("grade_group must return one Grade per trace")
    return out


def grade_all(grader: Grader, traces: list[Trace], tasks: list[dict], group_size: int) -> list[Grade]:
    """Consecutive runs of group_size traces belong to one task (GRPO's layout)."""
    out: list[Grade] = []
    for i in range(0, len(traces), max(1, group_size)):
        chunk = traces[i : i + group_size]
        out.extend(grade_group(grader, chunk, tasks[i]))
    return out
