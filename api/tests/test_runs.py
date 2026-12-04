from sqlalchemy import select

from ancore_api import db
from ancore_api.models import Secret

SPEC = {"model": "Qwen/Qwen3-0.6B", "dataset": "wp", "lora_r": 16, "epochs": 1}


def _project(client, h, name="demo"):
    r = client.post("/v1/projects", json={"name": name}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_create_run_is_queued_with_spec_and_event(client, make_user):
    h = make_user()
    pid = _project(client, h)
    r = client.post(f"/v1/projects/{pid}/runs", json={"kind": "sft", "spec": SPEC}, headers=h)
    assert r.status_code == 201, r.text
    run = r.json()
    assert run["status"] == "queued" and run["spec"] == SPEC and run["kind"] == "sft"
    assert client.get(f"/v1/runs/{run['id']}", headers=h).json()["id"] == run["id"]
    events = client.get(f"/v1/runs/{run['id']}/events", headers=h).json()
    assert events[0]["message"] == "sft run queued"
    listed = client.get(f"/v1/projects/{pid}/runs?status=queued", headers=h).json()
    assert [x["id"] for x in listed] == [run["id"]]


def test_training_run_needs_a_model(client, make_user):
    h = make_user()
    pid = _project(client, h)
    r = client.post(f"/v1/projects/{pid}/runs", json={"kind": "sft", "spec": {}}, headers=h)
    assert r.status_code == 422


def test_run_lifecycle_and_bad_transition(client, make_user):
    h = make_user()
    pid = _project(client, h)
    rid = client.post(f"/v1/projects/{pid}/runs", json={"kind": "sft", "spec": SPEC}, headers=h).json()["id"]
    # queued -> running skips provisioning: refused
    assert client.post(f"/v1/runs/{rid}/status", json={"status": "running"}, headers=h).status_code == 409
    for s in ("provisioning", "running"):
        assert client.post(f"/v1/runs/{rid}/status", json={"status": s}, headers=h).status_code == 200
    run = client.post(f"/v1/runs/{rid}/status", json={"status": "succeeded"}, headers=h).json()
    assert run["started_at"] and run["finished_at"]
    # finished runs can't be cancelled
    assert client.post(f"/v1/runs/{rid}/cancel", headers=h).status_code == 409


def test_cancel_queued_run(client, make_user):
    h = make_user()
    pid = _project(client, h)
    rid = client.post(f"/v1/projects/{pid}/runs", json={"kind": "sft", "spec": SPEC}, headers=h).json()["id"]
    assert client.post(f"/v1/runs/{rid}/cancel", headers=h).json()["status"] == "cancelled"


def test_checkpoints_list_in_step_order(client, make_user):
    h = make_user()
    pid = _project(client, h)
    rid = client.post(f"/v1/projects/{pid}/runs", json={"kind": "sft", "spec": SPEC}, headers=h).json()["id"]
    for step in (50, 25):
        r = client.post(
            f"/v1/runs/{rid}/checkpoints",
            json={"step": step, "r2_prefix": f"runs/{rid}/ckpt-{step}", "metrics": {"loss": 3.0}},
            headers=h,
        )
        assert r.status_code == 201
    assert [c["step"] for c in client.get(f"/v1/runs/{rid}/checkpoints", headers=h).json()] == [25, 50]
    dup = client.post(f"/v1/runs/{rid}/checkpoints", json={"step": 25, "r2_prefix": "x"}, headers=h)
    assert dup.status_code == 409


def test_secrets_are_encrypted_and_never_returned(client, make_user):
    h = make_user()
    pid = _project(client, h)
    r = client.put(f"/v1/projects/{pid}/secrets/HF_TOKEN", json={"value": "hf_supersecret"}, headers=h)
    assert r.status_code == 200 and "value" not in r.json()
    assert "hf_supersecret" not in client.get(f"/v1/projects/{pid}/secrets", headers=h).text
    with db.SessionLocal() as s:
        stored = s.scalar(select(Secret)).value_encrypted
    assert b"hf_supersecret" not in stored


def test_dataset_starts_pending_and_names_are_unique(client, make_user):
    h = make_user()
    pid = _project(client, h)
    r = client.post(f"/v1/projects/{pid}/datasets", json={"name": "wp", "kind": "train"}, headers=h)
    assert r.status_code == 201 and r.json()["status"] == "pending"
    again = client.post(f"/v1/projects/{pid}/datasets", json={"name": "wp", "kind": "train"}, headers=h)
    assert again.status_code == 409
