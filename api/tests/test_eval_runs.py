"""Eval runs end to end: bundle upload, worker serving a (fake) model, user code in a subprocess."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from test_worker import SETTINGS, FakeGPU, queued_run  # noqa: F401  (fixture)

from ancore_api.storage import get_storage
from ancore_common.bundle import make_bundle
from ancore_worker.runner import Runner, claim_next

MATH = Path(__file__).resolve().parents[2] / "examples" / "math"
TASKS = [json.loads(ln) for ln in (MATH / "tasks.jsonl").read_text().splitlines()]
ANSWERS = {t["prompt"]: t["answer"] for t in TASKS}


@pytest.fixture
def fake_model_server():
    """OpenAI-style server: right answer only for the muffin question; records the model names asked for."""
    seen = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(body["model"])
            q = body["messages"][-1]["content"]
            text = f"Answer: {ANSWERS[q] if 'muffins' in q else -1}"
            out = json.dumps({"choices": [{"message": {"role": "assistant", "content": text}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], seen
    srv.shutdown()


class EvalGPU(FakeGPU):
    def __init__(self, root, port):
        super().__init__(root)
        self.port = port
        self.started = []

    def start(self, module, args, log_rel):
        if module == "ancore_trainer.serve":
            self.started.append(args)
            return 777
        return super().start(module, args, log_rel)

    def put_dir(self, local, remote_rel):
        import shutil

        shutil.copytree(local, self._p(remote_rel))

    def wait_http(self, port, path, timeout):
        return True

    def tunnel(self, remote_port):
        return self.port, None

    def close_tunnel(self, handle):
        self.tunnel_closed = True


def _eval_setup(client, h, limit=5, checkpoint_id=None, extra=None):
    pid = client.get("/v1/projects", headers=h).json()[0]["id"]
    d = client.post(f"/v1/projects/{pid}/datasets", json={"name": "math", "kind": "eval"}, headers=h).json()
    url = client.post(f"/v1/datasets/{d['id']}/upload", headers=h).json()["url"]
    client.put(url, content=(MATH / "tasks.jsonl").read_bytes())
    assert client.post(f"/v1/datasets/{d['id']}/finalize", headers=h).json()["row_count"] == 30
    blob, sha, _ = make_bundle(MATH)
    b = client.post(f"/v1/projects/{pid}/bundles", json={"sha256": sha}, headers=h).json()
    assert not b["exists"]
    client.put(b["upload_url"], content=blob)
    assert client.post(f"/v1/projects/{pid}/bundles", json={"sha256": sha}, headers=h).json()["exists"]
    spec = {"agent": "math", "env": "math", "grader": "math", "dataset": "math", "bundle": b["key"], "limit": limit}
    spec.update({"checkpoint_id": checkpoint_id} if checkpoint_id else {"model": "Qwen/Qwen3-0.6B"})
    spec.update(extra or {})
    r = client.post(f"/v1/projects/{pid}/runs", json={"kind": "eval", "spec": spec}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def test_bundle_hash_is_stable():
    assert make_bundle(MATH)[1] == make_bundle(MATH)[1]


def test_eval_spec_is_validated(client, queued_run):  # noqa: F811
    _, h = queued_run
    pid = client.get("/v1/projects", headers=h).json()[0]["id"]
    r = client.post(f"/v1/projects/{pid}/runs", json={"kind": "eval", "spec": {"agent": "a"}}, headers=h)
    assert r.status_code == 422 and "bundle" in r.json()["detail"]


def test_eval_run_of_base_model(client, queued_run, tmp_path, fake_model_server):  # noqa: F811
    train, h = queued_run
    client.post(f"/v1/runs/{train['id']}/cancel", headers=h)  # only the eval should be picked up
    port, seen = fake_model_server
    ev = _eval_setup(client, h)
    rid = claim_next()
    assert str(rid) == ev["id"]
    gpu = EvalGPU(tmp_path, port)
    assert Runner(gpu, SETTINGS, sleep=lambda s: None).execute(rid).value == "succeeded"

    r = client.get(f"/v1/runs/{rid}", headers=h).json()
    assert r["result"] == {"tasks": 5, "mean_score": 0.2, "pass_rate": 0.2, "errors": 0}
    assert gpu.started[0][:2] == ["--base", "Qwen/Qwen3-0.6B"] and "--adapter" not in gpu.started[0]
    assert set(seen) == {"Qwen/Qwen3-0.6B"} and gpu.tunnel_closed and gpu.killed
    scores = client.get(f"/v1/runs/{rid}/scores", headers=h).json()
    assert [s["task_id"] for s in scores] == ["1", "2", "3", "4", "5"] and scores[0]["score"] == 1.0
    failed = client.get(f"/v1/runs/{rid}/traces?failed_only=true", headers=h).json()
    assert failed["total"] == 4 and failed["traces"][0]["messages"][-1]["content"] == "Answer: -1"
    assert any("mean score 0.200" in e["message"] for e in client.get(f"/v1/runs/{rid}/events", headers=h).json())


def test_train_then_auto_eval_of_checkpoint(client, queued_run, tmp_path, fake_model_server):  # noqa: F811
    train, h = queued_run
    port, seen = fake_model_server
    # attach an eval to the queued training run, as `ancore train run --eval-dataset ... --agent ...` does
    ev = _eval_setup(client, h)
    client.post(f"/v1/runs/{ev['id']}/cancel", headers=h)
    from ancore_api import db
    from ancore_api.models import Run

    with db.SessionLocal() as s:
        run = s.get(Run, train["id"])
        run.spec = {
            **run.spec,
            "eval": {k: ev["spec"][k] for k in ("agent", "env", "grader", "dataset", "bundle", "limit")},
        }
        s.commit()
    rid = claim_next()
    assert Runner(FakeGPU(tmp_path / "t"), SETTINGS, sleep=lambda s: None).execute(rid).value == "succeeded"
    follow = claim_next()
    assert follow is not None
    gpu = EvalGPU(tmp_path / "e", port)
    assert Runner(gpu, SETTINGS, sleep=lambda s: None).execute(follow).value == "succeeded"
    args = gpu.started[0]
    assert "--adapter" in args and set(seen) == {"ancore-eval-model"}
    assert (tmp_path / "e" / f"runs/{follow}/adapter").exists() is False  # removed after
    assert get_storage().exists(f"runs/{follow}/traces.jsonl")


def test_crashing_user_code_fails_cleanly(client, queued_run, tmp_path, fake_model_server):  # noqa: F811
    train, h = queued_run
    client.post(f"/v1/runs/{train['id']}/cancel", headers=h)
    ev = _eval_setup(client, h)
    from ancore_api import db
    from ancore_api.models import Run

    with db.SessionLocal() as s:
        run = s.get(Run, ev["id"])
        run.spec = {**run.spec, "agent": "does-not-exist"}
        s.commit()
    rid = claim_next()
    gpu = EvalGPU(tmp_path, fake_model_server[0])
    assert Runner(gpu, SETTINGS, sleep=lambda s: None).execute(rid).value == "failed"
    err = client.get(f"/v1/runs/{rid}", headers=h).json()["error"]
    assert "no agent named 'does-not-exist'" in err and gpu.killed
