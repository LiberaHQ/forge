"""Dataset format check, shared by the CLI (before upload) and the API (finalize).

Each line must be either a chat example {"messages": [{"role": ..., "content": ...}, ...]}
or a prompt with an answer {"prompt": ..., "completion" | "answer": ...}."""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

ROLES = {"system", "user", "assistant", "tool"}


class BadLine(ValueError):
    def __init__(self, line: int, reason: str):
        super().__init__(f"line {line}: {reason}" if line else reason)
        self.line = line


def check_row(row: object, n: int) -> None:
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


def validate_lines(lines: Iterable[str | bytes]) -> int:
    """Returns the row count, or raises BadLine at the first problem. Blank lines are skipped."""
    count = 0
    for n, raw in enumerate(lines, start=1):
        if isinstance(raw, bytes):
            try:
                raw = raw.decode("utf-8")
            except UnicodeDecodeError as e:
                raise BadLine(n, "not UTF-8 text") from e
        if not raw.strip():
            continue
        try:
            row = json.loads(raw)
        except json.JSONDecodeError as e:
            raise BadLine(n, f"not valid JSON ({e.msg})") from e
        check_row(row, n)
        count += 1
    if count == 0:
        raise BadLine(0, "the file has no rows")
    return count


def validate(path: Path) -> int:
    with path.open("rb") as f:
        return validate_lines(f)
