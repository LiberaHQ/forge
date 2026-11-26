"""Worker settings (FORGE_GPU_* in .env)."""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

from forge_api.settings import REPO_ROOT


class WorkerSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FORGE_GPU_", env_file=REPO_ROOT / ".env", extra="ignore")

    # The GPU machine, reached over SSH with your normal SSH key (Phase 2.4 runs on one known box;
    # renting machines through a provider API comes later).
    ssh_host: str = ""
    ssh_port: int = 22
    ssh_user: str = "root"
    remote_dir: str = "/workspace/forge"
    python: str = "/venv/main/bin/python"

    hourly_usd: float = 0.0  # what the machine costs, for the run's cost estimate
    max_runtime_min: int = 180  # stop any run that goes longer
    max_cost_usd: float = 5.0  # stop any run whose estimate goes higher
    poll_seconds: float = 10.0


@lru_cache
def get_worker_settings() -> WorkerSettings:
    return WorkerSettings()
