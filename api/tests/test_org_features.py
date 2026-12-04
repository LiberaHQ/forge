"""Pipelines, collections, run tags, project versions, org secrets, billing and the monthly budget."""

import json

from test_worker import CHAT, SETTINGS, FakeGPU  # noqa: F401

from ancore_api import db
from ancore_api.models import Run
from ancore_api.settings import get_settings
from ancore_common.bundle import make_bundle
from ancore_worker.runner import Runner, claim_next

PIPE = """
def make(ctx):
    n = ctx.params.get("n", 2)
    for row in ctx.read("src"):
        for i in range(n):
            yield {"prompt": row["prompt"] + f" #{i}", "completion": ctx.secret("TOKEN")[:2]}

def broken(ctx):
    yield {"nonsense": 1}
"""


def _project(client, make_user, tmp_path):
    h = make_user()
    pid = client.post("/v1/projects", json={"name": "p"}, headers=h).json()["id"]
    d = client.post(f"/v1/projects/{pid}/datasets", json={"name": "src", "kind": "train"}, headers=h).json()
    url = client.post(f"/v1/datasets/{d['id']}/upload", headers=h).json()["url"]
    client.put(url, content=b'{"prompt": "a", "completion": "b"}\n{"prompt": "c", "completion": "d"}\n')
    client.post(f"/v1/datasets/{d['id']}/finalize", headers=h)
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "pipes.py").write_text(PIPE)
    (proj / "ancore.yaml").write_text("pipelines:\n  make: pipes:make\n  broken: pipes:broken\n")
    blob, sha, _ = make_bundle(proj)
    b = client.post(f"/v1/projects/{pid}/bundles", json={"sha256": sha}, headers=h).json()
    client.put(b["upload_url"].replace("http://testserver", ""), content=blob)
    return h, pid, b["key"], sha


def test_pipeline_writes_a_dataset(client, make_user, tmp_path):
    h, pid, key, _ = _project(client, make_user, tmp_path)
    client.put("/v1/org/secrets/TOKEN", json={"value": "org-value"}, headers=h)
    spec = {
        "pipeline": "make",
        "bundle": key,
        "output": "made",
        "inputs": ["src"],
        "params": {"n": 3},
        "secrets": ["TOKEN"],
    }
    run = client.post(
        f"/v1/projects/{pid}/runs", json={"kind": "pipeline", "spec": spec, "tags": ["data"]}, headers=h
    ).json()
    assert run["tags"] == ["data"]
    assert Runner(FakeGPU(tmp_path / "g"), SETTINGS).execute(claim_next()).value == "succeeded"
    r = client.get(f"/v1/runs/{run['id']}", headers=h).json()
    assert r["result"] == {"dataset": "made", "rows": 6}
    d = next(x for x in client.get(f"/v1/projects/{pid}/datasets", headers=h).json() if x["name"] == "made")
    rows = client.get(f"/v1/datasets/{d['id']}/preview", headers=h).json()
    assert rows[0]["completion"] == "or" and rows[2]["prompt"] == "a #2"  # the org secret reached the pipeline

    client.put(f"/v1/projects/{pid}/secrets/TOKEN", json={"value": "project-value"}, headers=h)
    again = {**spec, "overwrite": True}
    client.post(f"/v1/projects/{pid}/runs", json={"kind": "pipeline", "spec": again}, headers=h)
    Runner(FakeGPU(tmp_path / "g"), SETTINGS).execute(claim_next())
    rows = client.get(f"/v1/datasets/{d['id']}/preview", headers=h).json()
    assert rows[0]["completion"] == "pr"  # the project secret wins

    bad = {**spec, "pipeline": "broken", "output": "junk"}
    b = client.post(f"/v1/projects/{pid}/runs", json={"kind": "pipeline", "spec": bad}, headers=h).json()
    assert Runner(FakeGPU(tmp_path / "g"), SETTINGS).execute(claim_next()).value == "failed"
    assert "not a valid dataset" in client.get(f"/v1/runs/{b['id']}", headers=h).json()["error"]
    assert [r["id"] for r in client.get(f"/v1/projects/{pid}/runs?tag=data", headers=h).json()] == [run["id"]]


def test_collections_tags_versions_billing_budget(client, make_user, tmp_path, monkeypatch):
    h, pid, key, sha = _project(client, make_user, tmp_path)
    run = client.post(
        f"/v1/projects/{pid}/runs",
        json={"kind": "sft", "spec": {"model": "m", "dataset": "src", "bundle": key}},
        headers=h,
    ).json()
    t = client.post(f"/v1/runs/{run['id']}/tags", json={"add": ["v3", "stories"]}, headers=h).json()
    assert t["tags"] == ["stories", "v3"]
    c = client.post(
        f"/v1/projects/{pid}/collections", json={"name": "release-1", "description": "v3"}, headers=h
    ).json()
    c = client.post(
        f"/v1/collections/{c['id']}/items", json={"kind": "run", "id": run["id"], "note": "base"}, headers=h
    ).json()
    assert c["items"][0]["note"] == "base" and c["items"][0]["status"] == "queued"
    assert (
        client.post(f"/v1/collections/{c['id']}/items", json={"kind": "run", "id": pid}, headers=h).status_code == 404
    )

    v = client.post(
        f"/v1/projects/{pid}/versions", json={"bundle": key, "sha256": sha, "message": "first"}, headers=h
    ).json()
    assert v["version"] == 1
    assert (
        client.post(f"/v1/projects/{pid}/versions", json={"bundle": key, "sha256": sha}, headers=h).json()["version"]
        == 1
    )
    got = client.get(f"/v1/projects/{pid}/versions/1", headers=h).json()
    assert got["runs"][0]["id"] == run["id"] and got["download_url"]

    with db.SessionLocal() as s:
        r = s.get(Run, run["id"])
        r.cost_estimate_usd = 0.42
        s.commit()
    b = client.get("/v1/billing", headers=h).json()
    assert b["runs"]["total_usd"] == 0.42 and b["runs"]["by_project"] == {"p": 0.42}

    monkeypatch.setattr(get_settings(), "monthly_budget_usd", 0.4)
    assert claim_next() is None  # over budget: the queued run fails instead of starting
    assert "monthly budget" in client.get(f"/v1/runs/{run['id']}", headers=h).json()["error"]
    assert client.get("/v1/org/secrets", headers=h).json() == []
    json.dumps(b)


def test_statements(client, make_user, tmp_path, monkeypatch):
    from datetime import UTC, datetime

    h, pid, key, _ = _project(client, make_user, tmp_path)
    monkeypatch.setattr(get_settings(), "price_output_per_mtok_usd", 2.0)
    run = client.post(
        f"/v1/projects/{pid}/runs", json={"kind": "sft", "spec": {"model": "m", "dataset": "src"}}, headers=h
    ).json()
    with db.SessionLocal() as s:
        s.get(Run, run["id"]).cost_estimate_usd = 0.25
        s.commit()
    month = datetime.now(UTC).strftime("%Y-%m")
    st = client.get(f"/v1/billing/statements/{month}", headers=h).json()
    assert st["gpu_usd"] == 0.25 and st["status"] == "open" and st["lines"][0]["item"].startswith("sft run")
    csv = client.get(f"/v1/billing/statements/{month}?format=csv", headers=h)
    assert csv.headers["content-type"].startswith("text/csv") and "total" in csv.text
    lst = client.get("/v1/billing/statements?months=3", headers=h).json()
    assert len(lst) == 3 and lst[0]["month"] == month and lst[0]["total_usd"] == 0.25
    assert client.get("/v1/billing/statements/2026-13", headers=h).status_code == 422
