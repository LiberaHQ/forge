"""Google sign-in with Google itself faked (no network)."""

from urllib.parse import parse_qs, urlparse

import pytest

from ancore_api.routers import auth
from ancore_api.settings import get_settings


@pytest.fixture
def google(monkeypatch, make_user):
    make_user("existing@example.com", org="personal")
    s = get_settings()
    monkeypatch.setattr(s, "google_client_id", "cid.apps.googleusercontent.com")
    monkeypatch.setattr(s, "google_client_secret", "shh")
    monkeypatch.setattr(s, "login_sso", True)
    monkeypatch.setattr(s, "allowed_emails", "me@gmail.com, existing@example.com")
    monkeypatch.setattr(s, "console_url", "http://console.test")
    claims = {"email": "me@gmail.com", "email_verified": True, "name": "Me"}
    monkeypatch.setattr(auth, "exchange_code", lambda code: {"id_token": f"tok-{code}"})
    monkeypatch.setattr(auth, "verify_id_token", lambda tok: dict(claims))
    return claims


def _start(client, next_path="/projects/x/training"):
    r = client.get(f"/v1/auth/google/start?next={next_path}", follow_redirects=False)
    assert r.status_code == 303
    q = parse_qs(urlparse(r.headers["location"]).query)
    assert q["client_id"] == ["cid.apps.googleusercontent.com"] and q["scope"] == ["openid email profile"]
    assert q["redirect_uri"] == ["http://testserver/v1/auth/google/callback"]
    return q["state"][0]


def _fragment(r):
    loc = r.headers["location"]
    return urlparse(loc), parse_qs(urlparse(loc).fragment)


def test_config_reports_google(client, google):
    assert client.get("/v1/auth/config").json()["google"] is True


def test_full_sign_in_creates_session_in_default_org(client, google):
    state = _start(client)
    r = client.get(f"/v1/auth/google/callback?code=abc&state={state}", follow_redirects=False)
    url, frag = _fragment(r)
    assert url.netloc == "console.test" and url.path == "/login" and frag["next"] == ["/projects/x/training"]
    key = frag["key"][0]
    me = client.get("/v1/me", headers={"Authorization": f"Bearer {key}"}).json()
    assert me["email"] == "me@gmail.com" and me["org_name"] == "personal"
    # logging out ends this session only
    client.post("/v1/auth/logout", headers={"Authorization": f"Bearer {key}"})
    assert client.get("/v1/me", headers={"Authorization": f"Bearer {key}"}).status_code == 401


def test_not_allowed_email_is_refused(client, google):
    google["email"] = "stranger@gmail.com"
    state = _start(client)
    r = client.get(f"/v1/auth/google/callback?code=abc&state={state}", follow_redirects=False)
    url, frag = _fragment(r)
    assert "key" not in frag and "not+allowed" in url.query


def test_unverified_email_is_refused(client, google):
    google["email_verified"] = False
    state = _start(client)
    r = client.get(f"/v1/auth/google/callback?code=abc&state={state}", follow_redirects=False)
    assert "key" not in _fragment(r)[1]


def test_state_from_another_browser_is_refused(client, google):
    state = _start(client)
    client.cookies.clear()  # the CSRF cookie belongs to the browser that started the sign-in
    r = client.get(f"/v1/auth/google/callback?code=abc&state={state}", follow_redirects=False)
    assert "key" not in _fragment(r)[1] and "another+browser" in urlparse(r.headers["location"]).query


def test_tampered_state_and_open_redirect(client, google):
    state = _start(client, next_path="https://evil.example/steal")
    r = client.get(f"/v1/auth/google/callback?code=abc&state={state}", follow_redirects=False)
    assert _fragment(r)[1]["next"] == ["/projects"]  # never sent to another site
    _start(client)
    bad = client.get(f"/v1/auth/google/callback?code=abc&state={state[:-2]}xx", follow_redirects=False)
    assert "key" not in _fragment(bad)[1]


def test_existing_user_signs_in_to_their_account(client, google):
    google["email"] = "existing@example.com"
    state = _start(client)
    key = _fragment(client.get(f"/v1/auth/google/callback?code=abc&state={state}", follow_redirects=False))[1]["key"][0]
    assert client.get("/v1/me", headers={"Authorization": f"Bearer {key}"}).json()["email"] == "existing@example.com"
