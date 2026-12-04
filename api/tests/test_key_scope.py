"""Keys scoped to their own projects: a new key sees only what it created."""

from ancore_api import db
from ancore_api.models import ApiKey


def test_own_scoped_keys(client, make_user):
    main = make_user()  # an "all" key, like the one in your .env
    old = client.post("/v1/projects", json={"name": "old-project"}, headers=main).json()
    k1 = client.post("/v1/keys", json={"name": "k1"}, headers=main).json()
    k2 = client.post("/v1/keys", json={"name": "k2"}, headers=main).json()
    assert k1["scope"] == "own"
    h1, h2 = ({"Authorization": f"Bearer {k['key']}"} for k in (k1, k2))

    assert client.get("/v1/projects", headers=h1).json() == []  # nothing from before
    assert client.get(f"/v1/projects/{old['id']}", headers=h1).status_code == 404
    assert client.get(f"/v1/projects/{old['id']}/runs", headers=h1).status_code == 404
    mine = client.post("/v1/projects", json={"name": "k1-project"}, headers=h1).json()
    assert [p["name"] for p in client.get("/v1/projects", headers=h1).json()] == ["k1-project"]
    assert client.get("/v1/projects", headers=h2).json() == []  # other new key: still nothing
    assert client.get(f"/v1/projects/{mine['id']}", headers=h2).status_code == 404
    assert {p["name"] for p in client.get("/v1/projects", headers=main).json()} == {"old-project", "k1-project"}

    ask = {"model": "old-project/x", "messages": [{"role": "user", "content": "hi"}]}
    assert client.post("/v1/chat/completions", json=ask, headers=h1).status_code == 404  # can't call others' models
    assert client.post("/v1/keys", json={"name": "wider", "scope": "all"}, headers=h1).status_code == 403
    assert client.post("/v1/keys", json={"name": "sib"}, headers=h1).json()["scope"] == "own"
    assert client.get("/v1/billing", headers=h1).json()["runs"]["by_project"] == {}

    with db.SessionLocal() as s:  # keys made before this change keep seeing everything
        assert s.query(ApiKey).filter(ApiKey.name == "default").one().scope == "all"


def test_limited_keys_get_nothing_org_wide(client, make_user, monkeypatch):
    from ancore_api.routers import access

    monkeypatch.setattr(access, "_limited", lambda request, per_hour=5: False)
    main = make_user("boss@example.com", org="personal")
    client.put("/v1/org/secrets/SHARED", json={"value": "x"}, headers=main)
    client.post("/v1/org/invites", json={"email": "new@example.com"}, headers=main)
    client.post("/v1/access-requests", json={"email": "asker@example.com"})
    client.post("/v1/org/compute", json={"name": "big", "ssh_host": "h"}, headers=main)
    k = client.post("/v1/keys", json={"name": "limited"}, headers=main).json()
    lim = {"Authorization": f"Bearer {k['key']}"}

    s = client.get("/v1/org/settings", headers=lim).json()
    assert s["limited"] is True and s["name"] == "your own projects"
    assert [m["email"] for m in client.get("/v1/org/members", headers=lim).json()] == ["boss@example.com"]
    assert client.get("/v1/org/invites", headers=lim).json() == []
    assert client.get("/v1/org/secrets", headers=lim).json() == []
    assert client.get("/v1/org/compute", headers=lim).json()["targets"] == []
    assert [x["name"] for x in client.get("/v1/keys", headers=lim).json()] == [
        "limited"
    ]  # not the account's other keys
    for method, path, body in (
        ("GET", "/v1/org/access-requests", None),
        ("POST", "/v1/org/invites", {"email": "a@b.co"}),
        ("PATCH", "/v1/org/settings", {"zdr_default": True}),
        ("PUT", "/v1/org/secrets/X", {"value": "y"}),
        ("POST", "/v1/org/compute", {"name": "c", "ssh_host": "h"}),
        ("POST", "/v1/serving/start", None),
        ("POST", "/v1/serving/stop", None),
    ):
        assert client.request(method, path, json=body, headers=lim).status_code == 403, path
    main_key = next(x for x in client.get("/v1/keys", headers=main).json() if x["name"] == "default")
    assert client.delete(f"/v1/keys/{main_key['id']}", headers=lim).status_code == 404  # can't revoke the main key


def test_keys_made_from_a_limited_key_share_its_projects(client, make_user):
    main = make_user()
    k1 = client.post("/v1/keys", json={"name": "k1"}, headers=main).json()
    h1 = {"Authorization": f"Bearer {k1['key']}"}
    client.post("/v1/projects", json={"name": "helloowo"}, headers=h1)
    sib = client.post("/v1/keys", json={"name": "laptop"}, headers=h1).json()
    hs = {"Authorization": f"Bearer {sib['key']}"}
    assert [p["name"] for p in client.get("/v1/projects", headers=hs).json()] == ["helloowo"]  # same projects
    client.post("/v1/projects", json={"name": "from-sibling"}, headers=hs)
    assert {p["name"] for p in client.get("/v1/projects", headers=h1).json()} == {"helloowo", "from-sibling"}
    assert {k["name"] for k in client.get("/v1/keys", headers=h1).json()} == {"k1", "laptop"}  # its family
    fresh = client.post("/v1/keys", json={"name": "fresh"}, headers=main).json()  # a full key starts a new family
    assert client.get("/v1/projects", headers={"Authorization": f"Bearer {fresh['key']}"}).json() == []
    other = next(k for k in client.get("/v1/keys", headers=h1).json() if k["name"] == "laptop")
    assert client.delete(f"/v1/keys/{other['id']}", headers=h1).status_code == 204  # can remove a sibling
