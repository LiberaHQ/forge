"""Where training actually runs. SSHProvider drives one GPU machine you already
rent (like the Vast box); a provider that rents machines on demand can implement
the same methods later."""

from __future__ import annotations

import shlex
import subprocess
from pathlib import Path
from typing import Protocol

from .settings import WorkerSettings


class ProviderError(RuntimeError):
    pass


class Provider(Protocol):
    workdir: str  # trainer folder on the machine

    def prepare(self, trainer_dir: Path) -> None: ...
    def put_file(self, local: Path, remote_rel: str) -> None: ...
    def start(self, spec_rel: str, log_rel: str) -> int: ...
    def is_alive(self, pid: int) -> bool: ...
    def kill(self, pid: int) -> None: ...
    def read_lines(self, remote_rel: str, start: int) -> list[str]: ...
    def read_text(self, remote_rel: str) -> str | None: ...
    def list_dir(self, remote_rel: str) -> list[str]: ...
    def fetch_dir(self, remote_rel: str, local: Path) -> None: ...
    def remove(self, remote_rel: str) -> None: ...


class SSHProvider:
    def __init__(self, s: WorkerSettings):
        if not s.ssh_host:
            raise ProviderError("FORGE_GPU_SSH_HOST is not set in .env")
        self.s = s
        self.target = f"{s.ssh_user}@{s.ssh_host}"
        self.ssh_base = [
            "ssh",
            "-p",
            str(s.ssh_port),
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=20",
            "-o",
            "ServerAliveInterval=30",
            "-o",
            "LogLevel=ERROR",
        ]
        self.workdir = f"{s.remote_dir.rstrip('/')}/trainer"

    def sh(self, cmd: str, timeout: float = 120, check: bool = True) -> str:
        """Run a shell command in the trainer folder on the machine."""
        full = f"cd {shlex.quote(self.workdir)} 2>/dev/null || true; {cmd}"
        try:
            p = subprocess.run(
                [*self.ssh_base, self.target, full],
                capture_output=True,
                text=True,
                timeout=timeout,
                stdin=subprocess.DEVNULL,
            )
        except subprocess.TimeoutExpired as e:
            raise ProviderError(f"ssh command timed out: {cmd[:80]}") from e
        if check and p.returncode != 0:
            raise ProviderError(f"ssh command failed ({p.returncode}): {cmd[:80]}\n{p.stderr.strip()[-500:]}")
        return p.stdout

    def _rsync(self, *args: str, timeout: float = 600) -> None:
        ssh = " ".join(shlex.quote(a) for a in self.ssh_base)
        p = subprocess.run(
            ["rsync", "-az", "-e", ssh, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
        if p.returncode != 0:
            raise ProviderError(f"rsync failed: {p.stderr.strip()[-500:]}")

    def prepare(self, trainer_dir: Path) -> None:
        self.sh(f"mkdir -p {shlex.quote(self.workdir)}")
        self._rsync(
            "--delete",
            "--exclude",
            "outputs",
            "--exclude",
            "runs",
            "--exclude",
            "data",
            "--exclude",
            "__pycache__",
            f"{trainer_dir}/",
            f"{self.target}:{self.workdir}/",
        )
        ok = self.sh(f"{self.s.python} -c 'import trl, peft, transformers' && echo OK", check=False)
        if "OK" not in ok:  # fresh machine: install the trainer's libraries (a few minutes)
            self.sh(
                f"PATH={shlex.quote(str(Path(self.s.python).parent))}:$PATH bash scripts/setup_gpu.sh", timeout=1800
            )

    def put_file(self, local: Path, remote_rel: str) -> None:
        self.sh(f"mkdir -p {shlex.quote(str(Path(remote_rel).parent))}")
        self._rsync(str(local), f"{self.target}:{self.workdir}/{remote_rel}")

    def start(self, spec_rel: str, log_rel: str) -> int:
        hf = shlex.quote(f"{self.s.remote_dir.rstrip('/')}/hf_cache")
        out = self.sh(
            f"HF_HOME={hf} setsid nohup {self.s.python} -m forge_trainer.sft --config {shlex.quote(spec_rel)} "
            f"> {shlex.quote(log_rel)} 2>&1 < /dev/null & echo $!"
        )
        return int(out.strip().splitlines()[-1])

    def is_alive(self, pid: int) -> bool:
        return "ALIVE" in self.sh(f"kill -0 {pid} 2>/dev/null && echo ALIVE", check=False)

    def kill(self, pid: int) -> None:
        self.sh(f"kill {pid} 2>/dev/null; sleep 3; kill -9 {pid} 2>/dev/null; true", check=False)

    def read_lines(self, remote_rel: str, start: int) -> list[str]:
        out = self.sh(f"tail -n +{start + 1} {shlex.quote(remote_rel)} 2>/dev/null", check=False)
        return [ln for ln in out.splitlines() if ln.strip()]

    def read_text(self, remote_rel: str) -> str | None:
        out = self.sh(f"cat {shlex.quote(remote_rel)} 2>/dev/null || echo __MISSING__", check=False)
        return None if out.strip() == "__MISSING__" else out

    def list_dir(self, remote_rel: str) -> list[str]:
        return self.sh(f"ls {shlex.quote(remote_rel)} 2>/dev/null", check=False).split()

    def fetch_dir(self, remote_rel: str, local: Path) -> None:
        local.mkdir(parents=True, exist_ok=True)
        self._rsync(f"{self.target}:{self.workdir}/{remote_rel}/", f"{local}/")

    def remove(self, remote_rel: str) -> None:
        if ".." in remote_rel or not remote_rel.strip("/"):
            raise ProviderError("refusing to remove that path")
        self.sh(f"rm -rf {shlex.quote(remote_rel)}", check=False)
