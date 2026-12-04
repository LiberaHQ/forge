"""Workflows end to end with fakes: train -> eval with a gate -> approval -> promote -> deploy, plus
deployment versions that swap without downtime."""

import json

from test_deploy import ServeGPU, upstream  # noqa: F401
from test_worker import CHAT, SETTINGS, FakeGPU  # noqa: F401

from ancore_api import db
from ancore_api.models import Run, RunStatus
from ancore_api.workflows import advance
from ancore_worker.runner import Runner, claim_next
from ancore_worker.serving import ServingManager


def _project(client, make_user):
    h = make_user()
    pid = client.post("/v1/projects", json={"name": "p"}, headers=h).json()["id"]
    d = client.post(f"/v1/projects/{pid}/datasets", json={"name": "wp", "kind": "train"}, headers=h).json()
    url = client.post(f"/v1/datasets/{d['id']}/upload", headers=h).json()["url"]
    client.put(url, content="\n".join(json.dumps(CHAT) for _ in range(4)).encode())
    client.post(f"/v1/datasets/{d['id']}/finalize", headers=h)
    return h, pid


def _finish_eval(rid, score):
    with db.SessionLocal() as s:
        r = s.get(Run, rid)
        r.status, r.result = RunStatus.succeeded, {"mean_score": score, "tasks": 2}
        s.commit()


def _tick():
    with db.SessionLocal() as s:
        return advance(s)


SPEC = {
    "name": "ship",
    "steps": [
        {"name": "train", "type": "sft", "spec": {"model": "Qwen/Qwen3-0.6B", "dataset": "wp", "lora_r": 8}},
        {
            "name": "baseline",
            "type": "eval",
            "spec": {
                "agent": "a",
                "env": "e",
                "grader": "g",
                "dataset": "wp",
                "bundle": "b",
                "model": "Qwen/Qwen3-0.6B",
            },
        },
        {
            "name": "eval",
            "type": "eval",
            "spec": {
                "agent": "a",
                "env": "e",
                "grader": "g",
                "dataset": "wp",
                "bundle": "b",
                "checkpoint_id": "{{steps.train.checkpoint_id}}",
            },
            "gate": {"metric": "mean_score", "min": 0.5, "beat": "baseline"},
        },
        {"name": "ok", "type": "approval", "message": "ship it?"},
        {"name": "promote", "type": "promote", "checkpoint_id": "{{steps.train.checkpoint_id}}"},
        {"name": "deploy", "type": "deploy", "deployment": "prod", "checkpoint_id": "{{steps.train.checkpoint_id}}"},
    ],
}


def test_validation(client, make_user):
    h, pid = _project(client, make_user)
    bad = [
        {"steps": []},
        {"steps": [{"name": "x", "type": "nope"}]},
        {"steps": [{"name": "x", "type": "deploy", "checkpoint_id": "{{steps.y.checkpoint_id}}", "deployment": "d"}]},
        {"steps": [{"name": "x", "type": "sft", "spec": {"model": "m", "dataset": "missing"}}]},
        {"steps": [{"name": "x", "type": "approval"}], "hooks": {"on_success": [{"webhook": "ftp://x"}]}},
    ]
    for spec in bad:
        assert client.post(f"/v1/projects/{pid}/workflows", json={"spec": spec}, headers=h).status_code == 422


def test_workflow_train_gate_approve_promote_deploy(client, make_user, tmp_path, upstream):  # noqa: F811
    port, state = upstream
    h, pid = _project(client, make_user)
    wf = client.post(f"/v1/projects/{pid}/workflows", json={"spec": SPEC}, headers=h).json()
    assert wf["status"] == "running" and wf["state"]["train"]["status"] == "running"

    rid = claim_next()
    assert str(rid) == wf["state"]["train"]["run_id"]
    assert Runner(FakeGPU(tmp_path / "train"), SETTINGS, sleep=lambda s: None).execute(rid).value == "succeeded"
    _tick()
    wf = client.get(f"/v1/workflows/{wf['id']}", headers=h).json()
    ck = wf["state"]["train"]["checkpoint_id"]
    assert ck and wf["state"]["baseline"]["status"] == "running"

    _finish_eval(wf["state"]["baseline"]["run_id"], 0.4)
    _tick()
    wf = client.get(f"/v1/workflows/{wf['id']}", headers=h).json()
    ev = client.get(f"/v1/runs/{wf['state']['eval']['run_id']}", headers=h).json()
    assert ev["spec"]["checkpoint_id"] == ck and ev["spec"]["model"] == "Qwen/Qwen3-0.6B"

    _finish_eval(ev["id"], 0.6)  # passes min 0.5 and beats the baseline's 0.4
    _tick()
    wf = client.get(f"/v1/workflows/{wf['id']}", headers=h).json()
    assert wf["status"] == "waiting" and "gate passed" in wf["state"]["eval"]["message"]

    wf = client.post(f"/v1/workflows/{wf['id']}/approve", json={"note": "lgtm"}, headers=h).json()
    assert wf["status"] == "running" and wf["state"]["promote"]["status"] == "running"
    gpu = ServeGPU(tmp_path / "gpu", port)
    assert Runner(gpu, SETTINGS, sleep=lambda s: None).execute(claim_next()).value == "succeeded"
    _tick()
    wf = client.get(f"/v1/workflows/{wf['id']}", headers=h).json()
    assert wf["status"] == "succeeded", wf
    deps = client.get(f"/v1/projects/{pid}/deployments", headers=h).json()
    assert [d["name"] for d in deps] == ["prod"]

    # retry reuses finished steps up to the approval
    again = client.post(f"/v1/workflows/{wf['id']}/retry", headers=h).json()
    assert again["step_index"] == 3 and again["status"] == "waiting"
    client.post(f"/v1/workflows/{again['id']}/cancel", headers=h)


def test_gate_failure_stops_the_workflow(client, make_user):
    h, pid = _project(client, make_user)
    spec = {
        "steps": [
            {
                "name": "base",
                "type": "eval",
                "spec": {"agent": "a", "env": "e", "grader": "g", "dataset": "wp", "bundle": "b", "model": "m"},
                "gate": {"min": 0.9},
            },
            {"name": "never", "type": "approval"},
        ]
    }
    wf = client.post(f"/v1/projects/{pid}/workflows", json={"spec": spec}, headers=h).json()
    _finish_eval(wf["state"]["base"]["run_id"], 0.3)
    _tick()
    wf = client.get(f"/v1/workflows/{wf['id']}", headers=h).json()
    assert wf["status"] == "failed" and "below 0.9" in wf["error"] and "never" not in wf["state"]


def test_deployment_versions_swap_without_downtime(client, make_user, tmp_path, upstream):  # noqa: F811
    port, state = upstream
    h, pid = _project(client, make_user)
    cks = []
    for _ in range(2):
        client.post(
            f"/v1/projects/{pid}/runs",
            json={"kind": "sft", "spec": {"model": "Qwen/Qwen3-0.6B", "dataset": "wp"}},
            headers=h,
        )
        rid = claim_next()
        Runner(FakeGPU(tmp_path / f"t{rid}"), SETTINGS, sleep=lambda s: None).execute(rid)
        cks.append(client.get(f"/v1/runs/{rid}/checkpoints", headers=h).json()[-1]["id"])
    gpu = ServeGPU(tmp_path / "gpu", port)
    for ck in cks:
        client.post(f"/v1/checkpoints/{ck}/promote", headers=h)
        Runner(gpu, SETTINGS, sleep=lambda s: None).execute(claim_next())
    dep = client.post(f"/v1/projects/{pid}/deployments", json={"name": "m", "checkpoint_id": cks[0]}, headers=h).json()
    mgr = ServingManager(gpu, "Qwen/Qwen3-0.6B")
    mgr.tick()
    ask = {"model": "p/m", "messages": [{"role": "user", "content": "hi"}]}

    d2 = client.post(f"/v1/deployments/{dep['id']}/versions", json={"checkpoint_id": cks[1]}, headers=h).json()
    assert d2["version"] == 2 and d2["live_version"] == 1 and d2["status"] == "ready"
    assert client.post("/v1/chat/completions", json=ask, headers=h).status_code == 200  # still v1
    assert state["bodies"][-1]["model"] == dep["id"]
    mgr.tick()
    assert client.post("/v1/chat/completions", json=ask, headers=h).status_code == 200
    assert state["bodies"][-1]["model"] == f"{dep['id']}-v2" and dep["id"] not in state["loaded"]

    d3 = client.post(f"/v1/deployments/{dep['id']}/versions", json={"rollback_to": 1}, headers=h).json()
    assert d3["version"] == 3 and d3["checkpoint_id"] == cks[0]
    vs = client.get(f"/v1/deployments/{dep['id']}/versions", headers=h).json()
    assert [v["version"] for v in vs] == [1, 2, 3] and vs[2]["note"] == "rollback to v1"


CHECKS = """
import os

def ready(ctx):
    n = ctx.steps.get("count", {}).get("polls", 0)
    if ctx.params["want"] == "wait":
        return {"done": False, "message": "not yet"}
    return {"ok": ctx.params["want"] == "pass", "message": f"checked {ctx.secret('TOKEN')[:1]}"}
"""


def test_check_and_output_gates(client, make_user, tmp_path):
    from ancore_common.bundle import make_bundle
    from ancore_worker.checks import run_check

    h, pid = _project(client, make_user)
    client.put(f"/v1/projects/{pid}/secrets/TOKEN", json={"value": "xyz"}, headers=h)
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "checks.py").write_text(CHECKS)
    (proj / "ancore.yaml").write_text("checks:\n  ready: checks:ready\n")
    blob, sha, _ = make_bundle(proj)
    b = client.post(f"/v1/projects/{pid}/bundles", json={"sha256": sha}, headers=h).json()
    client.put(b["upload_url"].replace("http://testserver", ""), content=blob)

    def wf(want, extra=None):
        steps = [
            {
                "name": "c",
                "type": "check",
                "check": "ready",
                "params": {"want": want},
                "interval": 0,
                "timeout": 3600,
                "spec": {"bundle": b["key"], "secrets": ["TOKEN"]},
            },
            *(extra or []),
        ]
        return client.post(f"/v1/projects/{pid}/workflows", json={"spec": {"steps": steps}}, headers=h).json()

    ok, bad, waiting = wf("pass", [{"name": "a", "type": "approval"}]), wf("fail"), wf("wait")
    with db.SessionLocal() as s:
        advance(s)  # the API side never runs user code
    assert "c" not in client.get(f"/v1/workflows/{ok['id']}", headers=h).json()["state"]
    with db.SessionLocal() as s:
        advance(s, run_check)
    got = {w["id"]: client.get(f"/v1/workflows/{w['id']}", headers=h).json() for w in (ok, bad, waiting)}
    assert got[ok["id"]]["status"] == "waiting" and got[ok["id"]]["state"]["c"]["message"] == "checked x"
    assert got[bad["id"]]["status"] == "failed"
    assert got[waiting["id"]]["status"] == "running" and got[waiting["id"]]["state"]["c"]["message"] == "not yet"

    # output checks on a step's outputs
    from ancore_api.workflows import check_gate

    outs = {"run_id": "r", "dataset": "made", "result": {"rows": 120}}
    assert check_gate({"field": "result.rows", "min": 100}, outs["result"], {}, outs)[0]
    assert not check_gate({"field": "result.rows", "min": 500}, outs["result"], {}, outs)[0]
    assert check_gate({"field": "dataset", "equals": "made"}, outs["result"], {}, outs)[0]
    assert not check_gate({"field": "checkpoint_id", "exists": True}, outs["result"], {}, outs)[0]
