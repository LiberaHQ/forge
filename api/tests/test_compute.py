"""Compute targets: runs go to the machine their project (or spec) names; each machine's worker only takes its own."""

from test_worker import CHAT, SETTINGS, FakeGPU  # noqa: F401

from ancore_worker.runner import Runner, claim_next, orphaned_runs


def test_compute_targets_and_project_settings(client, make_user, tmp_path):
    h = make_user()
    pid = client.post("/v1/projects", json={"name": "p"}, headers=h).json()["id"]
    d = client.post(f"/v1/projects/{pid}/datasets", json={"name": "wp", "kind": "train"}, headers=h).json()
    client.put(
        client.post(f"/v1/datasets/{d['id']}/upload", headers=h).json()["url"],
        content=b'{"prompt": "a", "completion": "b"}\n',
    )
    client.post(f"/v1/datasets/{d['id']}/finalize", headers=h)
    c = client.post(
        "/v1/org/compute",
        json={"name": "big", "ssh_host": "10.0.0.5", "ssh_port": 2222, "gpu": "RTX 4090", "hourly_usd": 0.4},
        headers=h,
    ).json()
    assert c["start_worker"].endswith("--compute big") and c["worker_online"] is False
    assert client.get("/v1/org/compute", headers=h).json()["storage"]["backend"] == "local"
    assert client.patch(f"/v1/projects/{pid}/settings", json={"compute": "nope"}, headers=h).status_code == 422
    assert client.patch(
        f"/v1/projects/{pid}/settings", json={"compute": "big", "harness": "hosted"}, headers=h
    ).json() == {"compute": "big", "harness": "hosted"}

    spec = {"model": "m", "dataset": "wp"}
    on_big = client.post(f"/v1/projects/{pid}/runs", json={"kind": "sft", "spec": spec}, headers=h).json()
    assert on_big["spec"]["compute"] == "big"
    client.patch(f"/v1/projects/{pid}/settings", json={"compute": ""}, headers=h)
    on_default = client.post(f"/v1/projects/{pid}/runs", json={"kind": "sft", "spec": spec}, headers=h).json()
    assert "compute" not in on_default["spec"]
    assert (
        client.post(
            f"/v1/projects/{pid}/runs", json={"kind": "sft", "spec": {**spec, "compute": "x"}}, headers=h
        ).status_code
        == 422
    )

    assert str(claim_next()) == on_default["id"]  # the default worker skips the big machine's run
    assert claim_next() is None
    assert str(claim_next("big")) == on_big["id"]
    assert Runner(FakeGPU(tmp_path / "big"), SETTINGS, sleep=lambda s: None).execute(on_big["id"]).value == "succeeded"
    assert orphaned_runs("big") == [] and orphaned_runs() == []


def test_pool_shares_runs_moves_failures_and_serving(client, make_user, tmp_path):
    from datetime import UTC, datetime

    from ancore_api import db
    from ancore_api.models import MachineStatus, Run, ServingNode
    from ancore_worker.pool import another_idle_machine, choose_serving_machine
    from ancore_worker.provider import ProviderError

    h = make_user()
    pid = client.post("/v1/projects", json={"name": "pool"}, headers=h).json()["id"]
    d = client.post(f"/v1/projects/{pid}/datasets", json={"name": "wp", "kind": "train"}, headers=h).json()
    client.put(
        client.post(f"/v1/datasets/{d['id']}/upload", headers=h).json()["url"],
        content=b'{"prompt": "a", "completion": "b"}\n',
    )
    client.post(f"/v1/datasets/{d['id']}/finalize", headers=h)
    client.post("/v1/org/compute", json={"name": "big", "ssh_host": "10.0.0.5"}, headers=h)
    spec = {"model": "m", "dataset": "wp"}

    # a run that names no machine goes to any worker; the one that takes it records where it runs
    run = client.post(f"/v1/projects/{pid}/runs", json={"kind": "sft", "spec": spec}, headers=h).json()
    assert claim_next("big", pinned_only=True) is None
    assert str(claim_next("big")) == run["id"]
    with db.SessionLocal() as s:
        r = s.get(Run, run["id"])
        assert r.spec["compute"] == "big" and r.spec["auto_compute"] is True

    # big can't be reached while setting up: the run goes back in the queue for another machine, not failed
    class Down(FakeGPU):
        def prepare(self, trainer_dir):
            raise ProviderError("ssh connection failed: Connection refused")

    assert Runner(Down(tmp_path / "d"), SETTINGS, sleep=lambda s: None, name="big").execute(run["id"]).value == "queued"
    with db.SessionLocal() as s:
        r = s.get(Run, run["id"])
        assert r.spec["avoid"] == ["big"] and "compute" not in r.spec and r.spec["moves"] == 1
    assert claim_next("big") is None  # not back to the machine that failed
    assert str(claim_next()) == run["id"]
    assert Runner(FakeGPU(tmp_path / "ok"), SETTINGS, sleep=lambda s: None).execute(run["id"]).value == "succeeded"

    # serving moves off a machine that stops answering, and the serving machine leaves jobs to idle ones
    now = datetime.now(UTC)
    with db.SessionLocal() as s:
        s.add(MachineStatus(name="default", healthy=False, checked_at=now))
        s.add(MachineStatus(name="big", healthy=True, checked_at=now))
        node = s.get(ServingNode, "default") or ServingNode(id="default", base_model="m")
        node.desired, node.machine = True, "default"
        s.merge(node)
        s.commit()
    assert choose_serving_machine() == "big"
    assert choose_serving_machine() is None  # stays while big is fine
    assert another_idle_machine("big") is False  # big serves and the other machine is down
    with db.SessionLocal() as s:
        s.get(MachineStatus, "default").healthy = True
        s.commit()
    assert another_idle_machine("big") is True
    out = client.get("/v1/org/compute", headers=h).json()
    assert out["default_machine"]["healthy"] is True and out["targets"][0]["serving"] is True


def test_serving_moves_off_a_machine_busy_with_a_job(client, make_user):
    import uuid
    from datetime import UTC, datetime, timedelta

    from ancore_api import db
    from ancore_api.models import MachineStatus, ServingNode
    from ancore_worker.pool import choose_serving_machine

    now = datetime.now(UTC)
    with db.SessionLocal() as s:
        # the default machine is training (its worker is tied up, so its last check is old) and rtx2070 is free
        s.add(
            MachineStatus(
                name="default", healthy=True, checked_at=now - timedelta(minutes=25), busy_run_id=uuid.uuid4()
            )
        )
        s.add(MachineStatus(name="rtx2070", healthy=True, checked_at=now))
        s.merge(ServingNode(id="default", base_model="m", desired=True, machine="default"))
        s.commit()
    assert choose_serving_machine() == "rtx2070"  # any worker can move it, not only the busy one
    with db.SessionLocal() as s:
        # busy but fresh, with a free machine next to it: still moves
        s.get(ServingNode, "default").machine = "default"
        s.get(MachineStatus, "default").checked_at = now
        s.commit()
    assert choose_serving_machine() == "rtx2070"
    with db.SessionLocal() as s:  # the only machine up is busy: serving stays and waits for it
        s.get(ServingNode, "default").machine = "default"
        s.get(MachineStatus, "rtx2070").healthy = False
        s.commit()
    assert choose_serving_machine() is None


def test_serving_stays_while_its_machine_is_busy_loading_models(client, make_user):
    """The serving machine's worker probes late while it copies adapters; serving's heartbeat keeps it in place."""
    from datetime import UTC, datetime, timedelta

    from ancore_api import db
    from ancore_api.models import MachineStatus, ServingNode
    from ancore_worker.pool import choose_serving_machine

    now = datetime.now(UTC)
    with db.SessionLocal() as s:
        s.add(MachineStatus(name="default", healthy=True, checked_at=now - timedelta(minutes=5)))
        s.add(MachineStatus(name="rtx2070", healthy=True, checked_at=now))
        n = s.get(ServingNode, "default") or ServingNode(id="default", base_model="Qwen/Qwen3-0.6B")
        n.desired, n.healthy, n.machine, n.heartbeat_at = True, True, "default", now
        s.merge(n)
        s.commit()
    assert choose_serving_machine() is None
    with db.SessionLocal() as s:  # serving itself went quiet too: now it moves
        s.get(ServingNode, "default").heartbeat_at = now - timedelta(minutes=5)
        s.commit()
    assert choose_serving_machine() == "rtx2070"
