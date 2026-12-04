"""SSO against a real (local) OpenID Connect provider: discovery, authorization redirect, token endpoint and
RS256-signed ID tokens checked with the provider's JWKS. And SCIM requests shaped like Okta's and Entra ID's."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from ancore_api.settings import get_settings


@pytest.fixture
def idp():
    """A tiny OIDC provider. state["claims"] are put in the next ID token; state["key"] signs it."""
    good = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    state = {"key": good, "good": good, "claims": {}, "codes": {}}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, obj, code=200):
            data = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            base = state["issuer"]
            if self.path == "/.well-known/openid-configuration":
                return self._json(
                    {
                        "issuer": base,
                        "authorization_endpoint": f"{base}/authorize",
                        "token_endpoint": f"{base}/token",
                        "jwks_uri": f"{base}/jwks",
                    }
                )
            if self.path == "/jwks":
                jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(good.public_key()))
                return self._json({"keys": [{**jwk, "kid": "k1", "use": "sig", "alg": "RS256"}]})
            self._json({}, 404)

        def do_POST(self):
            form = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
            if self.path != "/token" or form.get("client_secret") != ["s3cret"]:
                return self._json({"error": "invalid_client"}, 401)
            nonce = state["codes"].pop(form["code"][0], None)
            now = int(time.time())
            claims = {
                "iss": state["issuer"],
                "aud": "ancore-app",
                "iat": now,
                "exp": now + 300,
                "nonce": nonce,
                "sub": "u1",
                **state["claims"],
            }
            token = jwt.encode(claims, state["key"], algorithm="RS256", headers={"kid": "k1"})
            self._json({"id_token": token, "access_token": "x", "token_type": "Bearer"})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    state["issuer"] = f"http://127.0.0.1:{srv.server_address[1]}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield state
    srv.shutdown()


def _sign_in(client, idp, claims, key=None):
    idp["claims"] = claims
    if key is not None:
        idp["key"] = key
    elif idp["key"] is None:
        idp["key"] = idp["good"]
    start = client.get("/v1/auth/oidc/start?next=/projects", follow_redirects=False)
    q = parse_qs(urlparse(start.headers["location"]).query)
    assert start.headers["location"].startswith(f"{idp['issuer']}/authorize")
    assert q["client_id"] == ["ancore-app"] and q["redirect_uri"] == ["http://testserver/v1/auth/oidc/callback"]
    idp["codes"]["code-1"] = q["nonce"][0]  # the user signs in at the provider, which redirects back
    r = client.get(f"/v1/auth/oidc/callback?code=code-1&state={q['state'][0]}", follow_redirects=False)
    loc = urlparse(r.headers["location"])
    return {**parse_qs(loc.query), **parse_qs(loc.fragment)}  # errors come in the query, keys in the fragment


def test_real_oidc_flow(client, make_user, idp, monkeypatch):
    make_user("boss@example.com", org="personal")
    s = get_settings()
    for k, v in (
        ("login_sso", True),
        ("oidc_issuer", idp["issuer"]),
        ("oidc_client_id", "ancore-app"),
        ("oidc_client_secret", "s3cret"),
        ("console_url", "http://console.test"),
    ):
        monkeypatch.setattr(s, k, v)

    frag = _sign_in(client, idp, {"email": "Ana@Example.com", "email_verified": True, "name": "Ana"})
    assert "key" in frag, frag
    me = client.get("/v1/me", headers={"Authorization": f"Bearer {frag['key'][0]}"}).json()
    assert me["email"] == "ana@example.com" and me["org_name"] == "personal"

    # a token signed by someone else is refused
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    frag = _sign_in(client, idp, {"email": "evil@example.com"}, key=other)
    assert "key" not in frag and "SSO sign-in failed" in frag["error"][0]
    # a token for another app (wrong audience) is refused
    idp["key"] = None
    frag = _sign_in(client, idp, {"email": "ana@example.com", "aud": "someone-else"}, key=None)
    assert "key" not in frag and "SSO sign-in failed" in frag["error"][0]


def test_scim_like_okta_and_entra(client, make_user, monkeypatch):
    make_user("boss@example.com", org="personal")
    monkeypatch.setattr(get_settings(), "scim_token", "tok")
    h = {"Authorization": "Bearer tok", "Content-Type": "application/scim+json"}
    core = "urn:ietf:params:scim:schemas:core:2.0:User"
    patch = "urn:ietf:params:scim:api:messages:2.0:PatchOp"

    # Okta: look up, create, deactivate with a path-less replace, replace the whole user
    assert (
        client.get('/scim/v2/Users?filter=userName eq "jo@example.com"&startIndex=1&count=100', headers=h).json()[
            "totalResults"
        ]
        == 0
    )
    jo = client.post(
        "/scim/v2/Users",
        headers=h,
        json={
            "schemas": [core],
            "userName": "jo@example.com",
            "name": {"givenName": "Jo", "familyName": "Lee"},
            "emails": [{"primary": True, "value": "jo@example.com", "type": "work"}],
            "active": True,
        },
    ).json()
    assert jo["displayName"] == "Jo Lee" and jo["active"] is True
    off = client.patch(
        f"/scim/v2/Users/{jo['id']}",
        headers=h,
        json={"schemas": [patch], "Operations": [{"op": "replace", "value": {"active": False}}]},
    ).json()
    assert off["active"] is False
    back = client.put(
        f"/scim/v2/Users/{jo['id']}",
        headers=h,
        json={
            "schemas": [core],
            "id": jo["id"],
            "userName": "jo@example.com",
            "name": {"givenName": "Jo", "familyName": "Park"},
            "active": True,
        },
    ).json()
    assert back["active"] is True and back["displayName"] == "Jo Park"

    # Entra ID: externalId filter, capitalised ops, string booleans, role via roles
    ent = client.post(
        "/scim/v2/Users",
        headers=h,
        json={
            "schemas": [core],
            "externalId": "0a1b",
            "userName": "sam@contoso.com",
            "active": True,
            "displayName": "Sam",
            "roles": [{"value": "viewer", "primary": True}],
        },
    ).json()
    assert ent["roles"][0]["value"] == "viewer"
    assert client.get('/scim/v2/Users?filter=externalId eq "0a1b"', headers=h).json()["totalResults"] == 1
    r = client.patch(
        f"/scim/v2/Users/{ent['id']}",
        headers=h,
        json={
            "schemas": [patch],
            "Operations": [
                {"op": "Replace", "path": "active", "value": "False"},
                {"op": "Replace", "path": "displayName", "value": "Sam Ortiz"},
            ],
        },
    ).json()
    assert r["active"] is False and r["displayName"] == "Sam Ortiz"
