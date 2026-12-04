"""Sandboxes: a scratch machine for an episode, where an agent's tool can run commands and move files.

    from ancore_sdk.sandbox import Sandbox

    class Coding(Environment):
        def reset(self, task):
            self.box = Sandbox()                      # docker if available (no network), else a process sandbox
            self.box.write_file("solution.py", task["starter"])
            return task["question"]

        @tool
        def run(self, command: str) -> str:
            "Run a shell command in the sandbox."
            r = self.box.run(command, timeout=30)
            return r.stdout + r.stderr

        def step(self, action, trace):
            self.box.record(trace)                    # what ran, for graders and the console
            return None, True

Backends: "docker" (an image, --network none, memory/CPU limits; needs Docker on the machine running the eval)
and "process" (a temp folder with CPU/memory/time limits and a minimal environment). The process backend
limits resources but is not a security boundary; use docker for code you don't trust.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class Result:
    exit_code: int
    stdout: str
    stderr: str
    seconds: float
    timed_out: bool = False


@dataclass
class Sandbox:
    backend: str = "auto"  # auto, docker, process
    image: str = "python:3.12-slim"
    memory_mb: int = 1024
    cpu_seconds: int = 120
    network: bool = False
    actions: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self):
        self.dir = Path(tempfile.mkdtemp(prefix="ancore-sandbox-")).resolve()
        self.container: str | None = None
        if self.backend == "auto":
            self.backend = "docker" if shutil.which("docker") and _docker_ok() else "process"
        if self.backend == "docker":
            name = f"ancore-sbx-{uuid.uuid4().hex[:10]}"
            cmd = ["docker", "run", "-d", "--rm", "--name", name, "-v", f"{self.dir}:/work", "-w", "/work"]
            cmd += [f"--memory={self.memory_mb}m", "--cpus=1", "--pids-limit=256"]
            if not self.network:
                cmd += ["--network", "none"]
            subprocess.run([*cmd, self.image, "sleep", "infinity"], check=True, capture_output=True, timeout=120)
            self.container = name
        self._log("create", backend=self.backend)

    # -- commands -------------------------------------------------------------------------
    def run(self, command: str, timeout: float = 60, stdin: str | None = None) -> Result:
        t0 = time.time()
        if self.container:
            argv = ["docker", "exec", "-i", self.container, "sh", "-c", command]
            kw: dict[str, Any] = {}
        else:
            argv = ["sh", "-c", command]
            kw = {"cwd": self.dir, "env": _clean_env(self.dir), "preexec_fn": self._limits}
        try:
            p = subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=timeout, **kw)
            r = Result(p.returncode, p.stdout[-20_000:], p.stderr[-20_000:], round(time.time() - t0, 3))
        except subprocess.TimeoutExpired as e:
            out = e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
            r = Result(-1, out[-20_000:], f"timed out after {timeout:g}s", round(time.time() - t0, 3), True)
        self._log(
            "run",
            command=command,
            exit_code=r.exit_code,
            seconds=r.seconds,
            stdout=r.stdout[:500],
            stderr=r.stderr[:500],
        )
        return r

    def _limits(self) -> None:  # process backend, in the child before exec
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (self.cpu_seconds, self.cpu_seconds))
        try:
            limit = self.memory_mb * 1024 * 1024
            resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
        except (ValueError, OSError):
            pass  # macOS does not support RLIMIT_AS
        os.setsid()

    # -- files ----------------------------------------------------------------------------
    def _path(self, rel: str) -> Path:
        p = (self.dir / rel).resolve()
        if p != self.dir.resolve() and self.dir.resolve() not in p.parents:
            raise ValueError(f"{rel!r} is outside the sandbox")
        return p

    def write_file(self, rel: str, content: str | bytes) -> None:
        p = self._path(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content.encode() if isinstance(content, str) else content)
        self._log("write", path=rel, bytes=p.stat().st_size)

    def read_file(self, rel: str) -> str:
        text = self._path(rel).read_text(errors="replace")
        self._log("read", path=rel, bytes=len(text))
        return text

    def upload(self, local: str | Path, rel: str) -> None:
        dest = self._path(rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        (shutil.copytree if Path(local).is_dir() else shutil.copy)(local, dest)
        self._log("upload", path=rel)

    def download(self, rel: str, local: str | Path) -> None:
        src = self._path(rel)
        (shutil.copytree if src.is_dir() else shutil.copy)(src, local)
        self._log("download", path=rel)

    def list(self, rel: str = ".") -> list[str]:
        base = self._path(rel)
        return sorted(str(p.relative_to(self.dir)) for p in base.rglob("*") if p.is_file())

    # -- bookkeeping ----------------------------------------------------------------------
    def _log(self, action: str, **info: Any) -> None:
        self.actions.append({"action": action, "time": round(time.time(), 3), **info})

    def record(self, trace) -> None:
        """Copy what happened in the sandbox onto the trace (metadata["sandbox"])."""
        trace.metadata["sandbox"] = {"backend": self.backend, "actions": list(self.actions)}

    def close(self) -> None:
        if self.container:
            subprocess.run(["docker", "rm", "-f", self.container], capture_output=True, timeout=60)
            self.container = None
        shutil.rmtree(self.dir, ignore_errors=True)

    def __enter__(self) -> Sandbox:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def __del__(self):
        try:
            self.close()
        except Exception:  # noqa: BLE001
            pass


def _docker_ok() -> bool:
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _clean_env(home: Path) -> dict[str, str]:
    return {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(home), "LANG": "C.UTF-8", "PYTHONUNBUFFERED": "1"}
