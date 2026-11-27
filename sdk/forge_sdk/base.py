"""Subclass these in your project to define an eval (and, later, a GRPO reward).

Environment.reset(task) -> first observation
Agent.act(observation, trace) -> action          (usually one model call)
Environment.step(action, trace) -> (observation, done)
Grader.grade(trace, params) -> Grade(score 0..1, explanation)
SimulatedUser.reply(trace) -> next user message, or None to stop  (multi-turn tasks)
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from .model import ChatModel
from .trace import Trace


@dataclass
class Grade:
    score: float
    explanation: str = ""


class Agent(ABC):
    def __init__(self, model: ChatModel, **config: Any):
        self.model = model
        self.config = config

    @abstractmethod
    def act(self, observation: Any, trace: Trace) -> Any: ...


class Environment(ABC):
    def __init__(self, **config: Any):
        self.config = config

    @abstractmethod
    def reset(self, task: dict[str, Any]) -> Any: ...

    @abstractmethod
    def step(self, action: Any, trace: Trace) -> tuple[Any, bool]: ...


class Grader(ABC):
    def __init__(self, **config: Any):
        self.config = config

    @abstractmethod
    def grade(self, trace: Trace, params: dict[str, Any]) -> Grade: ...


class SimulatedUser(ABC):
    def __init__(self, model: ChatModel | None = None, **config: Any):
        self.model = model
        self.config = config

    @abstractmethod
    def reply(self, trace: Trace) -> str | None: ...
