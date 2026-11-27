"""Runs episodes: environment + agent (+ simulated user) until done, then the grader scores the trace."""

from __future__ import annotations

import time
import traceback
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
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
        g = grader.grade(trace, {**task, **(task.get("grader_params") or {})})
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
    episode_timeout: float | None = None,
) -> EvalResult:
    """Fresh agent/environment/grader per episode, so classes may keep per-episode state.
    An episode that passes episode_timeout seconds scores 0 with a timeout error."""
    tasks = list(tasks)

    def one(i: int) -> Trace:
        task = tasks[i]
        return run_episode(
            task,
            str(task.get("id", i)),
            make_agent(),
            make_env(),
            make_grader(),
            make_user() if make_user else None,
            max_turns,
        )

    pool = ThreadPoolExecutor(max_workers=max(1, concurrency))
    futures = [pool.submit(one, i) for i in range(len(tasks))]
    traces: list[Trace] = []
    deadline_start = time.time()
    for i, fut in enumerate(futures):
        try:
            # Tasks run in parallel, so each one's deadline counts from when the eval began,
            # plus one timeout per wave of `concurrency` tasks before it.
            wait = None
            if episode_timeout:
                wave = i // max(1, concurrency) + 1
                wait = max(0.0, deadline_start + wave * episode_timeout - time.time())
            t = fut.result(timeout=wait)
        except FuturesTimeout:
            task = tasks[i]
            t = Trace(
                task_id=str(task.get("id", i)),
                task=task,
                score=0.0,
                explanation="timed out",
                error=f"episode: timed out after {episode_timeout:g}s",
            )
        if on_trace:
            on_trace(t)
        traces.append(t)
    pool.shutdown(wait=False, cancel_futures=True)
    return EvalResult(traces=traces, pass_threshold=pass_threshold)
