"""Where training actually runs. SSHProvider drives one GPU machine you already
rent (like the Vast box); a provider that rents machines on demand can implement
the same methods later."""

from __future__ import annotations

import hashlib
import shlex
import socket
import subprocess
import time
from pathlib import Path
from typing import Any, Protocol

from .settings import WorkerSettings


class ProviderError(RuntimeError):
    pass


class Provider(Protocol):
    workdir: str  # trainer folder on the machine

    def prepare(self, trainer_dir: Path) -> None: ...
    def put_file(self, local: Path, remote_rel: str) -> None: ...
    def start(self, module: str, args: list[str], log_rel: str) -> int: ...
    def put_dir(self, local: Path, remote_rel: str) -> None: ...
    def wait_http(self, port: int, path: str, timeout: float) -> bool: ...
    def tunnel(self, remote_port: int) -> tuple[int, Any]: ...
    def close_tunnel(self, handle: Any) -> None: ...
    def is_alive(self, pid: int) -> bool: ...
    def kill(self, pid: int) -> None: ...
    def kill_if(self, pid: int, marker: str) -> bool: ...
    def read_lines(self, remote_rel: str, start: int) -> list[str]: ...
    def read_text(self, remote_rel: str) -> str | None: ...
    def list_dir(self, remote_rel: str) -> list[str]: ...
    def fetch_dir(self, remote_rel: str, local: Path) -> None: ...
    def remove(self, remote_rel: str) -> None: ...


class SSHProvider:
    def __init__(self, s: WorkerSettings):
        if not s.ssh_host:
            raise ProviderError("ANCORE_GPU_SSH_HOST is not set in .env")
        self.s = s
        self.target = f"{s.ssh_user}@{s.ssh_host}"
        digest = hashlib.sha256(f"{self.target}:{s.ssh_port}".encode()).hexdigest()[:12]
        self._control_path = f"/tmp/ancore-ssh-{digest}.sock"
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
            "-o",
            "ControlMaster=auto",
            "-o",
            f"ControlPath={self._control_path}",
            "-o",
            "ControlPersist=180",
        ]
        if s.ssh_accept_new_host_keys:
            self.ssh_base.extend(["-o", "StrictHostKeyChecking=accept-new"])
        if s.known_hosts_file:  # a rented GPU's own list: its address may have been another machine's before
            self.ssh_base.extend(["-o", f"UserKnownHostsFile={s.known_hosts_file}"])
        if s.ssh_identity_file:
            self.ssh_base.extend(
                [
                    "-i",
                    str(Path(s.ssh_identity_file).expanduser()),
                    "-o",
                    "IdentitiesOnly=yes",
                ]
            )
        self.workdir = f"{s.remote_dir.rstrip('/')}/trainer"

    def _drop_control_socket(self) -> None:
        try:
            Path(self._control_path).unlink(missing_ok=True)
        except OSError:
            pass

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
        if p.returncode == 255:  # ssh itself failed (network, machine down): never mistake that for an answer
            self._drop_control_socket()
            raise ProviderError(f"ssh connection failed: {p.stderr.strip()[-300:]}")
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
            if p.returncode in (12, 255):
                self._drop_control_socket()
            raise ProviderError(f"rsync failed: {p.stderr.strip()[-500:]}")

    def prepare(self, trainer_dir: Path) -> None:
        # a fresh rented machine may come from an image without rsync or without Python where the worker expects
        # it (/venv/main/bin/python): add both once (quick no-op afterwards)
        requirements_hash = hashlib.sha256((trainer_dir / "requirements-gpu.txt").read_bytes()).hexdigest()
        setup_files = (
            trainer_dir / "scripts/setup_gpu.sh",
            trainer_dir / "ancore_trainer/gpu_setup.py",
            trainer_dir / "ancore_trainer/check_env.py",
        )
        setup_hash = hashlib.sha256(b"".join(path.read_bytes() for path in setup_files)).hexdigest()
        base_env_stamp = f"{self.s.python}:{requirements_hash}:{setup_hash}"
        py_dir = shlex.quote(str(Path(self.s.python).parent))
        self.sh(
            "command -v rsync >/dev/null || (apt-get update -qq && DEBIAN_FRONTEND=noninteractive "
            "apt-get install -y -qq rsync >/dev/null) || true; "
            f"[ -x {shlex.quote(self.s.python)} ] || (mkdir -p {py_dir} && "
            f'ln -sf "$(command -v python3 || command -v python)" {shlex.quote(self.s.python)}) || true',
            timeout=600,
            check=False,
        )
        self._rsync(
            "--rsync-path",
            f"mkdir -p {shlex.quote(self.workdir)} && rsync",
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
        gpu_fingerprint = self.sh(
            "nvidia-smi --query-gpu=uuid,name,compute_cap,driver_version --format=csv,noheader",
            timeout=30,
        ).strip()
        if not gpu_fingerprint:
            raise ProviderError("GPU setup failed: nvidia-smi did not report a visible NVIDIA GPU")

        def environment_stamp() -> str:
            torch_probe = (
                "import torch; assert torch.cuda.is_available(); assert torch.cuda.device_count() > 0; "
                "[(torch.mm(torch.ones((2, 2), device=f'cuda:{i}', dtype=torch.float16), "
                "torch.ones((2, 2), device=f'cuda:{i}', dtype=torch.float16)).sum().item()) "
                "for i in range(torch.cuda.device_count())]; "
                "print(torch.__version__); print(torch.version.cuda)"
            )
            torch_fingerprint = self.sh(
                f"{shlex.quote(self.s.python)} -c {shlex.quote(torch_probe)} "
                "2>/dev/null || printf 'torch-unavailable\\n'",
                check=False,
            ).strip()
            runtime_hash = hashlib.sha256(f"{gpu_fingerprint}\n{torch_fingerprint}".encode()).hexdigest()
            return f"{base_env_stamp}:{runtime_hash}"

        env_stamp = environment_stamp()
        ok = self.sh(
            f"grep -qxF {shlex.quote(env_stamp)} /tmp/.ancore_env_ok 2>/dev/null && echo OK",
            check=False,
        )
        if "OK" not in ok:  # fresh machine: install the trainer's libraries (a few minutes)
            print(f"gpu: installing trainer packages on {self.s.ssh_host} (setup_gpu.sh)...", flush=True)
            self.sh(
                f"PATH={shlex.quote(str(Path(self.s.python).parent))}:$PATH bash scripts/setup_gpu.sh",
                timeout=1800,
            )
            env_stamp = environment_stamp()
            self.sh(f"printf '%s\\n' {shlex.quote(env_stamp)} > /tmp/.ancore_env_ok")

    def put_file(self, local: Path, remote_rel: str) -> None:
        self.sh(f"mkdir -p {shlex.quote(str(Path(remote_rel).parent))}")
        self._rsync(str(local), f"{self.target}:{self.workdir}/{remote_rel}")

    def start(self, module: str, args: list[str], log_rel: str) -> int:
        """Start `python -m module args...` in the background on the machine; returns its pid."""
        hf = shlex.quote(f"{self.s.remote_dir.rstrip('/')}/hf_cache")
        argv = " ".join(shlex.quote(a) for a in args)
        out = self.sh(
            f"mkdir -p {shlex.quote(str(Path(log_rel).parent))}; HF_HOME={hf} setsid nohup {self.s.python} -m "
            f"{module} {argv} > {shlex.quote(log_rel)} 2>&1 < /dev/null & echo $!"
        )
        return int(out.strip().splitlines()[-1])

    def put_dir(self, local: Path, remote_rel: str) -> None:
        self.sh(f"mkdir -p {shlex.quote(remote_rel)}")
        self._rsync(f"{local}/", f"{self.target}:{self.workdir}/{remote_rel}/")

    def wait_http(self, port: int, path: str, timeout: float) -> bool:
        """Wait (on the machine) until http://localhost:port/path answers."""
        tries = max(1, int(timeout / 3))
        out = self.sh(
            f"for i in $(seq 1 {tries}); do curl -sf localhost:{port}{path} >/dev/null && echo READY && break; "
            f"sleep 3; done",
            timeout=timeout + 60,
            check=False,
        )
        return "READY" in out

    def tunnel(self, remote_port: int) -> tuple[int, Any]:
        """Forward a free local port to the machine's remote_port; returns (local_port, handle)."""
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            local = sock.getsockname()[1]
        proc = subprocess.Popen(
            [
                *self.ssh_base,
                "-o",
                "ControlMaster=no",
                "-o",
                "ControlPath=none",
                "-N",
                "-o",
                "ExitOnForwardFailure=yes",
                "-L",
                f"{local}:localhost:{remote_port}",
                self.target,
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        for _ in range(100):  # until the forward accepts connections
            if proc.poll() is not None:
                raise ProviderError(f"ssh tunnel failed: {proc.stderr.read().decode()[-300:]}")
            try:
                socket.create_connection(("127.0.0.1", local), timeout=1).close()
                return local, proc
            except OSError:
                time.sleep(0.2)
        proc.terminate()
        raise ProviderError("ssh tunnel did not come up")

    def close_tunnel(self, handle: Any) -> None:
        if handle is not None and handle.poll() is None:
            handle.terminate()
            try:
                handle.wait(5)
            except subprocess.TimeoutExpired:
                handle.kill()

    def is_alive(self, pid: int) -> bool:
        out = self.sh(f"kill -0 {pid} 2>/dev/null && echo ALIVE || echo GONE", check=False)
        if "ALIVE" in out:
            return True
        if "GONE" in out:
            return False
        raise ProviderError("could not tell whether the process is running")

    def kill(self, pid: int) -> None:
        self.sh(f"kill {pid} 2>/dev/null; sleep 3; kill -9 {pid} 2>/dev/null; true", check=False)

    def kill_if(self, pid: int, marker: str) -> bool:
        """Kill pid only if its command line mentions marker (pids get reused). True if it is gone now."""
        m = shlex.quote(marker)
        out = self.sh(
            f"if [ -e /proc/{pid} ] && grep -qa {m} /proc/{pid}/cmdline; then kill {pid}; sleep 3; "
            f"kill -9 {pid} 2>/dev/null; fi; if [ -e /proc/{pid} ] && grep -qa {m} /proc/{pid}/cmdline; "
            f"then echo STILL; else echo GONE; fi",
            check=False,
        )
        if "GONE" in out:
            return True
        if "STILL" in out:
            return False
        raise ProviderError("could not check the process")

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
