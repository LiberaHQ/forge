"""Structured judges on saved traces, multi-set evals and samples through the worker, and tracing spans."""

import json

from test_eval_runs import EvalGPU, _eval_setup, fake_model_server  # noqa: F401
from test_worker import SETTINGS, queued_run  # noqa: F401

from ancore_common.bundle import make_bundle
from ancore_sdk import Agent, Environment, Grade, Grader, run_eval, tracing
from ancore_worker.runner import Runner, claim_next

JUDGE = """
from ancore_sdk import Judge

class Length(Judge):
    def annotate(self, trace, params):
        n = len(trace.last_assistant.split())
        return {"long": "yes" if n > 3 else "no", "words": n}
"""


def test_judge_annotates_saved_traces(client, queued_run, tmp_path, fake_model_server):  # noqa: F811
    train, h = queued_run
    client.post(f"/v1/runs/{train['id']}/cancel", headers=h)
    port, seen = fake_model_server
    ev = _eval_setup(client, h)
    assert Runner(EvalGPU(tmp_path, port), SETTINGS, sleep=lambda s: None).execute(claim_next()).value == "succeeded"
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "judges_mod.py").write_text(JUDGE)
    (proj / "ancore.yaml").write_text("judges:\n  length: judges_mod:Length\n")
    blob, sha, _ = make_bundle(proj)
    pid = ev["project_id"]
    b = client.post(f"/v1/projects/{pid}/bundles", json={"sha256": sha}, headers=h).json()
    client.put(b["upload_url"].replace("http://testserver", ""), content=blob)
    spec = {"source_run": ev["id"], "judge": "length", "bundle": b["key"]}
    assert client.post(f"/v1/projects/{pid}/runs", json={"kind": "judge", "spec": spec}, headers=h).status_code == 201
    asked = len(seen)
    rid = claim_next()
    assert Runner(EvalGPU(tmp_path, port), SETTINGS, sleep=lambda s: None).execute(rid).value == "succeeded"
    assert len(seen) == asked
    r = client.get(f"/v1/runs/{rid}", headers=h).json()
    assert r["result"]["tasks"] == 5 and sum(r["result"]["labels"]["long"].values()) == 5
    assert "words" in r["result"]["means"]
    scores = client.get(f"/v1/runs/{rid}/scores", headers=h).json()
    assert all(s["annotations"]["long"] in ("yes", "no") for s in scores)


def test_eval_with_two_sets_and_samples(client, queued_run, tmp_path, fake_model_server):  # noqa: F811
    train, h = queued_run
    client.post(f"/v1/runs/{train['id']}/cancel", headers=h)
    port, _ = fake_model_server
    ev = _eval_setup(client, h, extra={"num_samples": 2, "sets": [{"name": "a"}, {"name": "b", "limit": 2}]})
    rid = claim_next()
    assert Runner(EvalGPU(tmp_path, port), SETTINGS, sleep=lambda s: None).execute(rid).value == "succeeded"
    r = client.get(f"/v1/runs/{ev['id']}", headers=h).json()
    assert set(r["result"]["sets"]) == {"a", "b"}
    assert r["result"]["sets"]["a"]["samples"] == 10 and r["result"]["sets"]["b"]["samples"] == 4
    assert "pass_at_2" in r["result"]["sets"]["a"]
    ids = [s["task_id"] for s in client.get(f"/v1/runs/{ev['id']}/scores", headers=h).json()]
    assert len(ids) == 14 and any(i.startswith("a/") and "#1" in i for i in ids)


def test_tracing_spans_and_annotations():
    class A(Agent):
        def act(self, obs, trace):
            with tracing.span("plan", step=1):
                with tracing.span("lookup"):
                    pass
            tracing.annotate("confidence", 0.9)
            trace.add_message("assistant", "ok")
            return "ok"

    class E(Environment):
        def reset(self, task):
            return "q"

        def step(self, a, t):
            return None, True

    class G(Grader):
        def grade(self, t, p):
            return Grade(1.0)

    t = run_eval([{"id": 1}], lambda: A(None), E, G, concurrency=1).traces[0]
    spans = t.metadata["spans"]
    assert [s["name"] for s in spans] == ["plan", "lookup"] and spans[1]["parent"] == spans[0]["id"]
    assert spans[0]["attributes"] == {"step": 1} and spans[0]["seconds"] >= 0
    assert t.metadata["annotations"] == {"confidence": 0.9} and "_t0" not in t.metadata
    json.dumps(t.to_dict())
