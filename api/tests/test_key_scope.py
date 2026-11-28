"""Keys scoped to their own projects: a new key sees only what it created."""

from forge_api import db
from forge_api.models import ApiKey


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
