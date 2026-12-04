"""The Python client against the real API app (in-process)."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ancore_api.main import app
from ancore_sdk import AncoreError, Client

MATH = Path(__file__).resolve().parents[2] / "examples" / "math"


@pytest.fixture
def fc(make_user):
    key = make_user()["Authorization"].removeprefix("Bearer ")
    return Client(api_url="http://testserver", api_key=key, http_client=TestClient(app))


def test_client_end_to_end(fc):
    fc.projects.create("demo")
    assert fc.projects.create("demo")["name"] == "demo"  # idempotent
    ds = fc.datasets.create("demo", "math-eval", kind="eval")
    d = fc.datasets.add_tasks(
        ds,
        [
            {"id": "1", "prompt": "2+2?", "grader_params": {"answer": 4}},
            {"id": "2", "input": [{"role": "user", "content": "3+3?"}], "grader_params": {"answer": 6}},
        ],
    )
    assert d["status"] == "ready" and d["row_count"] == 2
    assert fc.datasets.preview(ds, 1)[0]["id"] == "1"
    run = fc.eval.run(
        "demo",
        agent="math",
        env="math",
        grader="math",
        dataset="math-eval",
        model="Qwen/Qwen3-0.6B",
        project_file=MATH / "ancore.yaml",
        limit=2,
    )
    assert run["kind"] == "eval" and run["spec"]["bundle"].startswith("bundles/")
    assert fc.runs.get(run["id"])["status"] == "queued"
    assert [r["id"] for r in fc.runs.list("demo", kind="eval")] == [run["id"]]
    assert fc.runs.stop(run["id"])["status"] == "cancelled"
    assert fc.runs.wait(run["id"], poll=0)["status"] == "cancelled"
    t = fc.train.run("demo", "Qwen/Qwen3-0.6B", "math-eval", spec={"max_steps": 5})
    assert t["spec"]["max_steps"] == 5


def test_client_errors_are_clear(fc):
    with pytest.raises(AncoreError, match="project 'nope' not found"):
        fc.datasets.list("nope")
    fc.projects.create("p")
    bad = fc.datasets.create("p", "bad", kind="train")
    with pytest.raises(AncoreError, match="dataset rejected"):
        fc.datasets.add_tasks(bad, [{"prompt": "no answer"}])
