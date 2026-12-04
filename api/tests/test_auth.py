from datetime import UTC, datetime

from sqlalchemy import select, update

from ancore_api import db
from ancore_api.models import ApiKey


def test_health_needs_no_key(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_missing_key_is_401(client):
    r = client.get("/v1/projects")
    assert r.status_code == 401


def test_wrong_key_is_401(client, make_user):
    make_user()
    r = client.get("/v1/projects", headers={"Authorization": "Bearer ancore_not-a-real-key"})
    assert r.status_code == 401


def test_valid_key_works_and_is_stored_hashed(client, make_user):
    h = make_user("a@example.com")
    me = client.get("/v1/me", headers=h).json()
    assert me["email"] == "a@example.com"
    key = h["Authorization"].removeprefix("Bearer ")
    with db.SessionLocal() as s:
        row = s.scalar(select(ApiKey))
        assert row.key_hash != key and key not in row.key_hash
        assert row.last_used_at is not None


def test_revoked_key_is_401(client, make_user):
    h = make_user()
    with db.SessionLocal() as s:
        s.execute(update(ApiKey).values(revoked_at=datetime.now(UTC)))
        s.commit()
    assert client.get("/v1/me", headers=h).status_code == 401


def test_other_orgs_projects_are_invisible(client, make_user):
    alice, bob = make_user("alice@example.com", "a"), make_user("bob@example.com", "b")
    pid = client.post("/v1/projects", json={"name": "secret-stuff"}, headers=alice).json()["id"]
    assert client.get(f"/v1/projects/{pid}", headers=bob).status_code == 404
    assert client.get("/v1/projects", headers=bob).json() == []
    assert (
        client.post(f"/v1/projects/{pid}/runs", json={"kind": "sft", "spec": {"model": "x"}}, headers=bob).status_code
        == 404
    )


def test_cors_allows_the_web_console(client):
    r = client.options(
        "/v1/projects",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert r.headers.get("access-control-allow-origin") == "http://localhost:3000"
