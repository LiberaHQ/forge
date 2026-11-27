"""Dataset format check, shared by the CLI (before upload) and the API (finalize).

Training rows: a chat example {"messages": [{"role": ..., "content": ...}, ...]} or a prompt with an
answer {"prompt": ..., "completion" | "answer": ...}.

Eval rows (tasks) may also be just {"prompt": ...}, or AC2-style {"input": [messages], "env_params": {...},
"grader_params": {...}}: the environment gets env_params, the grader gets grader_params."""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

ROLES = {"system", "user", "assistant", "tool"}


class BadLine(ValueError):
    def __init__(self, line: int, reason: str):
        super().__init__(f"line {line}: {reason}" if line else reason)
        self.line = line


def _check_messages(msgs: object, n: int, field: str = "messages") -> None:
    if not isinstance(msgs, list) or not msgs:
        raise BadLine(n, f"'{field}' must be a non-empty list")
    for i, m in enumerate(msgs):
        if not isinstance(m, dict) or m.get("role") not in ROLES:
            raise BadLine(n, f"{field}[{i}] needs a role of {sorted(ROLES)}")
        if not isinstance(m.get("content"), str):
            raise BadLine(n, f"{field}[{i}] needs text 'content'")


def check_row(row: object, n: int, kind: str = "train") -> None:
    if not isinstance(row, dict):
        raise BadLine(n, "not a JSON object")
    for k in ("env_params", "grader_params"):
        if k in row and not isinstance(row[k], dict):
            raise BadLine(n, f"'{k}' must be an object")
    if kind == "eval":
        if "input" in row:
            _check_messages(row["input"], n, "input")
            return
        if "messages" in row:
            _check_messages(row["messages"], n)
            return
        if isinstance(row.get("prompt"), str):
            return
        raise BadLine(n, "an eval task needs 'prompt', 'messages' or 'input'")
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
    if isinstance(row.get("prompt"), str) and isinstance(row.get("hint"), str):
        return  # OPSD: the model learns to answer as if it had the hint
    if isinstance(row.get("input", row.get("prompt")), str) and (
        isinstance(row.get("label"), str) or isinstance(row.get("probs"), dict)
    ):
        if isinstance(row.get("probs"), dict) and not all(isinstance(v, int | float) for v in row["probs"].values()):
            raise BadLine(n, "'probs' must map labels to numbers")
        return  # decision model: a hard label, or target probabilities per label
    raise BadLine(
        n, "needs 'messages', 'prompt' with 'completion'/'answer'/'hint', or 'input' with 'label'/'probs'"
    )


def validate_lines(lines: Iterable[str | bytes], kind: str = "train") -> int:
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
        check_row(row, n, kind)
        count += 1
    if count == 0:
        raise BadLine(0, "the file has no rows")
    return count


def validate(path: Path, kind: str = "train") -> int:
    with path.open("rb") as f:
        return validate_lines(f, kind)
