"""Runs episodes: environment + agent (+ simulated user) until done, then the grader scores the trace."""

from __future__ import annotations

import time
import traceback
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from .base import Agent, Environment, Grader, SimulatedUser
from .trace import Trace


def _err(where: str, e: BaseException) -> str:
    return f"{where}: {e.__class__.__name__}: {e}\n" + "".join(traceback.format_tb(e.__traceback__)[-3:])


def run_episode(
    task: dict[str, Any],
    task_id: str,
    agent: Agent,
    env: Environment,
    grader: Grader,
    user: SimulatedUser | None = None,
    max_turns: int = 10,
) -> Trace:
    """Never raises: agent, environment and grader errors end up in trace.error with score 0."""
    trace = Trace(task_id=task_id, task=task)
    t0 = time.time()
    try:
        obs = env.reset(task)
        trace.observations.append(obs)
        for _ in range(max_turns):
            action = agent.act(obs, trace)
            obs, done = env.step(action, trace)
            trace.observations.append(obs)
            if done:
                break
            if obs is None and user is not None:  # environment hands the turn to the user
                obs = user.reply(trace)
                if obs is None:
                    break
        else:
            trace.metadata["hit_max_turns"] = True
    except Exception as e:  # noqa: BLE001 - a broken episode must not stop the eval
        trace.error = _err("episode", e)
    try:
        g = grader.grade(trace, task)
        trace.score = max(0.0, min(1.0, float(g.score)))
        trace.explanation = g.explanation
    except Exception as e:  # noqa: BLE001
        trace.score, trace.explanation = 0.0, "grader failed"
        trace.error = (trace.error + "\n" if trace.error else "") + _err("grader", e)
    if trace.error and trace.score is None:
        trace.score = 0.0
    trace.seconds = round(time.time() - t0, 3)
    return trace


@dataclass
class EvalResult:
    traces: list[Trace]
    pass_threshold: float

    @property
    def mean_score(self) -> float:
        return sum(t.score or 0 for t in self.traces) / max(1, len(self.traces))

    @property
    def pass_rate(self) -> float:
        return sum((t.score or 0) >= self.pass_threshold for t in self.traces) / max(1, len(self.traces))

    @property
    def errors(self) -> int:
        return sum(t.error is not None for t in self.traces)

    def summary(self) -> dict[str, Any]:
        return {
            "tasks": len(self.traces),
            "mean_score": round(self.mean_score, 4),
            "pass_rate": round(self.pass_rate, 4),
            "errors": self.errors,
        }


def run_eval(
    tasks: Iterable[dict[str, Any]],
    make_agent: Callable[[], Agent],
    make_env: Callable[[], Environment],
    make_grader: Callable[[], Grader],
    make_user: Callable[[], SimulatedUser] | None = None,
    concurrency: int = 4,
    max_turns: int = 10,
    pass_threshold: float = 1.0,
    on_trace: Callable[[Trace], None] | None = None,
) -> EvalResult:
    """Fresh agent/environment/grader per episode, so classes may keep per-episode state."""
    tasks = list(tasks)

    def one(i: int) -> Trace:
        task = tasks[i]
        tid = str(task.get("id", i))
        t = run_episode(
            task, tid, make_agent(), make_env(), make_grader(), make_user() if make_user else None, max_turns
        )
        if on_trace:
            on_trace(t)
        return t

    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        traces = list(pool.map(one, range(len(tasks))))
    return EvalResult(traces=traces, pass_threshold=pass_threshold)
