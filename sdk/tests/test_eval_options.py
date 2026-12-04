"""pass@k samples, retries, on_error, group grading and length-penalty graders."""

import itertools

import pytest

from ancore_sdk import Agent, Environment, Grade, Grader, Trace, run_eval
from ancore_sdk.judges import BinaryLengthPenaltyGrader, ScalarLengthPenaltyGrader
from ancore_sdk.runner import EvalAborted


class Env(Environment):
    def reset(self, task):
        return task["q"]

    def step(self, action, trace):
        return None, True


def agent_saying(answers):
    it = itertools.cycle(answers)

    class A(Agent):
        def act(self, obs, trace):
            a = next(it)
            if a == "boom":
                raise RuntimeError("model down")
            trace.add_message("assistant", a)
            return a

    return A


class Exact(Grader):
    def grade(self, trace, params):
        return Grade(1.0 if trace.last_assistant.strip().startswith("yes") else 0.0, "")


TASKS = [{"id": "t1", "q": "?"}, {"id": "t2", "q": "?"}]


def test_samples_and_pass_at_k():
    # per task, 3 samples: t1 gets yes,no,no ; t2 gets no,no,no ... cycle of 6 answers
    A = agent_saying(["yes", "no", "no", "no", "no", "no"])
    r = run_eval(TASKS, lambda: A(None), Env, Exact, concurrency=1, num_samples=3)
    s = r.summary()
    assert s["tasks"] == 2 and s["samples"] == 6 and s["pass_at_3"] == 0.5
    assert {t.task_id for t in r.traces} == {"t1#0", "t1#1", "t1#2", "t2#0", "t2#1", "t2#2"}


def test_retries_and_on_error():
    A = agent_saying(["boom", "yes"])
    r = run_eval(TASKS[:1], lambda: A(None), Env, Exact, concurrency=1, max_retries=1)
    assert r.traces[0].score == 1.0 and r.traces[0].metadata["attempts"] == 2 and r.summary()["retried"] == 1
    B = agent_saying(["boom"])
    assert run_eval(TASKS[:1], lambda: B(None), Env, Exact, concurrency=1).errors == 1
    with pytest.raises(EvalAborted):
        run_eval(TASKS[:1], lambda: B(None), Env, Exact, concurrency=1, on_error="raise")


def _trace(text):
    return Trace(
        task_id="t", task={}, messages=[{"role": "user", "content": "?"}, {"role": "assistant", "content": text}]
    )


def test_length_penalty_graders():
    inner = {"class": "ancore_sdk.judges:RepetitionGrader", "config": {"min_words": 1, "n": 1}}
    g = BinaryLengthPenaltyGrader(grader=inner, unit="words", strength=1.0, concavity=1.0, pass_threshold=0.5)
    texts = ["one two", "one two three four", "nope nope nope nope"]
    traces = [_trace(t) for t in texts]
    base = [g.grade(t, {}) for t in traces]
    assert [x.score for x in base] == [1.0, 1.0, 0.0]  # the looping answer fails
    out = g.grade_group(traces, {}, base)
    assert out[0].score == 1.0 and out[1].score == 0.0 and out[2].score == 0.0  # twice as long: -100%
    s = ScalarLengthPenaltyGrader(grader=inner, unit="words", strength=0.5, concavity=1.0, pass_threshold=0.5)
    out = s.grade_group(traces[:2], {}, [s.grade(t, {}) for t in traces[:2]])
    assert out[1].score == pytest.approx(0.5)


def test_group_grading_in_eval():
    A = agent_saying(["yes", "yes yes yes yes"])
    inner = {"class": "test_eval_options:Exact"}

    def make():
        return ScalarLengthPenaltyGrader(grader=inner, unit="words", strength=0.5, concavity=1.0)

    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent))
    r = run_eval(TASKS[:1], lambda: A(None), Env, make, concurrency=1, num_samples=2)
    assert sorted(t.score for t in r.traces) == [pytest.approx(0.0), 1.0]
