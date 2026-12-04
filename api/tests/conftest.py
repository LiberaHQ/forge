"""Tests run against a real Postgres database (default: local `forge_test`),
migrated with Alembic so the migrations get tested too."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

TEST_URL = os.environ.get("ANCORE_TEST_DATABASE_URL", "postgresql+psycopg://localhost:5432/forge_test")
os.environ["ANCORE_DATABASE_URL"] = TEST_URL
os.environ["ANCORE_MASTER_KEY"] = Fernet.generate_key().decode()
os.environ["ANCORE_PUBLIC_URL"] = "http://testserver"
os.environ["ANCORE_REDIS_URL"] = os.environ.get("ANCORE_TEST_REDIS_URL", "redis://localhost:6379/15")  # not your db 0
os.environ["ANCORE_STORAGE_BACKEND"] = "local"
os.environ["ANCORE_CREDITS_ENABLED"] = "false"  # tests that need credits turn them on themselves
os.environ["ANCORE_STORAGE_DIR"] = tempfile.mkdtemp(prefix="ancore-test-storage-")

from ancore_api import db  # noqa: E402
from ancore_api.models import ApiKey, Org, User  # noqa: E402
from ancore_api.security import new_api_key  # noqa: E402
from ancore_api.settings import get_settings  # noqa: E402
from ancore_api.storage import get_storage  # noqa: E402

TABLES = (
    "gpu_rentals, serving_switches, credit_entries, deposits, wallets, chain_cursors, machine_status, "
    "access_requests, compute_targets, invites, hosted_harnesses, org_secrets, "
    "project_versions, collections, "
    "workflows, "
    "deployment_versions, routers, "
    "deployment_usage, "
    "deployments, serving_nodes, eval_scores, run_events, checkpoints, runs, "
    "datasets, secrets, projects, api_keys, users, orgs"
)


@pytest.fixture(scope="session", autouse=True)
def migrated():
    get_settings.cache_clear()
    get_storage.cache_clear()
    eng = create_engine(TEST_URL)
    with eng.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    eng.dispose()
    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    cfg.attributes["database_url"] = TEST_URL
    command.upgrade(cfg, "head")
    db.configure(TEST_URL)
    yield


@pytest.fixture(autouse=True)
def clean():
    yield
    with db.engine().begin() as c:
        # a request left open by a failed test must not block the cleanup (test database only)
        c.execute(
            text(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = current_database() "
                "AND state LIKE 'idle in transaction%' AND pid <> pg_backend_pid()"
            )
        )
        c.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))


@pytest.fixture
def client():
    from ancore_api.main import app

    return TestClient(app)


@pytest.fixture
def make_user():
    """make_user(email) -> headers with a fresh API key for a user in a new org."""

    def _make(email: str = "me@example.com", org: str = "personal", role: str = "owner") -> dict:
        key, prefix, key_hash = new_api_key()
        with db.SessionLocal() as s:
            o = Org(name=org)
            s.add(o)
            s.flush()
            u = User(org_id=o.id, email=email, role=role)
            s.add(u)
            s.flush()
            s.add(ApiKey(user_id=u.id, prefix=prefix, key_hash=key_hash))
            s.commit()
        return {"Authorization": f"Bearer {key}"}

    return _make


def pytest_configure(config):
    config.addinivalue_line("markers", "real_serving_switch: use the per-workspace serving switches as they are")


@pytest.fixture(autouse=True)
def _serving_on_for_every_workspace(request, monkeypatch):
    """Most tests are about the gateway or the serving manager, not about who switched serving on: treat every
    workspace as switched on unless a test asks for the real switches."""
    if request.node.get_closest_marker("real_serving_switch"):
        return
    from sqlalchemy import select as _select

    from ancore_api import serving_switch
    from ancore_api.models import Org

    monkeypatch.setattr(serving_switch, "is_on", lambda db, org_id, node_id=None: True)
    monkeypatch.setattr(serving_switch, "deployment_on", lambda db, d: True)
    monkeypatch.setattr(serving_switch, "orgs_on", lambda db, node_id=None: set(db.scalars(_select(Org.id))))
