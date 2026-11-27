"""The Improve loop: conversations, zero retention, online evals, datasets from traffic."""

from test_deploy import _two_ready_deployments, upstream  # noqa: F401
from test_worker import queued_run  # noqa: F401

from forge_api import db
from forge_api.models import Conversation
from forge_common.bundle import make_bundle
from forge_worker.online import sampled, score_conversations

GRADER = """
from forge_sdk import Grade, Grader

class Polite(Grader):
    def grade(self, trace, params):
        ok = "hello" in trace.last_assistant.lower()
        return Grade(1.0 if ok else 0.0, "said hello" if ok else "no hello")

class Broken(Grader):
    def grade(self, trace, params):
        raise RuntimeError("oops")
"""


def _bundle(client, h, pid, tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "graders.py").write_text(GRADER)
    (proj / "forge.yaml").write_text("graders:\n  polite: graders:Polite\n  broken: graders:Broken\n")
    blob, sha, _ = make_bundle(proj)
    b = client.post(f"/v1/projects/{pid}/bundles", json={"sha256": sha}, headers=h).json()
    client.put(b["upload_url"], content=blob)
    return b["key"]


def test_conversations_zdr_online_eval_and_dataset(client, queued_run, tmp_path, upstream):  # noqa: F811
    port, _ = upstream
    h, pid, ids = _two_ready_deployments(client, queued_run, tmp_path, port)
    ask = {"model": "p/v1", "messages": [{"role": "user", "content": "greet me"}]}
    assert client.post("/v1/chat/completions", json=ask, headers=h).status_code == 200
    with client.stream("POST", "/v1/chat/completions", json={**ask, "stream": True}, headers=h) as s:
        "".join(s.iter_text())

    res = client.get(f"/v1/projects/{pid}/conversations", headers=h).json()
    assert res["total"] == 2
    streamed, plain = res["items"]
    assert plain["response"] == "Hello!" and plain["messages"][0]["content"] == "greet me"
    assert streamed["stream"] and streamed["response"] == "Hello" and streamed["first_token_ms"] is not None

    # zero data retention: only numbers are kept
    client.patch(f"/v1/deployments/{ids['v1']}", json={"zdr": True}, headers=h)
    client.post("/v1/chat/completions", json=ask, headers=h)
    newest = client.get(f"/v1/projects/{pid}/conversations?limit=1", headers=h).json()["items"][0]
    assert newest["messages"] is None and newest["response"] is None and newest["latency_ms"] >= 0
    client.patch(f"/v1/deployments/{ids['v1']}", json={"zdr": False}, headers=h)

    # online eval scores live traffic; zero-retention rows are skipped
    key = _bundle(client, h, pid, tmp_path)
    bad = client.patch(f"/v1/deployments/{ids['v1']}", json={"online_eval": {"bundle": key}}, headers=h)
    assert bad.status_code == 422
    ok = client.patch(
        f"/v1/deployments/{ids['v1']}", json={"online_eval": {"bundle": key, "grader": "polite"}}, headers=h
    )
    assert ok.status_code == 200
    assert score_conversations() == 2
    scored = client.get(f"/v1/projects/{pid}/conversations?scored=true", headers=h).json()["items"]
    assert {c["score"] for c in scored} == {1.0} and scored[0]["score_explanation"] == "said hello"
    assert score_conversations() == 0  # nothing new

    # a broken grader scores 0 with the error kept, and doesn't stop anything
    client.patch(f"/v1/deployments/{ids['v1']}", json={"online_eval": {"bundle": key, "grader": "broken"}}, headers=h)
    client.post("/v1/chat/completions", json=ask, headers=h)
    assert score_conversations() == 1
    worst = client.get(f"/v1/projects/{pid}/conversations?max_score=0", headers=h).json()["items"][0]
    assert "RuntimeError: oops" in worst["score_explanation"]

    # the best conversations become a training set
    r = client.post(
        f"/v1/projects/{pid}/datasets/from-conversations", json={"name": "from-traffic", "min_score": 1}, headers=h
    )
    assert r.status_code == 201 and r.json()["rows"] == 2 and r.json()["status"] == "ready"
    did = r.json()["id"]
    rows = client.get(f"/v1/datasets/{did}/preview?limit=5", headers=h).json()
    assert rows[0]["messages"][-1] == {"role": "assistant", "content": rows[0]["messages"][-1]["content"]}
    assert rows[0]["messages"][0]["content"] == "greet me"


def test_sampling_is_stable():
    import uuid

    ids = [uuid.uuid4() for _ in range(2000)]
    share = sum(sampled(i, 0.25) for i in ids) / len(ids)
    assert 0.2 < share < 0.3 and all(sampled(i, 0.25) == sampled(i, 0.25) for i in ids[:50])


def test_conversations_are_scoped_to_the_org(client, queued_run, tmp_path, upstream, make_user):  # noqa: F811
    port, _ = upstream
    h, pid, ids = _two_ready_deployments(client, queued_run, tmp_path, port)
    client.post(
        "/v1/chat/completions", json={"model": "p/v1", "messages": [{"role": "user", "content": "x"}]}, headers=h
    )
    other = make_user("other@x.com", "other")
    assert client.get(f"/v1/projects/{pid}/conversations", headers=other).status_code == 404
    with db.SessionLocal() as s:
        assert s.query(Conversation).count() == 1


def test_deployment_metrics(client, queued_run, tmp_path, upstream):  # noqa: F811
    port, _ = upstream
    h, pid, ids = _two_ready_deployments(client, queued_run, tmp_path, port)
    ask = {"model": "p/v1", "messages": [{"role": "user", "content": "hi"}]}
    for _ in range(3):
        client.post("/v1/chat/completions", json=ask, headers=h)
    client.post("/v1/chat/completions", json={**ask, "model": "p/v2"}, headers=h)
    m = client.get(f"/v1/deployments/{ids['v1']}/metrics?minutes=10", headers=h).json()
    assert m["total"]["requests"] == 3 and m["total"]["errors"] == 0 and m["total"]["p50_ms"] is not None
    assert sum(b["requests"] for b in m["buckets"]) == 3
