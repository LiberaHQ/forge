"""Teams: roles and permissions, invites, personal keys, SSO (OIDC, faked) and SCIM provisioning."""

from urllib.parse import parse_qs, urlparse

from ancore_api.routers import auth
from ancore_api.settings import get_settings


def _key_from(r):
    return parse_qs(urlparse(r.headers["location"]).fragment)["key"][0]


def test_roles_invites_keys_and_sso(client, make_user, monkeypatch):
    owner = make_user("boss@example.com", org="personal")
    s = get_settings()
    for k, v in (
        ("login_sso", True),
        ("oidc_issuer", "https://idp.test"),
        ("oidc_client_id", "ancore"),
        ("oidc_client_secret", "x"),
        ("console_url", "http://console.test"),
        ("allowed_emails", ""),
    ):
        monkeypatch.setattr(s, k, v)
    monkeypatch.setattr(auth, "oidc_discovery", lambda: {"authorization_endpoint": "https://idp.test/auth"})
    who = {"email": "viewer@example.com", "nonce": None}
    monkeypatch.setattr(auth, "oidc_claims", lambda code, nonce: {**who, "nonce": nonce})
    assert client.get("/v1/auth/config").json()["sso"] is True

    assert (
        client.post(
            "/v1/org/invites", json={"email": "viewer@example.com", "role": "viewer"}, headers=owner
        ).status_code
        == 201
    )
    start = client.get("/v1/auth/oidc/start", follow_redirects=False)
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    cb = client.get(f"/v1/auth/oidc/callback?code=c&state={state}", follow_redirects=False)
    viewer = {"Authorization": f"Bearer {_key_from(cb)}"}
    me = client.get("/v1/org/settings", headers=viewer).json()
    assert me["your_role"] == "viewer"
    assert client.get("/v1/projects", headers=viewer).status_code == 200
    assert client.post("/v1/projects", json={"name": "nope"}, headers=viewer).status_code == 403  # read-only
    assert client.post("/v1/chat/completions", json={"model": "x/y", "messages": []}, headers=viewer).status_code == 404

    members = {m["email"]: m for m in client.get("/v1/org/members", headers=owner).json()}
    assert members["viewer@example.com"]["role"] == "viewer"
    vid = members["viewer@example.com"]["id"]
    assert client.patch(f"/v1/org/members/{vid}", json={"role": "member"}, headers=viewer).status_code == 403
    assert client.patch(f"/v1/org/members/{vid}", json={"role": "member"}, headers=owner).json()["role"] == "member"
    assert client.post("/v1/projects", json={"name": "ok"}, headers=viewer).status_code == 201
    boss = members["boss@example.com"]["id"]
    assert (
        client.patch(f"/v1/org/members/{boss}", json={"role": "admin"}, headers=owner).status_code == 409
    )  # last owner
    assert client.patch("/v1/org/settings", json={"zdr_default": True}, headers=viewer).status_code == 403

    k = client.post("/v1/keys", json={"name": "laptop", "days": 30}, headers=viewer).json()
    mine = {"Authorization": f"Bearer {k['key']}"}
    assert client.get("/v1/me", headers=mine).status_code == 200
    kid = next(x["id"] for x in client.get("/v1/keys", headers=viewer).json() if x["name"] == "laptop")
    client.delete(f"/v1/keys/{kid}", headers=viewer)
    assert client.get("/v1/me", headers=mine).status_code == 401

    client.patch(f"/v1/org/members/{vid}", json={"active": False}, headers=owner)
    assert client.get("/v1/me", headers=viewer).status_code == 401  # deactivated
    who["email"] = "stranger@other.com"  # SSO lets in anyone the provider vouches for, as a member
    start = client.get("/v1/auth/oidc/start", follow_redirects=False)
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    r = client.get(f"/v1/auth/oidc/callback?code=c&state={state}", follow_redirects=False)
    stranger = {"Authorization": f"Bearer {_key_from(r)}"}
    assert client.get("/v1/org/settings", headers=stranger).json()["your_role"] == "member"


def test_scim(client, make_user, monkeypatch):
    make_user("boss@example.com", org="personal")
    monkeypatch.setattr(get_settings(), "scim_token", "scim-secret")
    h = {"Authorization": "Bearer scim-secret"}
    assert client.get("/scim/v2/Users", headers={"Authorization": "Bearer wrong"}).status_code == 401
    u = client.post(
        "/scim/v2/Users",
        json={
            "userName": "New@Example.com",
            "externalId": "ext-1",
            "displayName": "New",
            "roles": [{"value": "viewer"}],
        },
        headers=h,
    )
    assert (
        u.status_code == 201 and u.json()["userName"] == "new@example.com" and u.json()["roles"][0]["value"] == "viewer"
    )
    uid = u.json()["id"]
    found = client.get('/scim/v2/Users?filter=userName eq "new@example.com"', headers=h).json()
    assert found["totalResults"] == 1
    assert client.post("/scim/v2/Users", json={"userName": "new@example.com"}, headers=h).status_code == 409
    p = client.patch(
        f"/scim/v2/Users/{uid}", json={"Operations": [{"op": "replace", "path": "active", "value": False}]}, headers=h
    )
    assert p.json()["active"] is False
    assert client.delete(f"/scim/v2/Users/{uid}", headers=h).status_code == 204
    assert client.get("/scim/v2/ServiceProviderConfig", headers=h).json()["patch"]["supported"] is True
