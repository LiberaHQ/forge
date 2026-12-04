"""Keeps hosted harnesses running: each is your environment + grader served by ancore_sdk.remote in its own
process (only its named secrets, no platform credentials), on a local port the API forwards to."""

from __future__ import annotations

import socket
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx
from sqlalchemy import select

from ancore_api.db import SessionLocal
from ancore_api.models import HostedHarness
from ancore_api.security import decrypt
from ancore_api.storage import get_storage

from .evaljob import EvalFailed, clean_env, safe_extract, secret_env


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@dataclass
class Proc:
    proc: subprocess.Popen
    port: int
    folder: tempfile.TemporaryDirectory
    bundle: str


class HarnessManager:
    def __init__(self):
        self.procs: dict[uuid.UUID, Proc] = {}

    def tick(self) -> None:
        with SessionLocal() as db:
            rows = {h.id: h for h in db.scalars(select(HostedHarness))}
            for hid in list(self.procs):  # deleted, switched off, or code changed
                h = rows.get(hid)
                if h is None or not h.desired or h.bundle != self.procs[hid].bundle:
                    self._stop(hid)
                    if h is not None and not h.desired:
                        h.status, h.port = "stopped", None
            for h in rows.values():
                if not h.desired:
                    continue
                p = self.procs.get(h.id)
                if p is not None and p.proc.poll() is not None:  # it died
                    err = (Path(p.folder.name) / "harness.log").read_text()[-400:]
                    self._stop(h.id)
                    h.status, h.error, h.port = "failed", f"harness exited: {err}", None
                    h.desired = False
                    continue
                if p is None and h.status != "failed":
                    try:
                        self.procs[h.id] = self._start(h)
                        h.status, h.error, h.port = "starting", None, self.procs[h.id].port
                    except (EvalFailed, OSError) as e:
                        h.status, h.error, h.desired = "failed", str(e)[:500], False
                        continue
                p = self.procs.get(h.id)
                if p is not None:
                    try:
                        httpx.post(
                            f"http://127.0.0.1:{p.port}/close",
                            json={"episode_id": "health"},
                            timeout=3,
                            headers={"Authorization": f"Bearer {decrypt(h.internal_key_encrypted)}"},
                        )
                        h.status, h.heartbeat_at = "running", datetime.now(UTC)
                    except httpx.HTTPError:
                        pass  # still starting
            db.commit()

    def _start(self, h: HostedHarness) -> Proc:
        folder = tempfile.TemporaryDirectory(prefix="ancore-harness-")
        tmp = Path(folder.name)
        code = tmp / "code"
        code.mkdir()
        get_storage().get_file(h.bundle, tmp / "bundle.tgz")
        safe_extract(tmp / "bundle.tgz", code)
        port = free_port()
        env = {
            **clean_env(tmp),
            **secret_env(h.project_id, list(h.secrets or [])),
            "HARNESS_KEY": decrypt(h.internal_key_encrypted),
        }
        log = (tmp / "harness.log").open("w")
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "ancore_sdk.remote",
                "--project",
                str(code / h.project_file),
                "--env",
                h.env,
                "--grader",
                h.grader,
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            cwd=code,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
        )
        time.sleep(0.2)
        return Proc(proc, port, folder, h.bundle)

    def _stop(self, hid: uuid.UUID) -> None:
        p = self.procs.pop(hid, None)
        if p is None:
            return
        p.proc.terminate()
        try:
            p.proc.wait(5)
        except subprocess.TimeoutExpired:
            p.proc.kill()
        p.folder.cleanup()

    def stop_all(self) -> None:
        for hid in list(self.procs):
            self._stop(hid)
