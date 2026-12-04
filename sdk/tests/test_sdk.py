import json
import re
import sys
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from ancore_sdk import AncoreProject, ChatModel, Grade, Grader, ProjectError, run_eval

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "math"
sys.path.insert(0, str(EXAMPLE))
from math_example import MathAgent, MathEnvironment, MathGrader, final_number  # noqa: E402

TASKS = [json.loads(ln) for ln in (EXAMPLE / "tasks.jsonl").read_text().splitlines()]


def fake_endpoint(answer_for):
    """An OpenAI-style endpoint that answers each question with answer_for(question)."""

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        question = body["messages"][-1]["content"]
        text = answer_for(question)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": text}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        )

    return httpx.MockTransport(handler)


ANSWERS = {t["prompt"]: t["answer"] for t in TASKS}


def model(answer_for):
    return ChatModel("http://fake/v1", "fake", transport=fake_endpoint(answer_for))


@pytest.mark.parametrize(
    "text, want",
    [
        ("so 3+4 = 7.\nAnswer: 7", 7),
        ("Answer: $1,200", 1200),
        ("the result is \\boxed{42}", 42),
        ("first 5 then 9", 9),
        ("Answer: -4", -4),
        ("no idea", None),
    ],
)
def test_final_number(text, want):
    assert final_number(text) == want


def test_perfect_model_scores_one():
    m = model(lambda q: f"Let me think.\nAnswer: {ANSWERS[q]}")
    r = run_eval(TASKS, lambda: MathAgent(m), MathEnvironment, MathGrader, concurrency=8)
    assert r.summary() == {"tasks": 30, "mean_score": 1.0, "pass_rate": 1.0, "errors": 0}
    t = r.traces[0]
    assert [x["role"] for x in t.messages] == ["system", "user", "assistant"]
    assert t.model_calls[0].completion_tokens == 5 and "correct" in t.explanation


def test_wrong_answers_score_zero_with_explanation():
    m = model(lambda q: "Answer: 99999")
    r = run_eval(TASKS[:3], lambda: MathAgent(m), MathEnvironment, MathGrader)
    assert r.mean_score == 0 and "expected" in r.traces[0].explanation


def test_crashing_grader_scores_zero_but_run_finishes():
    class Broken(Grader):
        def grade(self, trace, params):
            raise RuntimeError("boom")

    m = model(lambda q: "Answer: 1")
    r = run_eval(TASKS[:4], lambda: MathAgent(m), MathEnvironment, Broken)
    assert len(r.traces) == 4 and r.errors == 4
    assert all(t.score == 0 and "grader: RuntimeError: boom" in t.error for t in r.traces)


def test_model_errors_are_recorded():
    def handler(request):
        return httpx.Response(500, text="overloaded")

    m = ChatModel("http://fake/v1", "fake", transport=httpx.MockTransport(handler))
    r = run_eval(TASKS[:2], lambda: MathAgent(m), MathEnvironment, MathGrader)
    assert r.mean_score == 0 and "HTTP 500" in r.traces[0].error
    assert r.traces[0].model_calls[0].error


def test_format_weight_partial_credit():
    m = model(lambda q: f"it is {ANSWERS[q]}")
    r = run_eval(TASKS[:2], lambda: MathAgent(m), MathEnvironment, lambda: MathGrader(format_weight=0.2))
    assert r.mean_score == pytest.approx(0.8)


def test_project_registry():
    p = AncoreProject(EXAMPLE / "ancore.yaml")
    g = p.get("graders", "math").make()
    assert isinstance(g, MathGrader) and g.config["tolerance"] == 1e-6
    with pytest.raises(ProjectError, match="no agent named 'nope'"):
        p.get("agents", "nope")


def test_bad_project_file(tmp_path):
    f = tmp_path / "ancore.yaml"
    f.write_text("graders:\n  x: not_a_ref\n")
    with pytest.raises(ProjectError, match="module:Class"):
        AncoreProject(f)


def test_cli_eval_local(tmp_path, monkeypatch):
    import ancore_cli.evals as ev
    from ancore_cli.main import app

    real = ev.ChatModel
    monkeypatch.setattr(
        ev,
        "ChatModel",
        lambda *a, **k: real(
            *a, transport=fake_endpoint(lambda q: f"Answer: {ANSWERS[q] if 'muffins' in q else 0}"), **k
        ),
    )
    out = tmp_path / "traces.jsonl"
    r = CliRunner().invoke(
        app,
        [
            "eval",
            "local",
            "--project",
            str(EXAMPLE / "ancore.yaml"),
            "--agent",
            "math",
            "--env",
            "math",
            "--grader",
            "math",
            "--dataset",
            str(EXAMPLE / "tasks.jsonl"),
            "--base-url",
            "http://fake/v1",
            "--model",
            "m",
            "--limit",
            "5",
            "--out",
            str(out),
        ],
    )
    assert r.exit_code == 0, r.output
    assert re.search(r"mean score 0\.200", r.output)
    assert len(out.read_text().splitlines()) == 5


def test_grade_type():
    assert Grade(1.0).explanation == ""


def test_slow_episode_times_out_but_eval_finishes():
    import time

    def slow(q):
        if "muffins" in q:
            time.sleep(2)
        return f"Answer: {ANSWERS[q]}"

    m = model(slow)
    r = run_eval(TASKS[:3], lambda: MathAgent(m), MathEnvironment, MathGrader, concurrency=3, episode_timeout=0.5)
    assert len(r.traces) == 3
    assert r.traces[0].error.startswith("episode: timed out") and r.traces[1].score == 1.0
