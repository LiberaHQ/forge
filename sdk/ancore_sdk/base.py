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

    # Optional: score several answers to the same task together (GRPO groups, or evals with samples > 1).
    # Return one Grade per trace; `grades` are this grader's own per-answer grades, already computed.
    # def grade_group(self, traces: list[Trace], params: dict, grades: list[Grade]) -> list[Grade]: ...


class Hinter(ABC):
    """Guidance only a teacher sees (OPSD): a reference answer, a rule, a plan. hint(task) -> text."""

    def __init__(self, **config: Any):
        self.config = config

    @abstractmethod
    def hint(self, task: dict[str, Any]) -> str: ...


class Judge(ABC):
    """Structured annotations for a trace (labels, not a single score), e.g.
    {"hallucinated": "no", "tone": "friendly", "followed_policy": "yes"}. Used by ancore judge run."""

    def __init__(self, **config: Any):
        self.config = config

    @abstractmethod
    def annotate(self, trace: Trace, params: dict[str, Any]) -> dict[str, Any]: ...


class Orchestrator(ABC):
    """Custom rollout control flow: replaces the default reset -> act -> step loop of an episode.
    Fill in the trace (messages, observations, metadata); the grader runs afterwards as usual.
    Example: let two agents debate, retry with feedback, or run a planner then an executor."""

    def __init__(self, **config: Any):
        self.config = config

    @abstractmethod
    def run(
        self,
        task: dict[str, Any],
        agent: Agent,
        env: Environment,
        user: SimulatedUser | None,
        trace: Trace,
    ) -> None: ...


class SimulatedUser(ABC):
    def __init__(self, model: ChatModel | None = None, **config: Any):
        self.model = model
        self.config = config

    @abstractmethod
    def reply(self, trace: Trace) -> str | None: ...
