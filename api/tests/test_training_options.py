"""Training options: dataset mixtures, warm start, continue, secrets, step checkpoints kept and evaluated."""

import json

from test_worker import CHAT, SETTINGS, FakeGPU  # noqa: F401

from ancore_worker.runner import Runner, claim_next, mixture_rows


def _dataset(client, h, pid, name, rows):
    d = client.post(f"/v1/projects/{pid}/datasets", json={"name": name, "kind": "train"}, headers=h).json()
    url = client.post(f"/v1/datasets/{d['id']}/upload", headers=h).json()["url"]
    client.put(url, content="\n".join(json.dumps(r) for r in rows).encode())
    assert client.post(f"/v1/datasets/{d['id']}/finalize", headers=h).json()["status"] == "ready"


def _row(tag):
    return {"messages": [{"role": "user", "content": tag}, {"role": "assistant", "content": "a"}]}


def _setup(client, make_user):
    h = make_user()
    pid = client.post("/v1/projects", json={"name": "p"}, headers=h).json()["id"]
    _dataset(client, h, pid, "a", [_row(f"a{i}") for i in range(4)])
    _dataset(client, h, pid, "b", [_row(f"b{i}") for i in range(2)])
    return h, pid


def test_mixtures(client, make_user):
    import uuid

    h, pid = _setup(client, make_user)
    pid = uuid.UUID(pid)
    rows, desc = mixture_rows(
        pid, {"datasets": [{"name": "a", "num_tasks": 2}, {"name": "b", "num_tasks": 5}], "shuffle": False}
    )
    tags = [json.loads(r)["messages"][0]["content"] for r in rows]
    assert tags == ["a0", "a1", "b0", "b1", "b0", "b1", "b0"]  # curriculum order; b restarts when it runs out
    assert "2 of a" in desc and "5 of b" in desc
    rows, _ = mixture_rows(
        pid,
        {
            "datasets": [{"name": "a", "weight": 3}, {"name": "b", "weight": 1}],
            "mixture": "proportional",
            "mixture_total": 8,
        },
    )
    tags = [json.loads(r)["messages"][0]["content"] for r in rows]
    assert sum(t.startswith("a") for t in tags) == 6 and sum(t.startswith("b") for t in tags) == 2


def test_validation(client, make_user):
    h, pid = _setup(client, make_user)
    for spec in (
        {"model": "m", "datasets": [{"name": "nope"}]},
        {"model": "m", "dataset": "a", "lr_scheduler": "zigzag"},
        {"model": "m", "dataset": "a", "from_checkpoint": "00000000-0000-0000-0000-000000000000"},
        {"model": "m", "datasets": [{"name": "a"}], "mixture": "random"},
    ):
        assert client.post(f"/v1/projects/{pid}/runs", json={"kind": "sft", "spec": spec}, headers=h).status_code == 422


def test_warm_start_continue_secrets_and_step_checkpoints(client, make_user, tmp_path):
    h, pid = _setup(client, make_user)
    client.put(f"/v1/projects/{pid}/secrets/HF_TOKEN", json={"value": "hf_x"}, headers=h)
    spec = {
        "model": "Qwen/Qwen3-0.6B",
        "datasets": [{"name": "a"}, {"name": "b"}],
        "keep_checkpoints": 3,
        "secrets": ["HF_TOKEN"],
        "eval": {"agent": "x", "env": "y", "grader": "z", "dataset": "a", "bundle": "k"},
        "lr_scheduler": "linear",
        "eval_every": 2,
    }
    first = client.post(f"/v1/projects/{pid}/runs", json={"kind": "sft", "spec": spec}, headers=h).json()
    gpu = FakeGPU(tmp_path / "gpu")
    seen = {}

    def peek(n):  # look at what the trainer got while it runs
        state = tmp_path / "gpu" / f"outputs/run-{first['id']}/trainer_state"
        for d in state.glob("checkpoint-*") if state.exists() else []:
            (d / "adapter_model.safetensors").write_bytes(b"w")
        if n == 0:
            seen["secrets"] = json.loads((tmp_path / "gpu" / f"runs/{first['id']}/secrets.json").read_text())
            seen["rows"] = (tmp_path / "gpu" / f"runs/{first['id']}/train.jsonl").read_text().count("\n")

    gpu.on_poll = peek
    assert Runner(gpu, SETTINGS, sleep=lambda s: None).execute(claim_next()).value == "succeeded"
    assert seen == {"secrets": {"HF_TOKEN": "hf_x"}, "rows": 6}
    assert gpu.spec["secrets_file"].endswith("secrets.json") and gpu.spec["lr_scheduler"] == "linear"
    assert "secrets" not in gpu.spec and "datasets" not in gpu.spec
    assert f"runs/{first['id']}/secrets.json" in gpu.removed

    cks = client.get(f"/v1/runs/{first['id']}/checkpoints", headers=h).json()
    assert [c["step"] for c in cks] == [2, 4, 6]  # step checkpoints kept, final adapter at 6
    assert all(c["r2_prefix"].startswith("runs/") for c in cks)
    evals = [r for r in client.get(f"/v1/projects/{pid}/runs", headers=h).json() if r["kind"] == "eval"]
    assert sorted(e["spec"]["checkpoint_id"] for e in evals) == sorted(c["id"] for c in cks)

    cont = client.post(f"/v1/runs/{first['id']}/continue", json={"steps": 10}, headers=h).json()
    assert cont["spec"]["max_steps"] == 10 and cont["spec"]["from_checkpoint"] == cks[-1]["id"]
    for e in evals:  # clear the queued evals so the continue run is next
        client.post(f"/v1/runs/{e['id']}/cancel", headers=h)
    gpu2 = FakeGPU(tmp_path / "gpu2")
    assert Runner(gpu2, SETTINGS, sleep=lambda s: None).execute(claim_next()).value == "succeeded"
    assert gpu2.spec["init_adapter"] == f"runs/{cont['id']}/init_adapter"
    assert f"runs/{cont['id']}/init_adapter" in gpu2.removed  # copied for the trainer, cleaned up after

    other = client.post(
        f"/v1/projects/{pid}/runs",
        json={"kind": "sft", "spec": {"model": "other/model", "dataset": "a", "from_checkpoint": cks[-1]["id"]}},
        headers=h,
    )
    assert other.status_code == 422 and "trained on" in other.json()["detail"]


def test_files_download_and_checkpoint_delete(client, make_user, tmp_path):
    h, pid = _setup(client, make_user)
    run = client.post(
        f"/v1/projects/{pid}/runs", json={"kind": "sft", "spec": {"model": "m", "dataset": "a"}}, headers=h
    ).json()
    Runner(FakeGPU(tmp_path / "g"), SETTINGS, sleep=lambda s: None).execute(claim_next())
    files = client.get(f"/v1/runs/{run['id']}/files", headers=h).json()
    assert {"adapter/adapter_model.safetensors", "summary.json"} <= {f["path"] for f in files}
    ck = client.get(f"/v1/runs/{run['id']}/checkpoints", headers=h).json()[-1]
    cf = client.get(f"/v1/checkpoints/{ck['id']}/files", headers=h).json()
    assert [f["path"] for f in cf] == ["adapter_model.safetensors"]
    assert client.get(cf[0]["url"].replace("http://testserver", "")).content == b"weights"
    assert client.get(f"/v1/runs/{run['id']}/files?prefix=../x", headers=h).status_code == 422

    with __import__("ancore_api.db", fromlist=["SessionLocal"]).SessionLocal() as s:
        from ancore_api.models import Checkpoint

        c = s.get(Checkpoint, ck["id"])
        c.promotion_status, c.promoted_prefix = "available", c.r2_prefix
        s.commit()
    dep = client.post(
        f"/v1/projects/{pid}/deployments", json={"name": "d", "checkpoint_id": ck["id"]}, headers=h
    ).json()
    assert client.delete(f"/v1/checkpoints/{ck['id']}", headers=h).status_code == 409
    client.delete(f"/v1/deployments/{dep['id']}", headers=h)
    assert client.delete(f"/v1/checkpoints/{ck['id']}", headers=h).status_code == 204
    assert client.get(f"/v1/checkpoints/{ck['id']}", headers=h).status_code == 404
    assert not any(
        f["path"].startswith("adapter/") for f in client.get(f"/v1/runs/{run['id']}/files", headers=h).json()
    )
