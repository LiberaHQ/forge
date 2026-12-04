"""Worker settings (ANCORE_GPU_* in .env)."""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

from ancore_api.settings import REPO_ROOT


class WorkerSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ANCORE_GPU_", env_file=REPO_ROOT / ".env", extra="ignore")

    # The GPU machine, reached over SSH with your normal SSH key (Phase 2.4 runs on one known box;
    # renting machines through a provider API comes later).
    ssh_host: str = ""
    ssh_port: int = 22
    ssh_user: str = "root"
    ssh_identity_file: str = ""
    ssh_accept_new_host_keys: bool = False
    known_hosts_file: str = ""  # empty = ~/.ssh/known_hosts
    remote_dir: str = "/workspace/forge"
    python: str = "/venv/main/bin/python"

    hourly_usd: float = 0.0  # what the machine costs, for the run's cost estimate
    max_runtime_min: int = 180  # stop any run that goes longer
    max_cost_usd: float = 5.0  # stop any run whose estimate goes higher
    poll_seconds: float = 10.0


@lru_cache
def get_worker_settings() -> WorkerSettings:
    return WorkerSettings()


def settings_for_compute(name: str) -> WorkerSettings:
    """WorkerSettings for a named compute target (registered with ancore compute add)."""
    from sqlalchemy import select

    from ancore_api.db import SessionLocal
    from ancore_api.models import ComputeTarget, GpuRental

    with SessionLocal() as db:
        c = db.scalar(select(ComputeTarget).where(ComputeTarget.name == name))
        if c is None:
            raise SystemExit(f"no compute target '{name}' (add it with ancore compute add)")
        is_rental = db.scalar(select(GpuRental.id).where(GpuRental.target_name == name)) is not None
        base = get_worker_settings()
        return WorkerSettings(
            ssh_host=c.ssh_host,
            ssh_port=c.ssh_port,
            ssh_user=c.ssh_user,
            ssh_identity_file=base.ssh_identity_file,
            ssh_accept_new_host_keys=is_rental,
            # rented machines' addresses are reused by the providers: a key remembered for an earlier machine at
            # the same address must not lock this one out (target names are never reused)
            known_hosts_file=f"/tmp/ancore-known-hosts-{name}" if is_rental else "",
            remote_dir=c.remote_dir,
            python=c.python,
            hourly_usd=c.hourly_usd,
            max_runtime_min=c.max_runtime_min,
            max_cost_usd=c.max_cost_usd,
            poll_seconds=base.poll_seconds,
        )


def heartbeat_compute(name: str) -> None:
    from datetime import UTC, datetime

    from sqlalchemy import select

    from ancore_api.db import SessionLocal
    from ancore_api.models import ComputeTarget

    with SessionLocal() as db:
        c = db.scalar(select(ComputeTarget).where(ComputeTarget.name == name))
        if c is not None:
            c.heartbeat_at = datetime.now(UTC)
            db.commit()
