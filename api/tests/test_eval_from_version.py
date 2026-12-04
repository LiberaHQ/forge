"""The console's New eval form: an eval that names a pushed code version and a training run."""

from test_worker import SETTINGS, FakeGPU  # noqa: F401

from ancore_api import db
from ancore_api.models import ProjectVersion, Run
from ancore_worker.runner import Runner, claim_next


def test_eval_from_pushed_code_and_training_run(client, make_user, tmp_path):
    h = make_user()
    pid = client.post("/v1/projects", json={"name": "ev"}, headers=h).json()["id"]
    for name, kind in (("wp", "train"), ("prompts", "eval")):
        d = client.post(f"/v1/projects/{pid}/datasets", json={"name": name, "kind": kind}, headers=h).json()
        client.put(
            client.post(f"/v1/datasets/{d['id']}/upload", headers=h).json()["url"],
            content=b'{"prompt": "a", "completion": "b"}\n',
        )
        client.post(f"/v1/datasets/{d['id']}/finalize", headers=h)
    spec = {"model": "m", "dataset": "wp"}
    train = client.post(f"/v1/projects/{pid}/runs", json={"kind": "sft", "spec": spec}, headers=h).json()
    ev = {"bundle": "version:latest", "dataset": "prompts", "agent": "story", "env": "story", "grader": "repetition"}

    r = client.post(f"/v1/projects/{pid}/runs", json={"kind": "eval", "spec": {**ev, "model": "m"}}, headers=h)
    assert r.status_code == 422 and "push your code first" in r.json()["detail"]

    with db.SessionLocal() as s:
        comps = {"agents": ["story"], "environments": ["story"], "graders": ["repetition"]}
        s.add(ProjectVersion(project_id=pid, version=1, bundle="bundles/v1.tgz", sha256="a" * 64, components=comps))
        s.add(ProjectVersion(project_id=pid, version=2, bundle="bundles/v2.tgz", sha256="b" * 64, components=comps))
        s.commit()

    r = client.post(f"/v1/projects/{pid}/runs", json={"kind": "eval", "spec": {**ev, "run_id": train["id"]}}, headers=h)
    assert r.status_code == 422 and "no finished checkpoint" in r.json()["detail"]
    assert Runner(FakeGPU(tmp_path / "g"), SETTINGS, sleep=lambda s: None).execute(claim_next()).value == "succeeded"

    bad = {**ev, "grader": "nope", "run_id": train["id"]}
    r = client.post(f"/v1/projects/{pid}/runs", json={"kind": "eval", "spec": bad}, headers=h)
    assert r.status_code == 422 and "has no grader 'nope' (it has: repetition)" in r.json()["detail"]

    out = client.post(
        f"/v1/projects/{pid}/runs", json={"kind": "eval", "spec": {**ev, "run_id": train["id"]}}, headers=h
    )
    assert out.status_code == 201, out.text
    s = out.json()["spec"]
    assert s["bundle"] == "bundles/v2.tgz" and s["code_version"] == 2 and s["project_file"] == "ancore.yaml"
    assert s["model"] == "m" and s["checkpoint_id"]
    with db.SessionLocal() as ses:
        assert ses.get(Run, train["id"]).status.value == "succeeded"
    pinned = client.post(
        f"/v1/projects/{pid}/runs",
        json={"kind": "eval", "spec": {**ev, "bundle": "version:1", "model": "m"}},
        headers=h,
    ).json()
    assert pinned["spec"]["bundle"] == "bundles/v1.tgz" and pinned["spec"]["code_version"] == 1
