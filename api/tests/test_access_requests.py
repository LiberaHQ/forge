"""API keys on request: ask, get approved (own workspace or join), collect the key once; Google/SSO off by default."""

from ancore_api.routers import access
from ancore_api.settings import get_settings


def test_request_approve_claim_and_isolation(client, make_user, monkeypatch):
    monkeypatch.setattr(access, "_limited", lambda request, per_hour=5: False)
    admin = make_user("boss@example.com", org=get_settings().default_org)
    pid = client.post("/v1/projects", json={"name": "secret-project"}, headers=admin).json()["id"]

    cfg = client.get("/v1/auth/config").json()
    assert cfg["api_key"] is True and cfg["google"] is False and cfg["access_requests"] is True
    assert "turned off" in client.get("/v1/auth/google/start", follow_redirects=False).headers["location"].replace(
        "+", " "
    )

    a = client.post("/v1/access-requests", json={"email": "Ana@Example.com", "name": "Ana", "reason": "evals"}).json()
    assert a["status"] == "pending" and a["claim_code"].startswith("claim_")
    assert client.post("/v1/access-requests", json={"email": "ana@example.com"}).status_code == 409  # one at a time
    b = client.post("/v1/access-requests", json={"email": "bo@example.com", "name": "Bo"}).json()
    c = client.post("/v1/access-requests", json={"email": "cy@example.com"}).json()

    bad = client.post(f"/v1/access-requests/{a['id']}/status", json={"claim_code": "claim_wrong"})
    assert bad.status_code == 404
    assert client.post(f"/v1/access-requests/{a['id']}/claim", json={"claim_code": a["claim_code"]}).status_code == 409

    pending = client.get("/v1/org/access-requests", headers=admin).json()
    assert {p["email"] for p in pending} == {"ana@example.com", "bo@example.com", "cy@example.com"}
    client.post(f"/v1/org/access-requests/{a['id']}/approve", json={"workspace": "own"}, headers=admin)
    client.post(
        f"/v1/org/access-requests/{b['id']}/approve", json={"workspace": "join", "role": "viewer"}, headers=admin
    )
    client.post(f"/v1/org/access-requests/{c['id']}/reject", json={"note": "not now"}, headers=admin)

    st = client.post(f"/v1/access-requests/{c['id']}/status", json={"claim_code": c["claim_code"]}).json()
    assert st["status"] == "rejected" and st["note"] == "not now"
    ka = client.post(f"/v1/access-requests/{a['id']}/claim", json={"claim_code": a["claim_code"]}).json()
    assert ka["role"] == "owner" and "workspace" in ka["org"]
    assert client.post(f"/v1/access-requests/{a['id']}/claim", json={"claim_code": a["claim_code"]}).status_code == 409
    ana = {"Authorization": f"Bearer {ka['key']}"}
    assert client.get("/v1/me", headers=ana).json()["email"] == "ana@example.com"
    assert client.get("/v1/projects", headers=ana).json() == []  # her own workspace: none of the admin's projects
    assert client.get(f"/v1/projects/{pid}/runs", headers=ana).status_code == 404
    assert client.post("/v1/projects", json={"name": "anas"}, headers=ana).status_code == 201

    kb = client.post(f"/v1/access-requests/{b['id']}/claim", json={"claim_code": b["claim_code"]}).json()
    bo = {"Authorization": f"Bearer {kb['key']}"}
    assert [p["name"] for p in client.get("/v1/projects", headers=bo).json()] == ["secret-project"]  # joined as viewer
    assert client.post("/v1/projects", json={"name": "x"}, headers=bo).status_code == 403
    assert client.get("/v1/org/access-requests", headers=ana).status_code == 403  # only the main org's admins review


def test_requests_can_be_switched_off(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "access_requests", False)
    assert client.post("/v1/access-requests", json={"email": "a@b.co"}).status_code == 403


def test_admin_key_management(client, make_user, monkeypatch):
    monkeypatch.setattr(access, "_limited", lambda request, per_hour=5: False)
    admin = make_user("boss@example.com", org=get_settings().default_org)
    req = client.post("/v1/access-requests", json={"email": "ann@example.com", "name": "Ann"}).json()
    r = client.post(
        f"/v1/org/access-requests/{req['id']}/approve", json={"workspace": "own", "issue_key": True}, headers=admin
    ).json()
    assert r["key"].startswith("ancore_") and r["claimed"] is True
    assert (
        client.post(f"/v1/access-requests/{req['id']}/claim", json={"claim_code": req["claim_code"]}).status_code == 409
    )

    new = client.post(
        "/v1/org/keys",
        json={
            "email": "ben@example.com",
            "person_name": "Ben",
            "workspace": "join",
            "role": "viewer",
            "name": "ben laptop",
            "days": 30,
        },
        headers=admin,
    ).json()
    assert new["role"] == "viewer" and new["scope"] == "own"
    ben = {"Authorization": f"Bearer {new['key']}"}
    assert client.get("/v1/me", headers=ben).json()["email"] == "ben@example.com"

    keys = client.get("/v1/org/keys", headers=admin).json()
    assert {k["email"] for k in keys} >= {"boss@example.com", "ann@example.com", "ben@example.com"}
    ann_user = next(k["user_id"] for k in keys if k["email"] == "ann@example.com")
    second = client.post(
        "/v1/org/keys", json={"user_id": ann_user, "name": "ann ci", "scope": "all"}, headers=admin
    ).json()
    assert second["workspace"].endswith("workspace") and second["scope"] == "all"

    upd = client.patch(
        f"/v1/org/keys/{new['id']}", json={"name": "ben desk", "scope": "all", "no_expiry": True}, headers=admin
    ).json()
    assert (upd["name"], upd["scope"], upd["expires_at"]) == ("ben desk", "all", None)
    assert client.delete(f"/v1/org/keys/{new['id']}", headers=admin).status_code == 204
    assert client.get("/v1/me", headers=ben).status_code == 401
    assert new["id"] not in {k["id"] for k in client.get("/v1/org/keys", headers=admin).json()}
    assert new["id"] in {k["id"] for k in client.get("/v1/org/keys?revoked=true", headers=admin).json()}
    mine = next(k for k in keys if k["email"] == "boss@example.com")
    assert client.delete(f"/v1/org/keys/{mine['id']}", headers=admin).status_code == 409  # not your own sign-in key
    assert client.get("/v1/org/keys", headers=ben).status_code == 401
    assert (
        client.post(
            "/v1/org/keys", json={"email": "x@example.com"}, headers={"Authorization": f"Bearer {r['key']}"}
        ).status_code
        == 403
    )
