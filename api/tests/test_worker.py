"""The worker end to end with a fake GPU machine (a temp folder standing in for SSH)."""

import hashlib
import json
import shutil
from pathlib import Path

import pytest
from sqlalchemy import select

from ancore_api import db
from ancore_api.models import ComputeTarget, Run, RunStatus, User
from ancore_api.storage import get_storage
from ancore_worker import pool
from ancore_worker.provider import SSHProvider
from ancore_worker.runner import Runner, build_spec, claim_next
from ancore_worker.settings import WorkerSettings

CHAT = {"messages": [{"role": "user", "content": "q"}, {"role": "assistant", "content": "a"}]}


def test_ssh_provider_uses_configured_identity_file():
    provider = SSHProvider(WorkerSettings(ssh_host="gpu.example", ssh_identity_file="~/.ssh/id_ed25519"))
    identity_index = provider.ssh_base.index("-i")
    assert provider.ssh_base[identity_index + 1] == str(Path.home() / ".ssh" / "id_ed25519")
    assert provider.ssh_base[provider.ssh_base.index("-o", identity_index) + 1] == "IdentitiesOnly=yes"


def test_ssh_provider_accepts_new_host_keys_only_when_enabled():
    rental = SSHProvider(WorkerSettings(ssh_host="gpu.example", ssh_accept_new_host_keys=True))
    default = SSHProvider(WorkerSettings(ssh_host="gpu.example"))

    assert "StrictHostKeyChecking=accept-new" in rental.ssh_base
    assert "StrictHostKeyChecking=accept-new" not in default.ssh_base


def test_ssh_provider_reinstalls_when_gpu_requirements_change(tmp_path, monkeypatch):
    requirements = tmp_path / "requirements-gpu.txt"
    requirements.write_text("trl>=0.21,<0.22\n")
    setup_script = tmp_path / "scripts" / "setup_gpu.sh"
    setup_script.parent.mkdir()
    setup_script.write_text("echo setup\n")
    setup_files = [
        setup_script,
        tmp_path / "ancore_trainer" / "gpu_setup.py",
        tmp_path / "ancore_trainer" / "check_env.py",
    ]
    for path in setup_files[1:]:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# {path.name}\n")
    provider = SSHProvider(WorkerSettings(ssh_host="gpu.example"))
    commands = []

    def fake_sh(command, **kwargs):
        commands.append(command)
        if "nvidia-smi --query-gpu=uuid,name,compute_cap,driver_version" in command:
            return "GPU-123, NVIDIA RTX, 12.0, 595.112.07\n"
        if "import torch;" in command and "torch.__version__" in command:
            return "2.7.0+cu128\n12.8\n"
        return ""

    monkeypatch.setattr(provider, "sh", fake_sh)
    monkeypatch.setattr(provider, "_rsync", lambda *args, **kwargs: None)

    provider.prepare(tmp_path)

    gpu_fingerprint = "GPU-123, NVIDIA RTX, 12.0, 595.112.07"
    torch_fingerprint = "2.7.0+cu128\n12.8"
    runtime_hash = hashlib.sha256(f"{gpu_fingerprint}\n{torch_fingerprint}".encode()).hexdigest()
    setup_hash = hashlib.sha256(b"".join(path.read_bytes() for path in setup_files)).hexdigest()
    requirements_hash = hashlib.sha256(requirements.read_bytes()).hexdigest()
    env_stamp = f"{provider.s.python}:{requirements_hash}:{setup_hash}:{runtime_hash}"
    assert any("setup_gpu.sh" in command for command in commands)
    assert any("nvidia-smi --query-gpu=uuid,name,compute_cap,driver_version" in command for command in commands)
    assert env_stamp in commands[-1]


def test_pool_restarts_worker_when_compute_endpoint_changes(make_user, monkeypatch):
    class FakeProcess:
        def __init__(self):
            self.returncode = None

        def poll(self):
            return self.returncode

        def terminate(self):
            self.returncode = 0

        def wait(self, timeout):
            return self.returncode

    make_user("pool@example.com")
    with db.SessionLocal() as s:
        user = s.scalar(select(User).where(User.email == "pool@example.com"))
        target = ComputeTarget(
            org_id=user.org_id,
            name="pool-test",
            ssh_host="127.0.0.1",
            ssh_port=23001,
            ssh_user="root",
        )
        s.add(target)
        s.commit()
        name = target.name

    started = []

    def fake_popen(args):
        proc = FakeProcess()
        started.append((args, proc))
        return proc

    monkeypatch.setattr(pool.subprocess, "Popen", fake_popen)
    supervisor = pool.Supervisor()
    try:
        supervisor.tick()
        with db.SessionLocal() as s:
            target = s.scalar(select(ComputeTarget).where(ComputeTarget.name == name))
            target.ssh_port = 23002
            s.commit()
        supervisor.at = 0
        supervisor.tick()
        assert len(started) == 2
        assert started[0][1].returncode == 0
        assert supervisor.endpoints[name] == ("127.0.0.1", 23002, "root")
    finally:
        supervisor.stop_all()


class FakeGPU:
    """Pretends to train: each poll appends metrics; after `steps` polls it writes the adapter."""

    def __init__(self, root: Path, fail: bool = False, on_poll=None, polls: int = 3):
        self.root, self.fail, self.on_poll, self.polls = root, fail, on_poll, polls
        self.workdir = str(root)
        self.n, self.killed, self.removed = 0, False, []

    def _p(self, rel):
        return self.root / rel

    def prepare(self, trainer_dir):
        self.prepared = True

    def put_dir(self, local, remote_rel):
        shutil.copytree(local, self._p(remote_rel), dirs_exist_ok=True)

    def put_file(self, local, remote_rel):
        self._p(remote_rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(local, self._p(remote_rel))

    def start(self, module, args, log_rel):
        spec_rel = args[args.index("--config") + 1]
        self.spec = json.loads(self._p(spec_rel).read_text())
        self.out = self._p(self.spec["output_dir"])
        (self.out / "trainer_state").mkdir(parents=True)
        self._p(log_rel).write_text("  0%| 0/6 [00:00<?, ?it/s]\n")
        self.log = self._p(log_rel)
        return 4242

    def is_alive(self, pid):
        if self.on_poll:
            self.on_poll(self.n)
        if self.killed or getattr(self, "done", False):
            return False
        self.n += 1
        with (self.out / "metrics.jsonl").open("a") as f:
            f.write(json.dumps({"step": self.n * 2, "loss": 4.0 - self.n, "learning_rate": 1e-4}) + "\n")
        (self.out / "trainer_state" / f"checkpoint-{self.n * 2}").mkdir()
        if self.n < self.polls:
            return True
        self.done = True
        if self.fail:
            self.log.write_text("Traceback...\ntorch.OutOfMemoryError: CUDA out of memory\n")
        else:
            (self.out / "adapter").mkdir()
            (self.out / "adapter" / "adapter_model.safetensors").write_bytes(b"weights")
            (self.out / "summary.json").write_text(
                json.dumps({"steps": self.n * 2, "first_loss": 3.0, "last_loss": 4.0 - self.n, "runtime_min": 1.0})
            )
        return False

    def kill(self, pid):
        self.killed = True

    def kill_if(self, pid, marker):
        self.killed_marked = (pid, marker)
        self.killed = True
        return True

    def read_lines(self, rel, start):
        p = self._p(rel)
        return p.read_text().splitlines()[start:] if p.exists() else []

    def read_text(self, rel):
        p = self._p(rel)
        return p.read_text() if p.exists() else None

    def list_dir(self, rel):
        p = self._p(rel)
        return sorted(x.name for x in p.iterdir()) if p.exists() else []

    def fetch_dir(self, rel, local):
        shutil.copytree(self._p(rel), local)

    def remove(self, rel):
        self.removed.append(rel)
        shutil.rmtree(self._p(rel), ignore_errors=True) if self._p(rel).is_dir() else self._p(rel).unlink(
            missing_ok=True
        )


@pytest.fixture
def queued_run(client, make_user):
    h = make_user()
    pid = client.post("/v1/projects", json={"name": "p"}, headers=h).json()["id"]
    d = client.post(f"/v1/projects/{pid}/datasets", json={"name": "wp", "kind": "train"}, headers=h).json()
    url = client.post(f"/v1/datasets/{d['id']}/upload", headers=h).json()["url"]
    client.put(url, content="\n".join(json.dumps(CHAT) for _ in range(4)).encode())
    client.post(f"/v1/datasets/{d['id']}/finalize", headers=h)
    spec = {"model": "Qwen/Qwen3-0.6B", "dataset": "wp", "lora_r": 8, "made_up": 1}
    run = client.post(f"/v1/projects/{pid}/runs", json={"kind": "sft", "spec": spec}, headers=h).json()
    return run, h


SETTINGS = WorkerSettings(ssh_host="fake", poll_seconds=0, hourly_usd=0.06)


def events(client, h, rid):
    return [e["message"] for e in client.get(f"/v1/runs/{rid}/events", headers=h).json()]


def test_build_spec_maps_dataset_and_drops_unknown_keys():
    spec, warnings = build_spec(
        {"model": "m", "dataset": "wp", "lora_r": 8, "zzz": 1}, "abc", {"model", "lora_r", "dataset", "output_dir"}
    )
    assert spec == {"model": "m", "lora_r": 8, "dataset": "runs/abc/train.jsonl", "output_dir": "outputs/run-abc"}
    assert "zzz" in warnings[0]


def test_successful_run(client, queued_run, tmp_path):
    run, h = queued_run
    rid = claim_next()
    assert str(rid) == run["id"] and claim_next() is None  # claimed once
    gpu = FakeGPU(tmp_path)
    assert Runner(gpu, SETTINGS, sleep=lambda s: None).execute(rid) == RunStatus.succeeded

    r = client.get(f"/v1/runs/{rid}", headers=h).json()
    assert r["status"] == "succeeded" and r["started_at"] and r["finished_at"]
    assert gpu.spec["lora_r"] == 8 and "made_up" not in gpu.spec
    assert (tmp_path / gpu.spec["dataset"]).exists() is False  # cleaned up after
    msgs = events(client, h, rid)
    assert any("made_up" in m for m in msgs) and any("step 2  loss 3.000" in m for m in msgs)
    assert any("6 optimizer steps" in m for m in msgs) and any("adapter saved" in m for m in msgs)
    cks = client.get(f"/v1/runs/{rid}/checkpoints", headers=h).json()
    assert [c["step"] for c in cks] == [2, 4, 6]
    assert [c["metrics"].get("loss") for c in cks[:2]] == [3.0, 2.0]  # each checkpoint has its own step's loss
    assert cks[-1]["r2_prefix"] == f"runs/{rid}/adapter" and cks[-1]["metrics"]["last_loss"] == 1.0
    assert get_storage().exists(f"runs/{rid}/adapter/adapter_model.safetensors")
    assert get_storage().exists(f"runs/{rid}/metrics.jsonl")


def test_failed_training_reports_the_error(client, queued_run, tmp_path):
    run, h = queued_run
    rid = claim_next()
    assert Runner(FakeGPU(tmp_path, fail=True), SETTINGS, sleep=lambda s: None).execute(rid) == RunStatus.failed
    r = client.get(f"/v1/runs/{rid}", headers=h).json()
    assert r["status"] == "failed" and "OutOfMemoryError" in r["error"]


def test_cancel_kills_the_process(client, queued_run, tmp_path):
    run, h = queued_run
    rid = claim_next()

    def cancel_on_second_poll(n):
        if n == 1:
            client.post(f"/v1/runs/{rid}/cancel", headers=h)

    gpu = FakeGPU(tmp_path, on_poll=cancel_on_second_poll, polls=10)
    assert Runner(gpu, SETTINGS, sleep=lambda s: None).execute(rid) == RunStatus.cancelled
    assert gpu.killed and client.get(f"/v1/runs/{rid}", headers=h).json()["status"] == "cancelled"


def test_cost_limit_stops_the_run(client, queued_run, tmp_path, monkeypatch):
    run, h = queued_run
    rid = claim_next()
    clock = iter(range(0, 10**7, 3600))  # every look at the clock is one more hour
    monkeypatch.setattr("ancore_worker.runner.time.monotonic", lambda: next(clock))
    s = WorkerSettings(ssh_host="fake", poll_seconds=0, hourly_usd=1.0, max_cost_usd=1.5, max_runtime_min=10**6)
    gpu = FakeGPU(tmp_path, polls=50)
    assert Runner(gpu, s, sleep=lambda s: None).execute(rid) == RunStatus.failed
    r = client.get(f"/v1/runs/{rid}", headers=h).json()
    assert gpu.killed and "$1.5 limit" in r["error"]


def test_missing_dataset_fails_fast(client, make_user, tmp_path):
    h = make_user()
    pid = client.post("/v1/projects", json={"name": "p"}, headers=h).json()["id"]
    client.post(f"/v1/projects/{pid}/runs", json={"kind": "sft", "spec": {"model": "m", "dataset": "nope"}}, headers=h)
    rid = claim_next()
    assert Runner(FakeGPU(tmp_path), SETTINGS, sleep=lambda s: None).execute(rid) == RunStatus.failed
    with db.SessionLocal() as s:
        assert "missing or not ready" in s.get(Run, rid).error


def test_grpo_run_ships_code_and_reports_reward(client, make_user, tmp_path):
    from ancore_common.bundle import make_bundle

    math = Path(__file__).resolve().parents[2] / "examples" / "math"
    h = make_user()
    pid = client.post("/v1/projects", json={"name": "p"}, headers=h).json()["id"]
    d = client.post(f"/v1/projects/{pid}/datasets", json={"name": "math", "kind": "train"}, headers=h).json()
    client.put(
        client.post(f"/v1/datasets/{d['id']}/upload", headers=h).json()["url"],
        content=(math / "tasks.jsonl").read_bytes(),
    )
    client.post(f"/v1/datasets/{d['id']}/finalize", headers=h)
    blob, sha, _ = make_bundle(math)
    b = client.post(f"/v1/projects/{pid}/bundles", json={"sha256": sha}, headers=h).json()
    client.put(b["upload_url"], content=blob)
    bad = client.post(
        f"/v1/projects/{pid}/runs", json={"kind": "grpo", "spec": {"model": "m", "dataset": "math"}}, headers=h
    )
    assert bad.status_code == 422 and "grader" in bad.json()["detail"]
    spec = {
        "model": "m",
        "dataset": "math",
        "env": "math",
        "grader": "math",
        "bundle": b["key"],
        "project_file": "ancore.yaml",
        "num_generations": 4,
    }
    client.post(f"/v1/projects/{pid}/runs", json={"kind": "grpo", "spec": spec}, headers=h)

    class GRPOGPU(FakeGPU):
        def put_dir(self, local, remote_rel):
            shutil.copytree(local, self._p(remote_rel), dirs_exist_ok=True)

        def start(self, module, args, log_rel):
            self.module = module
            return super().start(module, args, log_rel)

        def is_alive(self, pid):
            alive = super().is_alive(pid)
            with (self.out / "metrics.jsonl").open("a") as f:  # GRPO rows carry reward
                f.write(json.dumps({"step": self.n * 2, "loss": 0.0, "reward": 0.1 * self.n}) + "\n")
            return alive

    rid = claim_next()
    gpu = GRPOGPU(tmp_path)
    assert Runner(gpu, SETTINGS, sleep=lambda s: None).execute(rid) == RunStatus.succeeded
    assert gpu.module == "ancore_trainer.grpo"
    assert gpu.spec["project_dir"] == f"runs/{rid}/code" and gpu.spec["grader"] == "math"
    assert (tmp_path / f"runs/{rid}/code/ancore.yaml").exists() and (tmp_path / "ancore_sdk/runner.py").exists()
    msgs = events(client, h, rid)
    assert any("reward 0.100" in m for m in msgs), msgs


def test_ssh_hiccup_does_not_end_the_run(client, queued_run, tmp_path):
    """A dropped connection while watching must not be mistaken for the process exiting."""
    from ancore_worker.provider import ProviderError

    run, h = queued_run
    rid = claim_next()

    class Flaky(FakeGPU):
        calls = 0

        def is_alive(self, pid):
            Flaky.calls += 1
            if Flaky.calls in (2, 3):
                raise ProviderError("ssh connection failed")
            return super().is_alive(pid)

    assert Runner(Flaky(tmp_path), SETTINGS, sleep=lambda s: None).execute(rid) == RunStatus.succeeded
    assert any("can't reach the GPU machine" in m for m in events(client, h, rid))


def test_half_written_metrics_line_is_read_later(client, queued_run, tmp_path):
    run, h = queued_run
    rid = claim_next()

    class Partial(FakeGPU):
        def read_lines(self, rel, start):
            lines = super().read_lines(rel, start)
            if rel.endswith("metrics.jsonl") and lines and self.n == 1:
                return lines[:-1] + [lines[-1][:10]]  # the trainer is mid-write
            return lines

    assert Runner(Partial(tmp_path), SETTINGS, sleep=lambda s: None).execute(rid) == RunStatus.succeeded


def test_success_clears_gpu_pid(client, queued_run, tmp_path):
    run, h = queued_run
    rid = claim_next()
    Runner(FakeGPU(tmp_path), SETTINGS, sleep=lambda s: None).execute(rid)
    with db.SessionLocal() as s:
        assert s.get(Run, rid).gpu_pid is None


def test_stop_from_console_reaches_the_gpu_even_without_a_watcher(client, queued_run, tmp_path):
    """The console's Stop only changes the status; the reaper kills the GPU process (checked by run id)."""
    from ancore_worker.runner import reap

    run, h = queued_run
    with db.SessionLocal() as s:
        r = s.get(Run, run["id"])
        r.status, r.gpu_pid = RunStatus.running, 777  # a worker started it, then crashed
        s.commit()
    assert client.post(f"/v1/runs/{run['id']}/cancel", headers=h).json()["status"] == "cancelled"
    gpu = FakeGPU(tmp_path)
    assert [str(x) for x in reap(gpu)] == [run["id"]]
    assert gpu.killed_marked == (777, run["id"])
    with db.SessionLocal() as s:
        assert s.get(Run, run["id"]).gpu_pid is None
    assert any("stopped the sft process on the GPU" in m for m in events(client, h, run["id"]))
    assert reap(gpu) == []  # nothing left to do


def test_restarted_worker_reattaches_to_running_training(client, queued_run, tmp_path):
    from ancore_worker.runner import orphaned_runs

    run, h = queued_run
    rid = claim_next()
    gpu = FakeGPU(tmp_path)
    spec = {"output_dir": f"outputs/run-{rid}"}
    (tmp_path / f"runs/{rid}").mkdir(parents=True)
    (tmp_path / f"runs/{rid}/spec.json").write_text(json.dumps(spec))
    pid = gpu.start("ancore_trainer.sft", ["--config", f"runs/{rid}/spec.json"], f"runs/{rid}/train.log")
    with db.SessionLocal() as s:
        r = s.get(Run, rid)
        r.status, r.gpu_pid = RunStatus.running, pid
        s.commit()
    assert orphaned_runs() == [rid]
    assert Runner(gpu, SETTINGS, sleep=lambda s: None).resume(rid) == RunStatus.succeeded
    msgs = events(client, h, rid)
    assert any("watching this run again" in m for m in msgs) and any("adapter saved" in m for m in msgs)


def test_distill_teacher_then_student(client, make_user, tmp_path):
    """The teacher answers each prompt (seeing a hint the student never sees); the student trains on it."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    seen = []

    class Teacher(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.headers.get("Authorization"), body["messages"]))
            q = body["messages"][-1]["content"]
            out = json.dumps(
                {"choices": [{"message": {"content": f"Teacher answer to: {q.splitlines()[0]}"}}]}
            ).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Teacher)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        h = make_user()
        pid = client.post("/v1/projects", json={"name": "p"}, headers=h).json()["id"]
        client.put(f"/v1/projects/{pid}/secrets/TEACHER_KEY", json={"value": "tk"}, headers=h)
        d = client.post(f"/v1/projects/{pid}/datasets", json={"name": "prompts", "kind": "eval"}, headers=h).json()
        rows = [{"id": "1", "prompt": "Name a red fruit.", "hint": "think of apples"}, {"id": "2", "prompt": "2+2?"}]
        client.put(
            client.post(f"/v1/datasets/{d['id']}/upload", headers=h).json()["url"],
            content="\n".join(json.dumps(r) for r in rows).encode(),
        )
        client.post(f"/v1/datasets/{d['id']}/finalize", headers=h)
        teacher = {
            "base_url": f"http://127.0.0.1:{srv.server_address[1]}/v1",
            "model": "big",
            "api_key_secret": "TEACHER_KEY",
            "system_prompt": "Be concise.",
        }
        bad = client.post(
            f"/v1/projects/{pid}/runs",
            json={"kind": "distill", "spec": {"model": "m", "dataset": "prompts"}},
            headers=h,
        )
        assert bad.status_code == 422
        client.post(
            f"/v1/projects/{pid}/runs",
            json={"kind": "distill", "spec": {"model": "m", "dataset": "prompts", "teacher": teacher}},
            headers=h,
        )
        rid = claim_next()
        gpu = FakeGPU(tmp_path)
        assert Runner(gpu, SETTINGS, sleep=lambda s: None).execute(rid) == RunStatus.succeeded
    finally:
        srv.shutdown()
    assert seen[0][0] == "Bearer tk" and seen[0][1][0] == {"role": "system", "content": "Be concise."}
    assert any("Hint for you only: think of apples" in m[1][-1]["content"] for m in seen)
    trained = (tmp_path / gpu.spec["dataset"]).read_text() if (tmp_path / gpu.spec["dataset"]).exists() else None
    r = client.get(f"/v1/runs/{rid}", headers=h).json()
    assert r["spec"]["dataset"].startswith("prompts-distilled-") and r["spec"]["distilled_from"] == "prompts"
    ds = [x for x in client.get(f"/v1/projects/{pid}/datasets", headers=h).json() if x["name"] == r["spec"]["dataset"]][
        0
    ]
    first = client.get(f"/v1/datasets/{ds['id']}/preview", headers=h).json()[0]["messages"]
    assert first[0] == {"role": "user", "content": "Name a red fruit."}  # the student never sees the hint
    assert first[1]["content"].startswith("Teacher answer to: Name a red fruit.")
    assert trained is None  # the copied dataset is cleaned off the GPU machine after training


def test_rented_gpu_keeps_its_own_known_hosts():
    rental = SSHProvider(
        WorkerSettings(ssh_host="gpu.example", ssh_accept_new_host_keys=True, known_hosts_file="/tmp/kh-gpu-1")
    )
    assert "UserKnownHostsFile=/tmp/kh-gpu-1" in rental.ssh_base
    assert not any("UserKnownHostsFile" in a for a in SSHProvider(WorkerSettings(ssh_host="gpu.example")).ssh_base)
