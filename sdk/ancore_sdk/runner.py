"""Runs episodes: environment + agent (+ simulated user) until done, then the grader scores the trace."""

from __future__ import annotations

import time
import traceback
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from dataclasses import dataclass
from typing import Any

from .base import Agent, Environment, Grader, Orchestrator, SimulatedUser
from .trace import Trace


class _Done(Exception):
    """An orchestrator finished the episode."""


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
    orchestrator: Orchestrator | None = None,
) -> Trace:
    """Never raises: agent, environment and grader errors end up in trace.error with score 0."""
    from . import tracing

    trace = Trace(task_id=task_id, task=task)
    token = tracing.set_current(trace)
    t0 = time.time()
    if "env" in getattr(type(agent), "__annotations__", {}) or hasattr(type(agent), "env"):
        agent.env = env  # tool-using agents call the environment's tools
    try:
        if orchestrator is not None:
            orchestrator.run(task, agent, env, user, trace)
            raise _Done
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
    except _Done:
        pass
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
    trace.metadata.pop("_t0", None)
    tracing.set_current(None) if token is None else tracing._current.reset(token)
    return trace


class EvalAborted(RuntimeError):
    """on_error="raise": the first errored episode stops the eval."""


@dataclass
class EvalResult:
    traces: list[Trace]
    pass_threshold: float
    num_samples: int = 1

    @property
    def mean_score(self) -> float:
        return sum(t.score or 0 for t in self.traces) / max(1, len(self.traces))

    @property
    def pass_rate(self) -> float:
        return sum((t.score or 0) >= self.pass_threshold for t in self.traces) / max(1, len(self.traces))

    @property
    def errors(self) -> int:
        return sum(t.error is not None for t in self.traces)

    def pass_at_k(self) -> float:
        """Share of tasks where at least one of the samples passed."""
        by_task: dict[str, bool] = {}
        for t in self.traces:
            key = str(t.metadata.get("task", t.task_id))
            by_task[key] = by_task.get(key, False) or (t.score or 0) >= self.pass_threshold
        return sum(by_task.values()) / max(1, len(by_task))

    def summary(self) -> dict[str, Any]:
        out = {
            "tasks": len({str(t.metadata.get("task", t.task_id)) for t in self.traces}),
            "mean_score": round(self.mean_score, 4),
            "pass_rate": round(self.pass_rate, 4),
            "errors": self.errors,
        }
        if self.num_samples > 1:
            out.update(samples=len(self.traces), num_samples=self.num_samples)
            out[f"pass_at_{self.num_samples}"] = round(self.pass_at_k(), 4)
        retried = sum(t.metadata.get("attempts", 1) > 1 for t in self.traces)
        if retried:
            out["retried"] = retried
        return out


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
    num_samples: int = 1,
    max_retries: int = 0,
    on_error: str = "record",
    make_orchestrator: Callable[[], Orchestrator] | None = None,
) -> EvalResult:
    """Fresh agent/environment/grader per episode, so classes may keep per-episode state.
    An episode that passes episode_timeout seconds scores 0 with a timeout error.

    num_samples: answers per task (pass@k; with a grader that has grade_group they are scored together).
    max_retries: rerun an episode that errored (model/env/agent failures), up to this many times.
    on_error: "record" keeps going and records the error; "raise" stops at the first error (EvalAborted)."""
    from .groups import grade_group

    tasks = list(tasks)
    k = max(1, num_samples)
    jobs = [(i, j) for i in range(len(tasks)) for j in range(k)]

    def one(i: int, j: int) -> Trace:
        task = tasks[i]
        tid = str(task.get("id", i))
        for attempt in range(max_retries + 1):
            t = run_episode(
                task,
                tid if k == 1 else f"{tid}#{j}",
                make_agent(),
                make_env(),
                make_grader(),
                make_user() if make_user else None,
                max_turns,
                make_orchestrator() if make_orchestrator else None,
            )
            t.metadata.update(task=tid, sample=j, attempts=attempt + 1)
            if not t.error:
                break
        return t

    pool = ThreadPoolExecutor(max_workers=max(1, concurrency))
    futures = [pool.submit(one, i, j) for i, j in jobs]
    traces: list[Trace] = []
    group: list[Trace] = []
    group_grader = make_grader() if k > 1 and hasattr(make_grader(), "grade_group") else None
    deadline_start = time.time()
    try:
        for n, fut in enumerate(futures):
            i, j = jobs[n]
            try:
                # Tasks run in parallel, so each one's deadline counts from when the eval began,
                # plus one timeout per wave of `concurrency` tasks before it.
                wait = None
                if episode_timeout:
                    wave = n // max(1, concurrency) + 1
                    wait = max(0.0, deadline_start + wave * episode_timeout - time.time())
                t = fut.result(timeout=wait)
            except FuturesTimeout:
                task = tasks[i]
                tid = str(task.get("id", i))
                t = Trace(
                    task_id=tid if k == 1 else f"{tid}#{j}",
                    task=task,
                    score=0.0,
                    explanation="timed out",
                    error=f"episode: timed out after {episode_timeout:g}s",
                )
                t.metadata.update(task=tid, sample=j)
            if t.error and on_error == "raise":
                raise EvalAborted(f"task {t.task_id} errored: {t.error.splitlines()[0]}")
            group.append(t)
            if j < k - 1:
                continue
            if group_grader is not None:  # score this task's samples together (e.g. length penalties)
                params = {**tasks[i], **(tasks[i].get("grader_params") or {})}
                grades = grade_group(group_grader, group, params)
                for tr, g in zip(group, grades, strict=True):
                    if not tr.error:
                        tr.score, tr.explanation = max(0.0, min(1.0, float(g.score))), g.explanation
            for tr in group:
                if on_trace:
                    on_trace(tr)
                traces.append(tr)
            group = []
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return EvalResult(traces=traces, pass_threshold=pass_threshold, num_samples=k)
