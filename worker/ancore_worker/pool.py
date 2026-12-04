"""Several GPU machines working as one pool.

- Every worker probes its machine (about every 30 s) and records it in machine_status. It only takes jobs while
  the machine answers, so a machine that's off or unreachable never swallows a run.
- Runs that don't name a machine go to whichever healthy worker is free first (more machines = more runs at once).
  A run pinned with spec.compute (or the project's compute setting) waits for that machine.
- A run that fails on a machine before training even starts (SSH down, setup failed) goes back in the queue for
  another machine (Runner._fail), up to MAX_MOVES times.
- Serving runs on one machine. The default worker keeps it on a healthy one: the one already serving if it's fine,
  else "default", else the first healthy compute target, so serving moves when its machine goes away.
- The default worker also starts one child worker per compute target (python -m ancore_worker --compute NAME),
  restarts any that exit, and starts or stops them as targets are added or removed."""

from __future__ import annotations

import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from ancore_api.db import SessionLocal
from ancore_api.models import ComputeTarget, MachineStatus, ServingNode

from .provider import ProviderError, SSHProvider

DEFAULT = "default"
PROBE_SECONDS = 30
STALE = timedelta(seconds=150)  # a machine whose worker hasn't probed in this long counts as down
MAX_MOVES = 2


def _row(db, name: str) -> MachineStatus:
    row = db.get(MachineStatus, name)
    if row is None:
        row = MachineStatus(name=name, healthy=False)
        db.add(row)
    return row


class Probe:
    """Is this worker's GPU machine there? Cached for PROBE_SECONDS."""

    def __init__(self, provider: SSHProvider, name: str):
        self.p, self.name = provider, name
        self.ok, self.at = False, 0.0

    def healthy(self, force: bool = False) -> bool:
        if not force and time.monotonic() - self.at < PROBE_SECONDS:
            return self.ok
        self.at = time.monotonic()
        try:
            gpu = self.p.sh("nvidia-smi --query-gpu=name,memory.total --format=csv,noheader | head -1", timeout=25)
            ok, msg = True, None
        except ProviderError as e:
            gpu, ok, msg = "", False, str(e)[-300:]
        if ok != self.ok:
            print(f"machine {self.name}: {'up' if ok else 'unreachable'}" + (f" ({msg})" if msg else ""), flush=True)
        self.ok = ok
        with SessionLocal() as db:
            row = _row(db, self.name)
            row.healthy, row.message, row.checked_at = ok, msg, datetime.now(UTC)
            if gpu.strip():
                row.gpu = gpu.strip()
            db.commit()
        return ok


def set_busy(name: str, run_id: uuid.UUID | None) -> None:
    with SessionLocal() as db:
        _row(db, name).busy_run_id = run_id
        db.commit()


def private_machines(db) -> set[str]:
    """Rented GPUs: each belongs to one workspace, never part of the shared pool."""
    from ancore_api.rentals import private_targets

    return set(private_targets(db))


def healthy_machines(db, shared_only: bool = True) -> dict[str, MachineStatus]:
    now = datetime.now(UTC)
    private = private_machines(db) if shared_only else set()
    return {
        m.name: m
        for m in db.scalars(select(MachineStatus))
        if m.healthy and m.checked_at is not None and now - m.checked_at < STALE and m.name not in private
    }


def another_idle_machine(name: str) -> bool:
    """Is some other healthy machine free (not serving, no job)? Then the serving machine leaves jobs to it."""
    with SessionLocal() as db:
        if name in private_machines(db):
            return False  # a rented GPU only ever takes its own workspace's runs
        node = db.get(ServingNode, DEFAULT)
        serving_on = node.machine if node is not None and node.desired else None
        return any(n != name and m.busy_run_id is None and n != serving_on for n, m in healthy_machines(db).items())


def choose_serving_machine() -> str | None:
    """Keep serving on a healthy machine that isn't busy with a job, when there is one. Every worker calls this,
    so serving still moves while a worker is tied up running a job. Returns the new machine when it moved."""
    with SessionLocal() as db:
        node = db.get(ServingNode, DEFAULT)
        if node is None or not node.desired:
            return None
        up = healthy_machines(db)
        idle = [n for n, m in up.items() if m.busy_run_id is None]
        if node.machine in up and (up[node.machine].busy_run_id is None or not idle):
            return None  # where it is is fine: up, and either free or the only choice
        # the serving machine's worker probes less often while it loads models, but serving's own heartbeat shows
        # it's alive: don't move it then (moving restarts serving for every workspace)
        ms = db.get(MachineStatus, node.machine) if node.machine else None
        beat = node.heartbeat_at
        if (
            ms is not None
            and ms.healthy
            and ms.busy_run_id is None
            and beat is not None
            and datetime.now(UTC) - beat < timedelta(seconds=90)
        ):
            return None
        order = sorted(idle or list(up), key=lambda n: (n != DEFAULT, n))
        new = order[0] if order else None
        if new == node.machine:
            return None
        old, node.machine = node.machine, new
        node.message = (
            (f"moved from {old} to {new}" if old else f"serving on {new}")
            if new
            else ("waiting for a GPU machine to come up")
        )
        db.commit()
        return new


def serving_machine() -> str | None:
    with SessionLocal() as db:
        node = db.get(ServingNode, DEFAULT)
        return node.machine if node is not None and node.desired else None


class Supervisor:
    """One child worker per compute target, kept running (default worker only)."""

    def __init__(self):
        self.children: dict[str, subprocess.Popen] = {}
        self.started: dict[str, float] = {}
        self.endpoints: dict[str, tuple[str, int, str]] = {}
        self.at = 0.0

    def tick(self) -> None:
        if time.monotonic() - self.at < 20:
            return
        self.at = time.monotonic()
        with SessionLocal() as db:
            targets = {
                name: (host, port, user)
                for name, host, port, user in db.execute(
                    select(ComputeTarget.name, ComputeTarget.ssh_host, ComputeTarget.ssh_port, ComputeTarget.ssh_user)
                )
            }
        for name in list(self.children):
            if name not in targets:
                print(f"pool: {name} was removed, stopping its worker", flush=True)
                self._stop(name)
        for name, endpoint in sorted(targets.items()):
            proc = self.children.get(name)
            if proc is not None and proc.poll() is None:
                if self.endpoints.get(name) == endpoint:
                    continue
                print(f"pool: {name} connection changed, restarting its worker", flush=True)
                self._stop(name)
                proc = None
            if (
                proc is not None
                and self.endpoints.get(name) == endpoint
                and time.monotonic() - self.started.get(name, 0) < 30
            ):
                continue  # it died right after starting: give it a moment before trying again
            print(f"pool: {'restarting' if proc else 'starting'} the worker for {name}", flush=True)
            self.children[name] = subprocess.Popen([sys.executable, "-m", "ancore_worker", "--compute", name])
            self.started[name] = time.monotonic()
            self.endpoints[name] = endpoint

    def _stop(self, name: str) -> None:
        proc = self.children.pop(name, None)
        self.endpoints.pop(name, None)
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()

    def stop_all(self) -> None:
        for name in list(self.children):
            self._stop(name)
