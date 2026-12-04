"""Deploying a base model by name, standard trace headers, and the org's zero-retention default."""

from test_deploy import ServeGPU, upstream  # noqa: F401

from ancore_worker.serving import ServingManager


def test_base_model_deployment_trace_headers_and_zdr_default(client, make_user, tmp_path, upstream):  # noqa: F811
    port, state = upstream
    state["loaded"].add("Qwen/Qwen3-0.6B")  # the fake server always serves its base model
    h = make_user()
    pid = client.post("/v1/projects", json={"name": "p"}, headers=h).json()["id"]
    assert client.patch("/v1/org/settings", json={"zdr_default": True}, headers=h).json()["zdr_default"] is True
    both = {"name": "x", "model": "Qwen/Qwen3-0.6B", "checkpoint_id": "00000000-0000-0000-0000-000000000000"}
    assert client.post(f"/v1/projects/{pid}/deployments", json=both, headers=h).status_code == 422
    d = client.post(
        f"/v1/projects/{pid}/deployments", json={"name": "base", "model": "Qwen/Qwen3-0.6B"}, headers=h
    ).json()
    assert d["checkpoint_id"] is None and d["zdr"] is True and d["status"] == "provisioning"
    other = client.post(
        f"/v1/projects/{pid}/deployments", json={"name": "big", "model": "Qwen/Qwen3-8B"}, headers=h
    ).json()
    ServingManager(ServeGPU(tmp_path / "gpu", port), "Qwen/Qwen3-0.6B").tick()
    assert client.get(f"/v1/deployments/{d['id']}", headers=h).json()["status"] == "ready"
    assert client.get(f"/v1/deployments/{other['id']}", headers=h).json()["status"] == "failed"

    ask = {"model": "p/base", "messages": [{"role": "user", "content": "hi"}]}
    tp = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    r = client.post("/v1/chat/completions", json=ask, headers={**h, "traceparent": tp})
    assert r.status_code == 200, r.text
    assert state["bodies"][-1]["model"] == "Qwen/Qwen3-0.6B"
    assert r.headers["x-ancore-trace-id"] == "4bf92f3577b34da6a3ce929d0e0e4736" == r.headers["x-trace-id"]
    r = client.post("/v1/chat/completions", json=ask, headers={**h, "X-Trace-Id": "abc123"})
    assert r.headers["x-trace-id"] == "abc123"
    conv = client.get(f"/v1/projects/{pid}/conversations", headers=h).json()["items"]
    assert conv and all(c["messages"] is None for c in conv)  # zero retention inherited from the org
