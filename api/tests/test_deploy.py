"""Phase 4 end to end with fakes: promote -> deploy -> serving manager loads the adapter -> gateway."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from test_worker import SETTINGS, FakeGPU, queued_run  # noqa: F401

from ancore_api import db
from ancore_api.models import Checkpoint, Deployment, DeploymentUsage, ServingNode
from ancore_worker.runner import Runner, claim_next
from ancore_worker.serving import ServingManager


@pytest.fixture
def upstream():
    """Stands in for ancore_trainer.serve on the GPU: LoRA load/unload + chat."""
    state = {"loaded": set(), "asked": [], "bodies": []}

    class H(BaseHTTPRequestHandler):
        def _send(self, code, obj=None, raw=None, ctype="application/json"):
            data = raw if raw is not None else json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._send(200, {"status": "ok"})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/v1/load_lora_adapter":
                state["loaded"].add(body["lora_name"])
                return self._send(200, {"status": "ok"})
            if self.path == "/v1/unload_lora_adapter":
                state["loaded"].discard(body["lora_name"])
                return self._send(200, {"status": "ok"})
            if self.path == "/v1/decide":
                text = body.get("input") or " ".join(m.get("content", "") for m in body.get("messages") or [])
                if body["model"] not in state["loaded"]:
                    return self._send(404, {"detail": "not loaded"})
                label = "hard" if "hard" in text else "easy"
                labels = body.get("labels") or ["easy", "hard"]
                state.setdefault("decided", []).append(label)
                return self._send(
                    200,
                    {
                        "label": label,
                        "probs": {lbl: float(lbl == label) for lbl in labels},
                        "usage": {"prompt_tokens": 3},
                    },
                )
            state["asked"].append(body["model"])
            state["bodies"].append(body)
            if body["model"] not in state["loaded"]:
                return self._send(404, {"detail": "not loaded"})
            if body.get("stream"):
                chunks = [{"model": body["model"], "choices": [{"delta": {"content": w}}]} for w in ("Hel", "lo")]
                raw = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
                return self._send(200, raw=raw.encode(), ctype="text/event-stream")
            return self._send(
                200,
                {
                    "model": body["model"],
                    "choices": [{"message": {"role": "assistant", "content": "Hello!"}}],
                    "usage": {"prompt_tokens": 7, "completion_tokens": 2},
                },
            )

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], state
    srv.shutdown()


class ServeGPU(FakeGPU):
    def __init__(self, root, port):
        super().__init__(root)
        self.port = port

    def start(self, module, args, log_rel):
        if module == "ancore_trainer.serve":
            return 555
        return super().start(module, args, log_rel)

    def is_alive(self, pid):
        return True if pid == 555 else super().is_alive(pid)

    def put_dir(self, local, remote_rel):
        import shutil

        shutil.copytree(local, self._p(remote_rel), dirs_exist_ok=True)

    def wait_http(self, port, path, timeout):
        return True

    def tunnel(self, remote_port):
        return self.port, None

    def close_tunnel(self, handle):
        pass

    def sh(self, cmd, timeout=120, check=True):  # the promotion's sample request
        return json.dumps({"choices": [{"message": {"content": "Hello there"}}]})


def trained_checkpoint(client, qr, tmp_path):
    run, h = qr
    rid = claim_next()
    assert Runner(FakeGPU(tmp_path / "train"), SETTINGS, sleep=lambda s: None).execute(rid).value == "succeeded"
    ck = client.get(f"/v1/runs/{rid}/checkpoints", headers=h).json()[-1]
    return ck, h, run["project_id"]


def test_promote_deploy_and_call(client, queued_run, tmp_path, upstream):  # noqa: F811
    port, state = upstream
    ck, h, pid = trained_checkpoint(client, queued_run, tmp_path)

    r = client.post(f"/v1/projects/{pid}/deployments", json={"name": "my-model", "checkpoint_id": ck["id"]}, headers=h)
    assert r.status_code == 409 and "promote it first" in r.json()["detail"]

    job = client.post(f"/v1/checkpoints/{ck['id']}/promote", headers=h).json()
    assert job["kind"] == "promote"
    assert client.get(f"/v1/checkpoints/{ck['id']}", headers=h).json()["promotion_status"] == "pending"
    gpu = ServeGPU(tmp_path / "gpu", port)
    assert Runner(gpu, SETTINGS, sleep=lambda s: None).execute(claim_next()).value == "succeeded"
    got = client.get(f"/v1/checkpoints/{ck['id']}", headers=h).json()
    assert got["promotion_status"] == "available"

    dep = client.post(
        f"/v1/projects/{pid}/deployments", json={"name": "my-model", "checkpoint_id": ck["id"]}, headers=h
    ).json()
    assert dep["status"] == "provisioning" and dep["model"] == "p/my-model"
    body = {"model": "p/my-model", "messages": [{"role": "user", "content": "hi"}]}
    r = client.post("/v1/chat/completions", json=body, headers=h)
    assert r.status_code == 503 and r.headers["retry-after"] == "30"

    mgr = ServingManager(gpu, "Qwen/Qwen3-0.6B")
    mgr.tick()
    assert dep["id"] in state["loaded"]
    assert client.get(f"/v1/deployments/{dep['id']}", headers=h).json()["status"] == "ready"
    assert [m["id"] for m in client.get("/v1/models", headers=h).json()["data"]] == ["p/my-model"]

    r = client.post("/v1/chat/completions", json=body, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["choices"][0]["message"]["content"] == "Hello!" and r.json()["model"] == "p/my-model"
    assert r.headers["x-ancore-trace-id"]
    with client.stream("POST", "/v1/chat/completions", json={**body, "stream": True}, headers=h) as s:
        text = "".join(s.iter_text())
    assert '"model": "p/my-model"' in text and "[DONE]" in text and dep["id"] not in text
    use = client.get(f"/v1/deployments/{dep['id']}/usage", headers=h).json()
    assert use[0]["requests"] == 2 and use[0]["prompt_tokens"] == 7 and use[0]["completion_tokens"] >= 2

    disabled = client.post(f"/v1/deployments/{dep['id']}/serving", json={"enabled": False}, headers=h)
    assert disabled.status_code == 200 and disabled.json()["enabled"] is False
    assert client.get(f"/v1/deployments/{dep['id']}", headers=h).json()["status"] == "offline"
    assert client.get("/v1/models", headers=h).json()["data"] == []
    r = client.post("/v1/chat/completions", json=body, headers=h)
    assert r.status_code == 503 and "disabled for serving" in r.json()["error"]["message"]
    mgr.tick()
    assert dep["id"] not in state["loaded"]

    enabled = client.post(f"/v1/deployments/{dep['id']}/serving", json={"enabled": True}, headers=h)
    assert enabled.status_code == 200 and enabled.json()["enabled"] is True
    mgr.tick()
    assert dep["id"] in state["loaded"]
    assert client.post("/v1/chat/completions", json=body, headers=h).status_code == 200

    assert client.post("/v1/chat/completions", json={**body, "model": "p/nope"}, headers=h).status_code == 404
    assert client.post("/v1/chat/completions", json=body).status_code == 401

    client.delete(f"/v1/deployments/{dep['id']}", headers=h)
    mgr.tick()
    assert dep["id"] not in state["loaded"]


def test_other_base_model_fails_clearly(client, queued_run, tmp_path, upstream):  # noqa: F811
    port, _ = upstream
    ck, h, pid = trained_checkpoint(client, queued_run, tmp_path)
    with db.SessionLocal() as s:
        c = s.get(Checkpoint, ck["id"])
        c.promotion_status, c.promoted_prefix = "available", c.r2_prefix
        s.commit()
    dep = client.post(
        f"/v1/projects/{pid}/deployments", json={"name": "m", "checkpoint_id": ck["id"]}, headers=h
    ).json()
    ServingManager(ServeGPU(tmp_path / "gpu", port), "Qwen/Qwen3-1.7B").tick()
    d = client.get(f"/v1/deployments/{dep['id']}", headers=h).json()
    assert d["status"] == "failed" and "runs Qwen/Qwen3-1.7B" in d["error"]


def test_stale_heartbeat_means_503(client, queued_run, tmp_path, upstream):  # noqa: F811
    from datetime import UTC, datetime, timedelta

    port, _ = upstream
    ck, h, pid = trained_checkpoint(client, queued_run, tmp_path)
    with db.SessionLocal() as s:
        c = s.get(Checkpoint, ck["id"])
        c.promotion_status, c.promoted_prefix = "available", c.r2_prefix
        s.commit()
    client.post(f"/v1/projects/{pid}/deployments", json={"name": "m", "checkpoint_id": ck["id"]}, headers=h)
    ServingManager(ServeGPU(tmp_path / "gpu", port), "Qwen/Qwen3-0.6B").tick()
    with db.SessionLocal() as s:
        s.get(ServingNode, "default").heartbeat_at = datetime.now(UTC) - timedelta(minutes=5)
        s.commit()
    r = client.post("/v1/chat/completions", json={"model": "p/m", "messages": []}, headers=h)
    assert r.status_code == 503 and "no healthy serving machine" in r.json()["error"]["message"]
    with db.SessionLocal() as s:
        assert s.query(Deployment).count() == 1 and s.query(DeploymentUsage).count() == 0


def _two_ready_deployments(client, qr, tmp_path, port):
    ck, h, pid = trained_checkpoint(client, qr, tmp_path)
    with db.SessionLocal() as s:
        c = s.get(Checkpoint, ck["id"])
        c.promotion_status, c.promoted_prefix = "available", c.r2_prefix
        s.commit()
    ids = {}
    for name in ("v1", "v2"):
        ids[name] = client.post(
            f"/v1/projects/{pid}/deployments", json={"name": name, "checkpoint_id": ck["id"]}, headers=h
        ).json()["id"]
    ServingManager(ServeGPU(tmp_path / "gpu", port), "Qwen/Qwen3-0.6B").tick()
    return h, pid, ids


def test_router_weights_rate_limit_and_shadow(client, queued_run, tmp_path, upstream, monkeypatch):  # noqa: F811
    from ancore_api.routers import routing
    from ancore_api.routers.routing import _redis

    monkeypatch.setattr(routing.time, "time", lambda: 1_800_000_030.0)  # one fixed minute window

    for k in _redis().scan_iter("ancore:rl:*"):  # only this app's rate-limit counters, in the test db
        _redis().delete(k)
    port, state = upstream
    h, pid, ids = _two_ready_deployments(client, queued_run, tmp_path, port)
    bad = client.post(
        f"/v1/projects/{pid}/routers", json={"name": "v1", "targets": [{"deployment": "v1", "weight": 1}]}, headers=h
    )
    assert bad.status_code == 409  # a router can't take a deployment's name
    r = client.post(
        f"/v1/projects/{pid}/routers",
        json={
            "name": "chat",
            "targets": [{"deployment": "v1", "weight": 1}],
            "shadow": "v2",
            "shadow_fraction": 1.0,
            "rate_limit_rpm": 3,
        },
        headers=h,
    )
    assert r.status_code == 201, r.text
    router = r.json()
    assert "p/chat" in [m["id"] for m in client.get("/v1/models", headers=h).json()["data"]]

    body = {"model": "p/chat", "messages": [{"role": "user", "content": "hi"}]}
    state["asked"].clear()
    first = client.post("/v1/chat/completions", json=body, headers=h)
    assert first.status_code == 200 and first.headers["x-ancore-routed-to"] == "v1"
    assert first.json()["model"] == "p/chat"
    assert state["asked"] == [ids["v1"], ids["v2"]]  # served by v1, copied to the shadow v2
    for _ in range(2):
        assert client.post("/v1/chat/completions", json=body, headers=h).status_code == 200
    limited = client.post("/v1/chat/completions", json=body, headers=h)
    assert limited.status_code == 429 and 1 <= int(limited.headers["retry-after"]) <= 60

    # gradual rollout: move the traffic to v2, no limit
    upd = client.put(
        f"/v1/routers/{router['id']}",
        json={"name": "chat", "targets": [{"deployment": "v1", "weight": 1}, {"deployment": "v2", "weight": 1000}]},
        headers=h,
    ).json()
    assert upd["rate_limit_rpm"] is None and upd["shadow"] is None
    with db.SessionLocal() as s:  # v1 goes down: the router skips it
        s.get(Deployment, ids["v1"]).status = "failed"
        s.commit()
    seen = {client.post("/v1/chat/completions", json=body, headers=h).headers["x-ancore-routed-to"] for _ in range(5)}
    assert seen == {"v2"}
    with db.SessionLocal() as s:
        s.get(Deployment, ids["v2"]).status = "failed"
        s.commit()
    assert client.post("/v1/chat/completions", json=body, headers=h).status_code == 503


def test_pick_respects_weights():
    import random

    from ancore_api.routers.routing import pick

    rng = random.Random(0)
    picks = [
        pick([{"deployment": "a", "weight": 9}, {"deployment": "b", "weight": 1}], {"a", "b"}, rng) for _ in range(2000)
    ]
    assert 0.85 < picks.count("a") / 2000 < 0.95
    assert pick([{"deployment": "a", "weight": 1}], set()) is None


def test_serving_switch_and_pause(client, queued_run, tmp_path, upstream):  # noqa: F811
    port, state = upstream
    h, pid, ids = _two_ready_deployments(client, queued_run, tmp_path, port)
    st = client.get("/v1/serving", headers=h).json()
    # the model server is up, but this workspace hasn't switched serving on: off for it, shared with others
    assert st["state"] == "off" and st["desired"] is False and st["shared"] is True
    on = client.post("/v1/serving/start", json={"base_model": "Qwen/Qwen3-0.6B"}, headers=h).json()
    assert on["desired"] is True and on["base_model"] == "Qwen/Qwen3-0.6B"

    mgr = ServingManager(ServeGPU(tmp_path / "gpu2", port), "Qwen/Qwen3-0.6B")
    mgr.tick()
    body = {"model": "p/v1", "messages": [{"role": "user", "content": "hi"}]}
    assert client.post("/v1/chat/completions", json=body, headers=h).status_code == 200
    assert "serving 2 deployments" in client.get("/v1/serving", headers=h).json()["message"]

    mgr.pause("paused: sft run abc is using the GPU")
    st = client.get("/v1/serving", headers=h).json()
    assert st["healthy"] is False and st["message"].startswith("paused")
    r = client.post("/v1/chat/completions", json=body, headers=h)
    assert r.status_code == 503 and r.headers["retry-after"] == "30"
    assert client.get(f"/v1/deployments/{ids['v1']}", headers=h).json()["status"] == "provisioning"

    mgr.tick()  # the job finished: serving resumes and reloads every adapter
    assert client.post("/v1/chat/completions", json=body, headers=h).status_code == 200
    assert client.post("/v1/serving/stop", headers=h).json()["desired"] is False
