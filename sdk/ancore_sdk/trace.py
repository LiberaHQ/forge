"""A Trace records everything that happened in one episode, so a score can always be explained."""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class ModelCall:
    model: str
    seconds: float
    prompt_tokens: int = 0
    completion_tokens: int = 0
    error: str | None = None


@dataclass
class Trace:
    task_id: str
    task: dict[str, Any]
    messages: list[dict[str, Any]] = field(default_factory=list)  # chat messages, in order
    tool_calls: list[dict[str, Any]] = field(default_factory=list)  # {"name", "arguments", "result"}
    model_calls: list[ModelCall] = field(default_factory=list)
    observations: list[Any] = field(default_factory=list)
    score: float | None = None
    explanation: str = ""
    error: str | None = None  # anything that went wrong (agent, environment or grader)
    started: float = field(default_factory=time.time)
    seconds: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)

    def add_message(self, role: str, content: str, **extra: Any) -> None:
        self.messages.append({"role": role, "content": content, **extra})

    def add_tool_call(self, name: str, arguments: Any, result: Any) -> None:
        self.tool_calls.append({"name": name, "arguments": arguments, "result": result})

    @property
    def last_assistant(self) -> str:
        return next((m["content"] for m in reversed(self.messages) if m["role"] == "assistant"), "")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
