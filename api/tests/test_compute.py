"""Compute targets: runs go to the machine their project (or spec) names; each machine's worker only takes its own."""

from test_worker import CHAT, SETTINGS, FakeGPU  # noqa: F401

from forge_worker.runner import Runner, claim_next, orphaned_runs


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
