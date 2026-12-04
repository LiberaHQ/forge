"""Serving manager: keeps one model server running on the GPU machine and its LoRA adapters in
line with your deployments, and tells the gateway where to send traffic.

    uv run python -m ancore_worker.serving

Every few seconds it: starts (or restarts) the server if it isn't healthy, loads the adapter of
every deployment that should be live, unloads adapters of deleted deployments, and writes a
heartbeat. The gateway stops routing when the heartbeat goes stale.
"""

from __future__ import annotations

import argparse
import signal
import tempfile
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
from sqlalchemy import select

from ancore_api.db import SessionLocal
from ancore_api.models import Checkpoint, Deployment, DeploymentStatus, DeploymentVersion, ServingNode, adapter_name

from .promote import copy_prefix
from .provider import Provider, ProviderError, SSHProvider
from .runner import TRAINER_DIR
from .settings import get_worker_settings

SERVE_PORT = 8020


class ServingManager:
    def __init__(self, provider: Provider, base_model: str, node_id: str = "default"):
        self.p, self.base, self.node_id = provider, base_model, node_id
        self.pid: int | None = None
        self.tunnel = None
        self.url: str | None = None
        self.loaded: set[str] = set()
        self.failures = 0

    # -- server lifecycle ---------------------------------------------------------------
    def _healthy(self) -> bool:
        if not self.url:
            return False
        try:
            return httpx.get(f"{self.url}/health", timeout=10).status_code == 200
        except httpx.HTTPError:
            return False

    def ensure_server(self) -> None:
        if self._healthy():
            self.failures = 0
            return
        self.failures += 1
        if self.pid is not None and self.failures < 3 and self.p.is_alive(self.pid):
            return  # still starting, or a blip
        self.stop_server()
        self._set_node(healthy=False, message=f"preparing GPU machine for {self.base}")
        print("serving: syncing trainer to GPU...", flush=True)
        self.p.prepare(TRAINER_DIR)
        self._set_node(healthy=False, message=f"loading {self.base} on GPU")
        print(f"serving: starting {self.base} on GPU (waiting for /health)...", flush=True)
        self.pid = self.p.start(
            "ancore_trainer.serve", ["--base", self.base, "--port", str(SERVE_PORT)], "serving/serve.log"
        )
        deadline = time.monotonic() + 600
        ready = False
        while time.monotonic() < deadline:
            if self.p.wait_http(SERVE_PORT, "/health", timeout=15):
                ready = True
                break
            if not self.p.is_alive(self.pid):
                break
            self._set_node(healthy=False, message=f"loading {self.base} on GPU")
        if not ready:
            tail = " | ".join(self.p.read_lines("serving/serve.log", 0)[-5:])
            raise ProviderError(f"model server did not start ({tail or 'see serving/serve.log on the machine'})")
        local, self.tunnel = self.p.tunnel(SERVE_PORT)
        self.url = f"http://127.0.0.1:{local}"
        self.failures = 0

    def stop_server(self) -> None:
        if self.pid is not None:  # the GPU process first: it's what costs memory
            self.p.kill(self.pid)
            self.pid = None
        self.p.close_tunnel(self.tunnel)
        self.tunnel, self.url = None, None
        self.loaded.clear()
        # Always reset deployments so the UI never shows "ready" when no server is running (only the ones this
        # server answers for: a workspace on its own rented GPU keeps its own state).
        with SessionLocal() as db:
            from ancore_api.models import Project
            from ancore_api.serving_switch import node_id_for_deployment

            for d in db.scalars(select(Deployment).where(Deployment.status == DeploymentStatus.ready)):
                p = db.get(Project, d.project_id)
                if p is not None and node_id_for_deployment(db, d, p.org_id) == self.node_id:
                    d.status = DeploymentStatus.provisioning
            db.commit()

    def _set_node(self, healthy: bool, message: str | None = None) -> None:
        """Report state for the gateway and the console; never touches the user's on/off switch."""
        with SessionLocal() as db:
            n = db.get(ServingNode, self.node_id)
            if n is None:
                n = ServingNode(id=self.node_id, base_model=self.base, desired=False)
                db.add(n)
            now = datetime.now(UTC)
            if healthy and not n.healthy and n.desired and n.changed_at is not None:
                took = (now - n.changed_at).total_seconds()
                if 5 < took < 1800:  # a start we watched from the button press, not a resume hours later
                    n.start_seconds = round(took if n.start_seconds is None else 0.5 * n.start_seconds + 0.5 * took, 1)
            n.url, n.healthy = (self.url if healthy else None), healthy
            n.heartbeat_at = now
            if message is not None:
                n.message = message
            db.commit()

    def _beat(self) -> None:
        """Refresh the heartbeat only: the server is still up while adapters load."""
        with SessionLocal() as db:
            n = db.get(ServingNode, self.node_id)
            if n is not None:
                n.heartbeat_at = datetime.now(UTC)
                db.commit()

    def _beating(self):
        """Keep the heartbeat fresh in the background while a slow step (copying an adapter) runs, so one
        workspace's new model never makes everybody's serving look down."""
        stop = threading.Event()

        def run() -> None:
            while not stop.wait(15):
                try:
                    self._beat()
                except Exception:  # noqa: BLE001 - a missed beat is harmless
                    pass

        t = threading.Thread(target=run, daemon=True)
        t.start()
        return stop

    def pause(self, why: str) -> None:
        """Free the GPU for a job: stop the server and mark live deployments as provisioning."""
        self.stop_server()
        self._set_node(healthy=False, message=why)

    # -- adapters ---------------------------------------------------------------------------
    def reconcile(self) -> None:
        with SessionLocal() as db:
            from ancore_api.models import Project
            from ancore_api.serving_switch import orgs_on

            # only workspaces that switched serving on (and that this server serves) get their adapters loaded
            on = orgs_on(db, self.node_id)
            rows = db.execute(
                select(Deployment, Checkpoint)
                .outerjoin(Checkpoint, Checkpoint.id == Deployment.checkpoint_id)
                .join(Project, Project.id == Deployment.project_id)
                .where(
                    Deployment.status != DeploymentStatus.failed,
                    Deployment.serving_enabled.is_(True),
                    Project.org_id.in_(on) if on else False,
                )
            ).all()
            from ancore_api.serving_switch import node_id_for_deployment

            # each deployment is served on one GPU: the one it names, else its workspace's default
            rows = [(d, ck) for d, ck in rows if node_id_for_deployment(db, d) == self.node_id]
            wanted: dict[str, str] = {}
            keep: set[str] = set()  # the live version keeps serving while a new one loads
            for d, ck in rows:
                if ck is None:  # the base model itself: ready as soon as the server is
                    if d.base_model == self.base:
                        d.status, d.error = DeploymentStatus.ready, None
                    else:
                        d.status, d.error = DeploymentStatus.failed, f"this serving machine runs {self.base}"
                    continue
                if d.base_model != self.base:
                    d.status, d.error = (
                        DeploymentStatus.failed,
                        (f"this serving machine runs {self.base}; the checkpoint was trained on {d.base_model}"),
                    )
                elif not ck.promoted_prefix:
                    d.status, d.error = DeploymentStatus.failed, "checkpoint is not promoted"
                else:
                    wanted[adapter_name(d.id, d.version)] = ck.promoted_prefix
                    if d.live_version and d.live_version != d.version:
                        keep.add(adapter_name(d.id, d.live_version))
            db.commit()

        self._unload(self.loaded - set(wanted) - keep)  # deleted deployments, switched-off workspaces

        missing = [n for n, _ in wanted.items() if n not in self.loaded]
        if missing:
            with SessionLocal() as db:
                for name in missing:
                    d = db.get(Deployment, uuid.UUID(name[:36]))
                    if (
                        d is not None
                        and d.status == DeploymentStatus.ready
                        and not (d.live_version and adapter_name(d.id, d.live_version) in self.loaded)
                    ):
                        d.status = DeploymentStatus.provisioning
                db.commit()

        for name, prefix in wanted.items():
            if name in self.loaded:
                continue
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    local = Path(tmp) / "adapter"
                    copy_prefix(prefix, None, local)
                    self.p.put_dir(local, f"serving/adapters/{name}")
                r = self._post("/v1/load_lora_adapter", {"lora_name": name, "lora_path": f"serving/adapters/{name}"})
                ok, err = r.status_code == 200, r.text[:500]
            except (ProviderError, OSError, httpx.HTTPError, Exception) as e:  # noqa: BLE001
                ok, err = False, str(e)[:500]
            with SessionLocal() as db:
                d = db.get(Deployment, uuid.UUID(name[:36]))
                if d is None:
                    continue
                if ok:
                    self.loaded.add(name)
                    d.status, d.error, d.live_version = DeploymentStatus.ready, None, d.version
                elif (
                    d.live_version and d.live_version != d.version and adapter_name(d.id, d.live_version) in self.loaded
                ):
                    # the new version failed: keep serving the old one and go back to it
                    old = db.scalar(
                        select(DeploymentVersion).where(
                            DeploymentVersion.deployment_id == d.id, DeploymentVersion.version == d.live_version
                        )
                    )
                    d.error = f"version {d.version} could not load, still serving v{d.live_version}: {err}"
                    d.version = d.live_version
                    if old is not None:
                        d.checkpoint_id = old.checkpoint_id
                else:
                    d.status, d.error = DeploymentStatus.failed, f"could not load adapter: {err}"
                db.commit()
        # once a new version is loaded, the version it replaced can go
        self._unload(self.loaded - set(wanted) - {k for k in keep if not self._replaced(k, wanted)})

    def _replaced(self, old_name: str, wanted: dict[str, str]) -> bool:
        return any(n[:36] == old_name[:36] and n in self.loaded for n in wanted)

    def _unload(self, names: set[str]) -> None:
        for name in sorted(names):
            self._post("/v1/unload_lora_adapter", {"lora_name": name})
            self.p.remove(f"serving/adapters/{name}")
            self.loaded.discard(name)

    def _post(self, path: str, body: dict) -> httpx.Response:
        return httpx.post(f"{self.url}{path}", json=body, timeout=300)

    def tick(self) -> None:
        self.ensure_server()
        if not self._healthy():  # still starting: nothing is ready until the server answers
            self._set_node(healthy=False, message=f"starting {self.base}")
            return
        # the server answers: say so before loading new adapters, and keep saying so while they load, so a new
        # deployment in one workspace doesn't make any other workspace's serving look like it's restarting
        self._set_node(healthy=True)
        stop = self._beating()
        try:
            self.reconcile()
        finally:
            stop.set()
        live = len(self.loaded)
        self._set_node(healthy=True, message=f"serving {live} deployment{'s' if live != 1 else ''} on {self.base}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="Qwen/Qwen3-0.6B", help="base model the serving machine runs")
    ap.add_argument("--interval", type=float, default=10.0)
    args = ap.parse_args()
    mgr = ServingManager(SSHProvider(get_worker_settings()), args.base)
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))  # clean stop on kill
    print(f"serving manager: base {args.base}; Ctrl-C to stop (deployments go offline)")
    try:
        while True:
            try:
                mgr.tick()
            except ProviderError as e:
                print(f"serving machine problem, retrying: {e}")
                mgr._set_node(healthy=False)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        pass
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)  # a second kill must not interrupt the cleanup
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        mgr.stop_server()
        mgr._set_node(healthy=False)
        print("stopped; deployments are offline")


if __name__ == "__main__":
    main()
