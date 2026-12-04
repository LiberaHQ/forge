"""Decision models: /v1/decide through the gateway, decision routers, and classifier data from traffic."""

from test_deploy import ServeGPU, _two_ready_deployments, upstream  # noqa: F401
from test_worker import queued_run  # noqa: F401

from ancore_api import db
from ancore_api.models import Conversation, Deployment
from ancore_common.jsonl import BadLine, validate_lines
from ancore_worker.serving import ServingManager


def test_decide_and_decision_router(client, queued_run, tmp_path, upstream):  # noqa: F811
    port, state = upstream
    h, pid, ids = _two_ready_deployments(client, queued_run, tmp_path, port)
    ck = client.get(f"/v1/deployments/{ids['v1']}", headers=h).json()["checkpoint_id"]
    dm = client.post(
        f"/v1/projects/{pid}/deployments", json={"name": "router-brain", "checkpoint_id": ck}, headers=h
    ).json()
    ServingManager(ServeGPU(tmp_path / "gpu", port), "Qwen/Qwen3-0.6B").tick()

    r = client.post("/v1/decide", json={"model": "p/router-brain", "input": "a hard one"}, headers=h).json()
    assert r["label"] == "hard" and r["model"] == "p/router-brain" and r["probs"]["hard"] == 1.0
    assert client.post("/v1/decide", json={"model": "p/nope", "input": "x"}, headers=h).status_code == 404

    bad = client.post(
        f"/v1/projects/{pid}/routers",
        json={"name": "smart", "targets": [{"deployment": "v1", "weight": 1}], "policy": "decision"},
        headers=h,
    )
    assert bad.status_code == 422
    rt = client.post(
        f"/v1/projects/{pid}/routers",
        json={
            "name": "smart",
            "targets": [{"deployment": "v1", "weight": 1}],
            "policy": "decision",
            "decision_model": "router-brain",
            "label_targets": {"easy": "v1", "hard": "v2"},
        },
        headers=h,
    )
    assert rt.status_code == 201, rt.text
    easy = client.post(
        "/v1/chat/completions", json={"model": "p/smart", "messages": [{"role": "user", "content": "hi"}]}, headers=h
    )
    hard = client.post(
        "/v1/chat/completions",
        json={"model": "p/smart", "messages": [{"role": "user", "content": "hard math"}]},
        headers=h,
    )
    assert easy.headers["x-ancore-routed-to"] == "v1" and hard.headers["x-ancore-routed-to"] == "v2"
    assert state["decided"][-2:] == ["easy", "hard"]
    assert dm["name"] == "router-brain"


def test_classifier_data_from_traffic(client, queued_run, tmp_path, upstream):  # noqa: F811
    port, _ = upstream
    h, pid, ids = _two_ready_deployments(client, queued_run, tmp_path, port)
    with db.SessionLocal() as s:
        for dep, text, score in (("v1", "easy q", 1.0), ("v2", "hard q", 1.0), ("v1", "failed q", 0.0)):
            d = s.query(Deployment).filter_by(name=dep).one()
            s.add(
                Conversation(
                    deployment_id=d.id,
                    trace_id="t",
                    messages=[{"role": "user", "content": text}],
                    response="ok",
                    status_code=200,
                    latency_ms=1,
                    score=score,
                )
            )
        s.commit()
    r = client.post(
        f"/v1/projects/{pid}/datasets/from-conversations",
        json={"name": "route-data", "as_decision": True, "min_score": 1.0, "deployments": ["v1", "v2"]},
        headers=h,
    ).json()
    assert r["rows"] == 2 and r["status"] == "ready"
    d = next(x for x in client.get(f"/v1/projects/{pid}/datasets", headers=h).json() if x["name"] == "route-data")
    rows = client.get(f"/v1/datasets/{d['id']}/preview", headers=h).json()
    assert sorted((x["input"], x["label"]) for x in rows) == [("easy q", "v1"), ("hard q", "v2")]


def test_decision_and_opsd_rows_validate():
    assert validate_lines(['{"input": "x", "label": "yes"}', '{"prompt": "x", "probs": {"yes": 0.7, "no": 0.3}}']) == 2
    assert validate_lines(['{"prompt": "2+2?", "hint": "the answer is 4"}']) == 1
    try:
        validate_lines(['{"input": "x", "probs": {"yes": "lots"}}'])
        raise AssertionError
    except BadLine:
        pass
