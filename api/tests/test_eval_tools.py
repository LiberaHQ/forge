"""Regrade, resume, judges, and AC2-style tasks."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from test_eval_runs import EvalGPU, _eval_setup, fake_model_server  # noqa: F401
from test_worker import SETTINGS, queued_run  # noqa: F401

from ancore_api import db
from ancore_api.models import EvalScore
from ancore_common.bundle import make_bundle
from ancore_common.jsonl import BadLine, validate_lines
from ancore_sdk import Trace
from ancore_sdk.judges import LLMJudge, MeanGrader, RepetitionGrader, repetition_score
from ancore_worker.runner import Runner, claim_next

MATH = Path(__file__).resolve().parents[2] / "examples" / "math"


def _finished_eval(client, h, tmp_path, port):
    ev = _eval_setup(client, h)
    rid = claim_next()
    assert Runner(EvalGPU(tmp_path, port), SETTINGS, sleep=lambda s: None).execute(rid).value == "succeeded"
    return ev


def test_regrade_saved_traces_without_the_model(client, queued_run, tmp_path, fake_model_server):  # noqa: F811
    train, h = queued_run
    client.post(f"/v1/runs/{train['id']}/cancel", headers=h)
    port, seen = fake_model_server
    ev = _finished_eval(client, h, tmp_path, port)
    asked = len(seen)
    blob, sha, _ = make_bundle(MATH)
    pid = ev["project_id"]
    b = client.post(f"/v1/projects/{pid}/bundles", json={"sha256": sha}, headers=h).json()
    spec = {"source_run": ev["id"], "grader": "math", "bundle": b["key"], "pass_threshold": 0.5}
    g = client.post(f"/v1/projects/{pid}/runs", json={"kind": "grade", "spec": spec}, headers=h)
    assert g.status_code == 201, g.text
    rid = claim_next()
    assert Runner(EvalGPU(tmp_path, port), SETTINGS, sleep=lambda s: None).execute(rid).value == "succeeded"
    assert len(seen) == asked  # no model calls
    r = client.get(f"/v1/runs/{rid}", headers=h).json()
    assert r["result"]["tasks"] == 5 and r["result"]["mean_score"] == 0.2
    traces = client.get(f"/v1/runs/{rid}/traces", headers=h).json()["traces"]
    assert traces[0]["regraded_from"] == ev["id"]
    bad = client.post(
        f"/v1/projects/{pid}/runs", json={"kind": "grade", "spec": {**spec, "source_run": train["id"]}}, headers=h
    )
    assert bad.status_code == 422


def test_resume_reruns_only_errored_tasks(client, queued_run, tmp_path, fake_model_server):  # noqa: F811
    train, h = queued_run
    client.post(f"/v1/runs/{train['id']}/cancel", headers=h)
    port, _ = fake_model_server
    ev = _finished_eval(client, h, tmp_path, port)
    assert client.post(f"/v1/runs/{ev['id']}/resume", headers=h).status_code == 409  # nothing failed
    with db.SessionLocal() as s:  # pretend tasks 2 and 4 timed out
        for row in s.query(EvalScore).filter(EvalScore.run_id == ev["id"], EvalScore.task_id.in_(["2", "4"])):
            row.error = "episode: timed out"
        s.commit()
    child = client.post(f"/v1/runs/{ev['id']}/resume", headers=h).json()
    assert child["spec"]["task_ids"] == ["2", "4"] and child["spec"]["from_run"] == ev["id"]
    rid = claim_next()
    assert Runner(EvalGPU(tmp_path / "2", port), SETTINGS, sleep=lambda s: None).execute(rid).value == "succeeded"
    scores = client.get(f"/v1/runs/{rid}/scores", headers=h).json()
    assert [s["task_id"] for s in scores] == ["2", "4"]


def test_repetition_grader():
    loop = "He was in the middle of a fight. " * 6
    good = (
        "The lighthouse keeper read the letter twice, then climbed the stairs to watch the storm roll in from the east."
    )
    assert repetition_score(loop) < 0.3 < 0.95 < repetition_score(good)
    g = RepetitionGrader(min_words=5)
    assert g.grade(Trace("1", {}, messages=[{"role": "assistant", "content": good}]), {}).score > 0.95
    assert (
        RepetitionGrader().grade(Trace("1", {}, messages=[{"role": "assistant", "content": "too short"}]), {}).score
        == 0
    )


@pytest.fixture
def judge_server():
    asked = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            asked.append((self.headers.get("Authorization"), body["messages"][0]["content"]))
            out = json.dumps({"choices": [{"message": {"content": "Vivid and on topic.\nScore: 7"}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/v1", asked
    srv.shutdown()


def test_llm_judge_and_mean(judge_server, monkeypatch):
    url, asked = judge_server
    monkeypatch.setenv("JUDGE_API_KEY", "k123")
    j = LLMJudge(base_url=url, model="judge", api_key_env="JUDGE_API_KEY", rubric="Be a good story")
    t = Trace(
        "1",
        {},
        messages=[{"role": "user", "content": "Write about rain"}, {"role": "assistant", "content": "Rain fell."}],
    )
    g = j.grade(t, {"reference": "a story about rain"})
    assert g.score == 0.7 and "judge 7/10" in g.explanation
    assert asked[0][0] == "Bearer k123" and "Be a good story" in asked[0][1] and "REFERENCE ANSWER" in asked[0][1]
    m = MeanGrader(
        graders=[
            {"class": "ancore_sdk.judges:RepetitionGrader", "config": {"min_words": 1}},
            {"class": "ancore_sdk.judges:LLMJudge", "config": {"base_url": url, "model": "j"}},
        ]
    )
    assert m.grade(t, {}).score == pytest.approx((1.0 + 0.7) / 2)


def test_eval_tasks_accept_ac2_style_rows():
    rows = [
        json.dumps({"input": [{"role": "user", "content": "hi"}], "grader_params": {"answer": 3}}),
        json.dumps({"prompt": "only a prompt"}),
    ]
    assert validate_lines(rows, "eval") == 2
    with pytest.raises(BadLine, match="completion"):
        validate_lines([rows[1]], "train")  # training still needs an answer
    with pytest.raises(BadLine, match="grader_params"):
        validate_lines([json.dumps({"prompt": "x", "grader_params": 5})], "eval")
