"""Checks a dataset file before it leaves your laptop. Each line must be either
a chat example {"messages": [{"role": ..., "content": ...}, ...]} or a prompt
with an answer {"prompt": ..., "completion" | "answer": ...}."""

from __future__ import annotations

import json
from pathlib import Path

ROLES = {"system", "user", "assistant", "tool"}


class BadLine(ValueError):
    def __init__(self, line: int, reason: str):
        super().__init__(f"line {line}: {reason}")
        self.line = line


def _check(row: object, n: int) -> None:
    if not isinstance(row, dict):
        raise BadLine(n, "not a JSON object")
    if "messages" in row:
        msgs = row["messages"]
        if not isinstance(msgs, list) or not msgs:
            raise BadLine(n, "'messages' must be a non-empty list")
        for i, m in enumerate(msgs):
            if not isinstance(m, dict) or m.get("role") not in ROLES:
                raise BadLine(n, f"message {i} needs a role of {sorted(ROLES)}")
            if not isinstance(m.get("content"), str):
                raise BadLine(n, f"message {i} needs text 'content'")
        return
    if isinstance(row.get("prompt"), str) and isinstance(row.get("completion", row.get("answer")), str | int | float):
        return
    raise BadLine(n, "needs 'messages', or 'prompt' with 'completion' or 'answer'")


def validate(path: Path) -> int:
    """Returns the row count, or raises BadLine at the first problem."""
    count = 0
    with path.open(encoding="utf-8") as f:
        for n, raw in enumerate(f, start=1):
            if not raw.strip():
                continue
            try:
                row = json.loads(raw)
            except json.JSONDecodeError as e:
                raise BadLine(n, f"not valid JSON ({e.msg})") from e
            _check(row, n)
            count += 1
    if count == 0:
        raise BadLine(0, "the file has no rows")
    return count
