"""What the console now does without the CLI: GRPO and workflows from pushed code, code pushed as a zip,
answers rated by hand, and where a queued run stands."""

import io
import zipfile
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from ancore_api import db
from ancore_api.models import EvalScore, MachineStatus, ProjectVersion, Run, RunKind, RunStatus


def _project(client, h, name="cf"):
    pid = client.post("/v1/projects", json={"name": name}, headers=h).json()["id"]
    for ds, kind in (("train", "train"), ("tasks", "eval")):
        d = client.post(f"/v1/projects/{pid}/datasets", json={"name": ds, "kind": kind}, headers=h).json()
        client.put(
            client.post(f"/v1/datasets/{d['id']}/upload", headers=h).json()["url"],
            content=b'{"prompt": "a", "completion": "b"}\n',
        )
        client.post(f"/v1/datasets/{d['id']}/finalize", headers=h)
    return pid


def _zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


YAML = "name: m\nagents:\n  a: code:A\nenvironments:\n  e: code:E\ngraders:\n  g: code:G\n"


def test_push_code_as_zip(client, make_user):
    h = make_user()
    pid = _project(client, h)
    up = lambda data, msg="": client.post(  # noqa: E731
        f"/v1/projects/{pid}/versions/upload?message={msg}", content=data, headers=h
    )
    v = up(_zip({"mycode/ancore.yaml": YAML, "mycode/code.py": "x = 1\n", "__MACOSX/._junk": "?"}), "first")
    assert v.status_code == 201, v.text
    v = v.json()
    assert v["version"] == 1 and v["message"] == "first"
    assert v["components"] == {"agents": ["a"], "environments": ["e"], "graders": ["g"]}
    again = up(_zip({"mycode/ancore.yaml": YAML, "mycode/code.py": "x = 1\n"})).json()
    assert again["version"] == 1  # the same files are the same version
    assert up(_zip({"code.py": "x = 1\n"})).json()["detail"].startswith("no ancore.yaml")
    assert "unsafe path" in up(_zip({"../evil.py": "x", "ancore.yaml": YAML})).json()["detail"]
    assert "zip or .tar.gz" in up(b"not an archive").json()["detail"]
    assert up(_zip({"ancore.yaml": "- a list"})).json()["detail"].startswith("ancore.yaml must be a mapping")


def test_grpo_and_workflow_from_pushed_code(client, make_user):
    h = make_user()
    pid = _project(client, h, "cf2")
    with db.SessionLocal() as s:
        s.add(
            ProjectVersion(
                project_id=pid,
                version=1,
                bundle="bundles/v1.tgz",
                sha256="a" * 64,
                components={"environments": ["e"], "graders": ["g"], "agents": ["a"]},
            )
        )
        s.commit()
    spec = {"model": "m", "dataset": "train", "env": "e", "grader": "g", "bundle": "version:latest"}
    r = client.post(f"/v1/projects/{pid}/runs", json={"kind": "grpo", "spec": spec}, headers=h)
    assert r.status_code == 201, r.text
    assert r.json()["spec"]["bundle"] == "bundles/v1.tgz" and r.json()["spec"]["code_version"] == 1
    bad = client.post(f"/v1/projects/{pid}/runs", json={"kind": "grpo", "spec": {**spec, "grader": "x"}}, headers=h)
    assert bad.status_code == 422 and "has no grader 'x'" in bad.json()["detail"]

    text = """
name: from-console
steps:
  - name: base
    type: eval
    spec: {agent: a, env: e, grader: g, dataset: tasks, model: m}
"""
    assert client.post(f"/v1/projects/{pid}/workflows/validate", json={"yaml": text}, headers=h).json()["ok"]
    bad = client.post(f"/v1/projects/{pid}/workflows/validate", json={"yaml": "steps: [unclosed"}, headers=h)
    assert bad.status_code == 422 and "valid YAML" in bad.json()["detail"]
    wf = client.post(f"/v1/projects/{pid}/workflows", json={"yaml": text}, headers=h)
    assert wf.status_code == 201, wf.text
    rid = wf.json()["state"]["base"]["run_id"]
    with db.SessionLocal() as s:
        assert s.get(Run, rid).spec["bundle"] == "bundles/v1.tgz"  # no bundle given: the latest pushed code


def test_rate_answers_and_agreement(client, make_user):
    h = make_user()
    pid = _project(client, h, "cf3")
    with db.SessionLocal() as s:
        run = Run(project_id=pid, kind=RunKind.eval, spec={"model": "m"}, status=RunStatus.succeeded)
        s.add(run)
        s.flush()
        for i, sc in enumerate((1.0, 0.2, 0.9)):
            s.add(EvalScore(run_id=run.id, task_id=str(i), score=sc, explanation=""))
        s.commit()
        rid = str(run.id)
    rate = lambda t, sc, note="": client.put(  # noqa: E731
        f"/v1/runs/{rid}/scores/{t}/rating", json={"score": sc, "note": note}, headers=h
    )
    assert rate("0", 1.0).json()["human_score"] == 1.0  # grader 1.0, person 1.0: agree
    assert rate("1", 0.0, "fine").json()["human_note"] == "fine"  # 0.2 vs 0: agree (both fail)
    assert rate("2", 0.0).status_code == 200  # 0.9 vs 0: disagree
    assert rate("9", 1.0).status_code == 404
    assert rate("0", 1.5).status_code == 422
    a = client.get(f"/v1/runs/{rid}/agreement", headers=h).json()
    assert a["rated"] == 3 and a["agree"] == 0.667 and a["mean_gap"] == 0.367
    rate("2", None)  # cleared
    assert client.get(f"/v1/runs/{rid}/agreement", headers=h).json()["rated"] == 2
    scores = {s["task_id"]: s for s in client.get(f"/v1/runs/{rid}/scores", headers=h).json()}
    assert scores["2"]["human_score"] is None and scores["0"]["rated_by"]


def test_queue_position_and_wait(client, make_user):
    h = make_user()
    pid = _project(client, h, "cf4")
    now = datetime.now(UTC)
    with db.SessionLocal() as s:
        s.add(MachineStatus(name="default", healthy=True, checked_at=now))
        # sft runs typically take 10 minutes (+1 min setup); one has been running for 4
        for i in range(3):
            s.add(
                Run(
                    project_id=pid,
                    kind=RunKind.sft,
                    spec={},
                    status=RunStatus.succeeded,
                    started_at=now - timedelta(hours=i + 1),
                    finished_at=now - timedelta(hours=i + 1) + timedelta(minutes=10),
                )
            )
        s.add(
            Run(
                project_id=pid,
                kind=RunKind.sft,
                spec={},
                status=RunStatus.running,
                started_at=now - timedelta(minutes=4),
            )
        )
        s.commit()
    a = client.post(
        f"/v1/projects/{pid}/runs", json={"kind": "sft", "spec": {"model": "m", "dataset": "train"}}, headers=h
    ).json()
    b = client.post(
        f"/v1/projects/{pid}/runs", json={"kind": "sft", "spec": {"model": "m", "dataset": "train"}}, headers=h
    ).json()
    q = client.get(f"/v1/projects/{pid}/queue", headers=h).json()
    assert q["machines_up"] == 1 and q["running"] == 1
    first, second = q["runs"][a["id"]], q["runs"][b["id"]]
    assert first["position"] == 1 and abs(first["wait_seconds"] - 7 * 60) < 5  # 11 min run, 4 done
    assert second["position"] == 2 and abs(second["wait_seconds"] - 18 * 60) < 5  # then a whole 11 min run
    with db.SessionLocal() as s:
        s.get(MachineStatus, "default").healthy = False
        s.commit()
    q = client.get(f"/v1/projects/{pid}/queue", headers=h).json()
    assert q["machines_up"] == 0 and q["runs"][a["id"]]["wait_seconds"] is None


def test_chat_models_lists_deployments_with_status(client, make_user):
    from ancore_api.models import Deployment, DeploymentStatus, ServingNode

    h = make_user()
    pid = _project(client, h, "chatp")
    with db.SessionLocal() as s:
        s.add(Deployment(project_id=pid, name="base-qwen", base_model="Qwen/Qwen3-0.6B", status=DeploymentStatus.ready))
        s.add(
            Deployment(
                project_id=pid, name="loading", base_model="Qwen/Qwen3-0.6B", status=DeploymentStatus.provisioning
            )
        )
        s.commit()
    r = client.get("/v1/chat/models", headers=h).json()
    by = {m["name"]: m for m in r["models"]}
    assert r["serving"] is False
    assert (
        by["base-qwen"]["status"] == "offline" and by["base-qwen"]["fine_tuned"] is False
    )  # ready, but nothing serves
    assert by["base-qwen"]["id"] == "chatp/base-qwen" and by["loading"]["status"] == "provisioning"
    with db.SessionLocal() as s:
        s.merge(
            ServingNode(
                id="default",
                base_model="Qwen/Qwen3-0.6B",
                url="http://127.0.0.1:9",
                healthy=True,
                desired=True,
                heartbeat_at=datetime.now(UTC),
            )
        )
        s.commit()
    r = client.get("/v1/chat/models", headers=h).json()
    assert r["serving"] is True and {m["name"]: m for m in r["models"]}["base-qwen"]["status"] == "ready"
    other = client.get("/v1/chat/models", headers=make_user("someone@else.com")).json()
    assert all(m["project"] != "chatp" for m in other["models"])  # only your own projects


def test_serving_says_how_long_start_and_stop_take(client, make_user):
    from ancore_api.models import ServingNode

    h = make_user()
    off = client.get("/v1/serving", headers=h).json()
    assert off["state"] == "off" and off["typical_start_seconds"] == 120 and off["eta_seconds"] is None
    st = client.post("/v1/serving/start", headers=h).json()
    assert st["state"] == "starting" and st["phase"] == "requested" and 100 <= st["eta_seconds"] <= 120
    from ancore_api.models import ServingSwitch

    with db.SessionLocal() as s:
        n = s.get(ServingNode, "default")
        n.message = "loading Qwen/Qwen3-0.6B on GPU"
        for sw in s.scalars(select(ServingSwitch)):
            sw.changed_at = datetime.now(UTC) - timedelta(seconds=40)
        s.commit()
    st = client.get("/v1/serving", headers=h).json()
    assert st["phase"] == "loading" and 75 <= st["eta_seconds"] <= 85 and st["seconds_since_change"] >= 40
    # the worker measures how long that start took once the model answers
    with db.SessionLocal() as s:
        n = s.get(ServingNode, "default")
        n.changed_at = datetime.now(UTC) - timedelta(seconds=90)
        s.commit()
    from ancore_worker.serving import ServingManager

    mgr = ServingManager.__new__(ServingManager)
    mgr.node_id, mgr.base, mgr.url = "default", "Qwen/Qwen3-0.6B", "http://127.0.0.1:9"
    mgr._set_node(healthy=True, message="serving 0 deployments")
    st = client.get("/v1/serving", headers=h).json()
    assert st["state"] == "serving" and 85 <= st["typical_start_seconds"] <= 95
    st = client.post("/v1/serving/stop", headers=h).json()
    assert st["state"] == "off"  # this workspace stops answering at once; the server unloads when nobody needs it


@pytest.mark.real_serving_switch
def test_serving_switches_and_models_are_independent_per_gpu(client, make_user):
    import uuid

    from ancore_api.models import (
        Checkpoint,
        Deployment,
        DeploymentStatus,
        GpuRental,
        Run,
        RunKind,
        RunStatus,
        ServingNode,
        ServingSwitch,
        User,
    )

    h = make_user("gpu-serving@example.com")
    pid = client.post("/v1/projects", json={"name": "gpu-serving"}, headers=h).json()["id"]
    first_node, second_node = f"gpu-{uuid.uuid4()}", f"gpu-{uuid.uuid4()}"
    with db.SessionLocal() as s:
        user = s.scalar(select(User).where(User.email == "gpu-serving@example.com"))
        first = GpuRental(
            org_id=user.org_id,
            user_id=user.id,
            provider="vast",
            offer_id=1,
            instance_id=101,
            gpu="RTX 4090",
            target_name=first_node,
            status="ready",
            is_default=True,
        )
        second = GpuRental(
            org_id=user.org_id,
            user_id=user.id,
            provider="vast",
            offer_id=2,
            instance_id=102,
            gpu="RTX 3090",
            target_name=second_node,
            status="ready",
        )
        training_run = Run(
            project_id=pid,
            kind=RunKind.sft,
            spec={"compute": second_node},
            status=RunStatus.succeeded,
        )
        s.add(training_run)
        s.flush()
        checkpoint = Checkpoint(run_id=training_run.id, step=10, r2_prefix=f"runs/{training_run.id}/10")
        same_gpu_run = Run(
            project_id=pid,
            kind=RunKind.sft,
            spec={"compute": second_node},
            status=RunStatus.succeeded,
        )
        s.add(same_gpu_run)
        s.flush()
        same_gpu_checkpoint = Checkpoint(
            run_id=same_gpu_run.id,
            step=10,
            r2_prefix=f"runs/{same_gpu_run.id}/10",
        )
        s.add(checkpoint)
        s.add(same_gpu_checkpoint)
        s.flush()
        s.add_all(
            [
                first,
                second,
                Deployment(
                    project_id=pid,
                    name="model-a",
                    checkpoint_id=checkpoint.id,
                    base_model="Qwen/Qwen3-0.6B",
                    gpu=first.target_name,
                    status=DeploymentStatus.provisioning,
                ),
                Deployment(
                    project_id=pid,
                    name="model-b",
                    base_model="Qwen/Qwen3-0.6B",
                    gpu=second.target_name,
                    status=DeploymentStatus.provisioning,
                ),
                Deployment(
                    project_id=pid,
                    name="model-c",
                    checkpoint_id=same_gpu_checkpoint.id,
                    base_model="Qwen/Qwen3-0.6B",
                    gpu=second.target_name,
                    status=DeploymentStatus.provisioning,
                ),
            ]
        )
        s.commit()
        org_id = user.org_id

    listed = client.get("/v1/serving/nodes", headers=h).json()["nodes"]
    by_id = {node["node_id"]: node for node in listed}
    first_models = {model["name"]: model for model in by_id[first_node]["models"]}
    second_models = {model["name"]: model for model in by_id[second_node]["models"]}
    assert first_models["gpu-serving/model-a"]["roles"] == ["serving"]
    assert second_models["gpu-serving/model-a"]["roles"] == ["training"]
    assert second_models["gpu-serving/model-b"]["roles"] == ["serving"]
    assert second_models["gpu-serving/model-c"]["roles"] == ["training", "serving"]
    model_b_id = second_models["gpu-serving/model-b"]["deployment_id"]
    model_c_id = second_models["gpu-serving/model-c"]["deployment_id"]
    assert second_models["gpu-serving/model-b"]["enabled"] is True

    a = client.post("/v1/serving/start", json={"node_id": first_node}, headers=h).json()
    assert a["state"] == "starting"
    with db.SessionLocal() as s:
        assert s.get(ServingSwitch, (org_id, first_node)).desired is True
        assert s.get(ServingSwitch, (org_id, second_node)) is None
        assert s.get(ServingNode, first_node).desired is True
        assert s.get(ServingNode, second_node).desired is False

    client.post("/v1/serving/start", json={"node_id": second_node}, headers=h)
    client.post("/v1/serving/stop", json={"node_id": first_node}, headers=h)
    with db.SessionLocal() as s:
        assert s.get(ServingSwitch, (org_id, first_node)).desired is False
        assert s.get(ServingSwitch, (org_id, second_node)).desired is True
        assert s.get(ServingNode, first_node).desired is False
        assert s.get(ServingNode, second_node).desired is True

    assert (
        client.post(f"/v1/deployments/{model_b_id}/serving", json={"enabled": False}, headers=h).json()["enabled"]
        is False
    )
    with db.SessionLocal() as s:
        assert s.get(ServingSwitch, (org_id, second_node)).desired is True  # model-c is still enabled
    assert (
        client.post(f"/v1/deployments/{model_c_id}/serving", json={"enabled": False}, headers=h).json()["enabled"]
        is False
    )
    with db.SessionLocal() as s:
        assert s.get(ServingSwitch, (org_id, second_node)).desired is False  # last model stops its workspace GPU
        assert s.get(ServingNode, second_node).desired is False
    assert (
        client.post(f"/v1/deployments/{model_b_id}/serving", json={"enabled": True}, headers=h).json()["enabled"]
        is True
    )
    with db.SessionLocal() as s:
        assert s.get(ServingSwitch, (org_id, second_node)).desired is True


@pytest.mark.real_serving_switch
def test_serving_is_switched_per_workspace(client, make_user, monkeypatch):
    from ancore_api import credits
    from ancore_api.models import CreditEntry, Deployment, DeploymentStatus, ServingNode, User
    from ancore_api.settings import get_settings

    a, b = make_user("a@x.com", org="team-a"), make_user("b@y.com", org="team-b")
    pa, pb = _project(client, a, "pa"), _project(client, b, "pb")
    with db.SessionLocal() as s:
        s.add(Deployment(project_id=pa, name="m", base_model="Qwen/Qwen3-0.6B", status=DeploymentStatus.ready))
        s.add(Deployment(project_id=pb, name="m", base_model="Qwen/Qwen3-0.6B", status=DeploymentStatus.ready))
        s.commit()

    assert client.post("/v1/serving/start", headers=a).json()["state"] == "starting"
    assert client.get("/v1/serving", headers=b).json()["state"] == "off"  # B's serving is untouched
    with db.SessionLocal() as s:
        assert s.get(ServingNode, "default").desired is True  # the shared server starts for A
    # the server comes up: A's models answer, B's don't
    with db.SessionLocal() as s:
        n = s.get(ServingNode, "default")
        n.healthy, n.url, n.heartbeat_at = True, "http://127.0.0.1:9", datetime.now(UTC)
        s.commit()
    assert {m["name"]: m["status"] for m in client.get("/v1/chat/models", headers=a).json()["models"]}["m"] == "ready"
    assert {m["name"]: m["status"] for m in client.get("/v1/chat/models", headers=b).json()["models"]}["m"] == "offline"
    r = client.post(
        "/v1/chat/completions", json={"model": "pb/m", "messages": [{"role": "user", "content": "hi"}]}, headers=b
    )
    assert r.status_code == 503 and "serving is off for this workspace" in r.json()["error"]["message"]
    sb = client.get("/v1/serving", headers=b).json()
    assert sb["state"] == "off" and sb["shared"] is True and sb["message"] is None  # nothing about A leaks

    # B switches on too; A switching off keeps the server up for B
    client.post("/v1/serving/start", headers=b)
    client.post("/v1/serving/stop", headers=a)
    with db.SessionLocal() as s:
        assert s.get(ServingNode, "default").desired is True
    assert client.get("/v1/serving", headers=a).json()["state"] == "off"
    # each workspace pays for its own time: only B (still on) is charged
    s_ = get_settings()
    monkeypatch.setattr(s_, "credits_enabled", True)
    monkeypatch.setattr(s_, "credit_serving_hour_usd", 3.6)
    with db.SessionLocal() as s:
        for email in ("a@x.com", "b@y.com"):  # both have credit; only the one serving pays
            u = s.scalar(select(User).where(User.email == email))
            s.add(CreditEntry(user_id=u.id, cents=500, kind="grant", note="test"))
        s.commit()
        node = s.get(ServingNode, "default")
        credits.bill_serving(s, node)  # starts the clock
        from ancore_api.models import ServingSwitch

        for sw in s.scalars(select(ServingSwitch)):
            if sw.billed_at:
                sw.billed_at = datetime.now(UTC) - timedelta(seconds=100)
        s.commit()
        credits.bill_serving(s, s.get(ServingNode, "default"))
        payers = {
            s.get(User, e.user_id).email for e in s.scalars(select(CreditEntry).where(CreditEntry.kind == "serving"))
        }
    assert payers == {"b@y.com"}
    client.post("/v1/serving/stop", headers=b)
    with db.SessionLocal() as s:
        assert s.get(ServingNode, "default").desired is False  # nobody needs it any more


@pytest.mark.real_serving_switch
def test_new_model_in_one_workspace_leaves_others_serving(client, make_user):
    """A deploy in one workspace must not make another workspace's serving look like it's restarting."""
    from ancore_api.models import Deployment, DeploymentStatus, ServingNode

    a, b = make_user("a@x.com", org="team-a"), make_user("b@y.com", org="team-b")
    pa, pb = _project(client, a, "pa"), _project(client, b, "pb")
    with db.SessionLocal() as s:
        s.add(Deployment(project_id=pa, name="m", base_model="Qwen/Qwen3-0.6B", status=DeploymentStatus.ready))
        s.add(Deployment(project_id=pb, name="old", base_model="Qwen/Qwen3-0.6B", status=DeploymentStatus.ready))
        s.commit()
    client.post("/v1/serving/start", headers=a)
    client.post("/v1/serving/start", headers=b)
    with db.SessionLocal() as s:
        n = s.get(ServingNode, "default")
        n.healthy, n.url, n.heartbeat_at, n.message = True, "http://127.0.0.1:9", datetime.now(UTC), "serving 2"
        s.commit()
    assert client.get("/v1/serving", headers=a).json()["state"] == "serving"
    assert client.get("/v1/serving", headers=b).json()["state"] == "serving"
    # B deploys a new model; it loads on its own card, nobody's serving restarts
    with db.SessionLocal() as s:
        s.add(Deployment(project_id=pb, name="new", base_model="Qwen/Qwen3-0.6B", status=DeploymentStatus.provisioning))
        s.commit()
    assert client.get("/v1/serving", headers=a).json()["state"] == "serving"
    assert client.get("/v1/serving", headers=b).json()["state"] == "serving"


def test_activity_lists_whats_in_progress_and_just_finished(client, make_user):
    from ancore_api.models import Run, RunKind, RunStatus

    a, b = make_user("a@x.com", org="team-a"), make_user("b@y.com", org="team-b")
    pa, pb = _project(client, a, "pa"), _project(client, b, "pb")
    with db.SessionLocal() as s:
        s.add(Run(project_id=pa, kind=RunKind.sft, spec={"model": "Qwen/Qwen3-0.6B"}, status=RunStatus.running))
        s.add(
            Run(
                project_id=pa,
                kind=RunKind.eval,
                spec={"model": "m"},
                status=RunStatus.failed,
                finished_at=datetime.now(UTC),
                error="CUDA out of memory",
            )
        )
        s.add(Run(project_id=pb, kind=RunKind.sft, spec={"model": "m"}, status=RunStatus.queued))
        s.commit()
    out = client.get("/v1/activity", headers=a).json()
    assert out["active"] == 1
    kinds = [(i["type"], i["status"], i["active"]) for i in out["items"]]
    assert kinds == [("run", "running", True), ("run", "failed", False)]  # B's run isn't visible
    assert out["items"][0]["href"].startswith("/runs/") and out["items"][1]["error"] == "CUDA out of memory"
    est = client.post(f"/v1/projects/{pa}/runs/estimate", json={"kind": "eval", "spec": {"model": "m"}}, headers=a)
    assert est.json()["estimate"]["seconds"] > 0


@pytest.mark.real_serving_switch
def test_serving_follows_deployments_when_their_gpu_changes(client, make_user):
    """A model being served keeps being served when it lands on another GPU: moved by hand, its workspace's GPU
    becoming the default, or that GPU given back."""
    from ancore_api import rentals, serving_switch
    from ancore_api.models import Deployment, DeploymentStatus, GpuRental, User

    h = make_user("follow@x.com")
    pid = _project(client, h, "p")
    with db.SessionLocal() as s:
        user = s.scalar(select(User).where(User.email == "follow@x.com"))
        org = user.org_id
        s.add(Deployment(project_id=pid, name="m", base_model="Qwen/Qwen3-0.6B", status=DeploymentStatus.ready))
        s.commit()
    client.post("/v1/serving/start", headers=h)  # on the shared GPU
    with db.SessionLocal() as s:
        assert serving_switch.is_on(s, org, "default")
        r = GpuRental(
            org_id=org,
            user_id=user.id,
            provider="vast",
            offer_id=1,
            gpu="RTX 3090",
            vram_mib=24576,
            status="ready",
            target_name="gpu-follow",
            price_hourly_usd=0.2,
        )
        s.add(r)
        s.flush()
        rentals.set_default(s, org, "gpu-follow")  # the model now belongs on the rented GPU
        s.commit()
        assert serving_switch.is_on(s, org, "gpu-follow") and not serving_switch.is_on(s, org, "default")
        rentals._end(s, r, "ended", "stopped")  # given back: back on the shared GPU, still served
        s.commit()
        assert serving_switch.is_on(s, org, "default") and not serving_switch.is_on(s, org, "gpu-follow")


def test_shared_gpu_card_shows_only_when_something_is_on_it(client, make_user):
    from ancore_api.models import Deployment, DeploymentStatus

    h = make_user("empty@x.com")
    assert client.get("/v1/serving/nodes", headers=h).json()["nodes"] == []
    pid = _project(client, h, "p")
    with db.SessionLocal() as s:
        s.add(Deployment(project_id=pid, name="m", base_model="Qwen/Qwen3-0.6B", status=DeploymentStatus.ready))
        s.commit()
    assert [n["node_id"] for n in client.get("/v1/serving/nodes", headers=h).json()["nodes"]] == ["default"]
