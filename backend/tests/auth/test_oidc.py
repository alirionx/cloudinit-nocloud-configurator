"""Sign-in with an OpenID Connect provider (FR-020), against an in-process provider."""

import logging
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.auth.oidc import FLOW_COOKIE
from app.auth.service import COOKIE_NAME
from app.main import create_app
from app.settings import Settings
from tests.auth.conftest import ALICE_PASSWORD, BASE_URL, Clock, login
from tests.auth.oidc_provider import (
    CLIENT_ID,
    CLIENT_SECRET,
    ISSUER,
    PUBLIC_URL,
    FakeProvider,
    new_key,
)


@pytest.fixture
def provider() -> FakeProvider:
    return FakeProvider()


@pytest.fixture
def make_oidc_client(tmp_path: Path, provider: FakeProvider) -> Iterator[Callable[..., TestClient]]:
    clients: list[TestClient] = []

    def make(**overrides: Any) -> TestClient:
        values: dict[str, Any] = {
            "tinydb_path": tmp_path / "db.json",
            "auth_initial_username": "alice",
            "auth_initial_password": ALICE_PASSWORD,
            "public_url": PUBLIC_URL,
            "oidc_issuer_url": ISSUER,
            "oidc_client_id": CLIENT_ID,
            "oidc_client_secret": CLIENT_SECRET,
            "oidc_button_label": "Sign in with Keycloak",
        }
        values.update(overrides)
        app = create_app(Settings(**values), oidc_client=provider.client())
        client = TestClient(app, base_url=BASE_URL)
        client.__enter__()
        clients.append(client)
        return client

    yield make
    for client in reversed(clients):
        client.__exit__(None, None, None)


@pytest.fixture
def client(make_oidc_client: Callable[..., TestClient]) -> TestClient:
    return make_oidc_client()


def start(client: TestClient, redirect: str = "/configurations/abc") -> str:
    """Click the button: returns the provider URL the browser is sent to."""
    response = client.get(f"/api/auth/oidc/login?redirect={redirect}", follow_redirects=False)
    assert response.status_code == 302, response.text
    return response.headers["location"]


def callback(client: TestClient, query: str) -> str:
    """The provider redirects back: returns where the app sends the browser."""
    response = client.get(f"/api/auth/oidc/callback?{query}", follow_redirects=False)
    assert response.status_code == 302, response.text
    return response.headers["location"]


def sign_in(client: TestClient, provider: FakeProvider, **claims: Any) -> str:
    url = start(client)
    state = parse_qs(urlsplit(url).query)["state"][0]
    return callback(client, f"code={provider.authorize(url, **claims)}&state={state}")


def test_login_page_offers_the_provider(client: TestClient):
    """FR-020: GET /api/auth/session names the button; the local form stays (FR-017)."""
    assert client.get("/api/auth/session").json() == {
        "auth_enabled": True,
        "username": None,
        "kind": None,
        "oidc_label": "Sign in with Keycloak",
    }


def test_no_button_without_oidc(make_oidc_client):
    """FR-020: without OIDC_ISSUER_URL, there is no button and no OIDC endpoint."""
    client = make_oidc_client(oidc_issuer_url=None)
    assert client.get("/api/auth/session").json()["oidc_label"] is None
    assert client.get("/api/auth/oidc/login", follow_redirects=False).status_code == 404
    assert client.get("/api/auth/oidc/callback", follow_redirects=False).status_code == 404


def test_login_redirects_with_pkce_state_and_nonce(client: TestClient):
    """FR-020: authorization code flow with PKCE (S256), state and nonce; the redirect URI
    comes from PUBLIC_URL, not from the Host header."""
    response = client.get(
        "/api/auth/oidc/login?redirect=/", headers={"host": "evil.example"}, follow_redirects=False
    )
    url = response.headers["location"]
    query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    assert url.startswith(f"{ISSUER}/auth?")
    assert query["redirect_uri"] == f"{PUBLIC_URL}/api/auth/oidc/callback"
    assert query["code_challenge_method"] == "S256"
    assert len(query["state"]) >= 32 and len(query["nonce"]) >= 32
    assert query["scope"] == "openid profile email"
    cookie = response.headers["set-cookie"].lower()
    assert cookie.startswith(f"{FLOW_COOKIE}=")
    for attribute in ("httponly", "samesite=lax", "secure", "path=/api/auth/oidc", "max-age=600"):
        assert attribute in cookie


def test_successful_sign_in(client: TestClient, provider: FakeProvider):
    """FR-020: after the provider, I am logged in as an OIDC user on the requested page, and
    the browser holds only the app's session cookie."""
    assert sign_in(client, provider) == "/configurations/abc"
    assert client.get("/api/auth/session").json() == {
        "auth_enabled": True,
        "username": "alice",
        "kind": "oidc",
        "oidc_label": "Sign in with Keycloak",
    }
    assert client.get("/api/configurations").status_code == 200
    assert set(client.cookies.keys()) == {COOKIE_NAME}


def test_provider_tokens_are_not_stored_or_logged(client: TestClient, provider, tmp_path, caplog):
    """FR-020: provider tokens are validated and dropped."""
    caplog.set_level(logging.DEBUG)
    sign_in(client, provider)
    stored = (tmp_path / "db.json").read_text()
    assert "at-" not in stored and "eyJ" not in stored
    assert "eyJ" not in caplog.text and CLIENT_SECRET not in caplog.text


def test_oidc_users_have_no_user_record(client: TestClient, provider: FakeProvider):
    """FR-020: OIDC users do not appear in the user list but can manage local users."""
    sign_in(client, provider)
    assert client.get("/api/users").json() == []
    response = client.post("/api/users", json={"username": "bob", "password": "bob-password-123"})
    assert response.status_code == 201


def test_username_claim_falls_back_to_email_then_subject(make_oidc_client, provider):
    """FR-020: display name from OIDC_USERNAME_CLAIM, then email, then sub."""
    client = make_oidc_client(oidc_username_claim="nickname")
    sign_in(client, provider, email="a@example.com")
    assert client.get("/api/auth/session").json()["username"] == "a@example.com"
    client.cookies.clear()
    sign_in(client, provider, preferred_username=None)
    assert client.get("/api/auth/session").json()["username"] == "user-123"


@pytest.mark.parametrize(
    ("claims", "allowed"),
    [
        ({"groups": ["dev", "ops"]}, True),
        ({"groups": ["dev"]}, False),
        ({"groups": "ops"}, True),
        ({}, False),
    ],
)
def test_allowed_groups(make_oidc_client, provider, claims: dict, allowed: bool):
    """FR-020: with OIDC_ALLOWED_GROUPS, only members of an allowed group get a session."""
    client = make_oidc_client(oidc_allowed_groups="ops, admins")
    location = sign_in(client, provider, **claims)
    if allowed:
        assert location == "/configurations/abc"
        assert client.get("/api/configurations").status_code == 200
    else:
        assert location == "/login?error=oidc_denied"
        assert COOKIE_NAME not in client.cookies
        assert client.get("/api/configurations").status_code == 401


def test_groups_from_a_dotted_claim(make_oidc_client, provider):
    """FR-020: OIDC_GROUPS_CLAIM may be a dotted path (Keycloak realm roles)."""
    client = make_oidc_client(oidc_allowed_groups="ops", oidc_groups_claim="realm_access.roles")
    assert sign_in(client, provider, realm_access={"roles": ["ops"]}) == "/configurations/abc"


def test_groups_from_userinfo(make_oidc_client, provider):
    """FR-020: without the groups claim in the ID token, the UserInfo endpoint is asked."""
    provider.userinfo = {"sub": "user-123", "groups": ["ops"]}
    client = make_oidc_client(oidc_allowed_groups="ops")
    assert sign_in(client, provider) == "/configurations/abc"
    assert "GET /realms/test/userinfo" in provider.requests


def test_userinfo_for_another_subject_is_rejected(make_oidc_client, provider):
    """FR-020: UserInfo must describe the same person as the ID token."""
    provider.userinfo = {"sub": "someone-else", "groups": ["ops"]}
    client = make_oidc_client(oidc_allowed_groups="ops")
    assert sign_in(client, provider) == "/login?error=oidc_failed"


def test_wrong_state_is_rejected(client: TestClient, provider: FakeProvider):
    """FR-020: a callback with another state creates no session (login CSRF)."""
    url = start(client)
    code = provider.authorize(url)
    assert callback(client, f"code={code}&state=forged") == "/login?error=oidc_failed"
    assert COOKIE_NAME not in client.cookies


def test_callback_without_flow_cookie_is_rejected(client: TestClient, provider: FakeProvider):
    """FR-020: a callback for a sign-in not started in this browser creates no session."""
    url = start(client)
    state = parse_qs(urlsplit(url).query)["state"][0]
    code = provider.authorize(url)
    client.cookies.clear()
    assert callback(client, f"code={code}&state={state}") == "/login?error=oidc_failed"
    assert COOKIE_NAME not in client.cookies


@pytest.mark.parametrize(
    "broken",
    [
        {"sign_with": "other-key"},
        {"token_claims": {"iss": "https://evil.example"}},
        {"token_claims": {"aud": "another-client"}},
        {"token_claims": {"aud": [CLIENT_ID, "another"], "azp": "another"}},
        {"token_claims": {"nonce": "replayed"}},
        {"token_claims": {"exp": 1_000_000_000, "iat": 999_999_000}},
        {"token_claims": {"sub": None}},
        {"header": {"kid": "unknown-key"}},
        {"header": {"alg": "HS256"}},
    ],
)
def test_invalid_id_tokens_are_rejected(client: TestClient, provider: FakeProvider, broken):
    """FR-020: wrong signature, issuer, audience, azp, nonce, expired, no subject, unknown
    key or a symmetric algorithm: no session."""
    if broken.get("sign_with"):
        provider.sign_with = new_key()
    provider.token_claims = broken.get("token_claims", {})
    provider.header = broken.get("header", {})
    if provider.header.get("alg") == "HS256":
        # pyjwt cannot sign HS256 with an RSA key; forge the header of a valid token instead.
        import base64
        import json

        original = provider.id_token

        def forged(grant):
            token = original(grant)
            header = base64.urlsafe_b64encode(json.dumps({"alg": "HS256"}).encode()).rstrip(b"=")
            return header.decode() + token[token.index(".") :]

        provider.header = {}
        provider.id_token = forged  # type: ignore[method-assign]
    assert sign_in(client, provider) == "/login?error=oidc_failed"
    assert client.get("/api/configurations").status_code == 401


def test_code_can_be_used_only_once(client: TestClient, provider: FakeProvider):
    """FR-020: replaying a callback does not create a second session."""
    url = start(client)
    state = parse_qs(urlsplit(url).query)["state"][0]
    code = provider.authorize(url)
    assert callback(client, f"code={code}&state={state}") == "/configurations/abc"
    client.cookies.clear()
    client.get("/api/auth/oidc/login", follow_redirects=False)  # a fresh flow cookie
    assert callback(client, f"code={code}&state={state}") == "/login?error=oidc_failed"


def test_cancelled_at_the_provider(client: TestClient):
    """FR-020: error=access_denied from the provider means cancelled."""
    start(client)
    assert callback(client, "error=access_denied") == "/login?error=oidc_cancelled"
    assert callback(client, "error=server_error") == "/login?error=oidc_failed"


def test_return_path_stays_in_the_app(client: TestClient, provider: FakeProvider):
    """FR-020: the return path is checked like FR-017 (no open redirect)."""
    for redirect in ("https://evil.example", "//evil.example", "/api/users", "/login?x=1"):
        url = start(client, redirect=redirect)
        state = parse_qs(urlsplit(url).query)["state"][0]
        assert callback(client, f"code={provider.authorize(url)}&state={state}") == "/"


def test_unreachable_provider(client: TestClient, provider: FakeProvider):
    """FR-020: with the provider unreachable, the login page shows the failure and the
    local login still works."""
    provider.reachable = False
    response = client.get("/api/auth/oidc/login", follow_redirects=False)
    assert response.headers["location"] == "/login?error=oidc_failed"
    login(client, "alice", ALICE_PASSWORD)


def test_issuer_mismatch_in_discovery(client: TestClient, provider: FakeProvider):
    """FR-020: the discovery document must name exactly the configured issuer."""
    provider.issuer = ISSUER + "/"
    assert client.get("/api/auth/oidc/login", follow_redirects=False).headers["location"] == (
        "/login?error=oidc_failed"
    )


def test_session_ends_when_oidc_is_switched_off(make_oidc_client, provider):
    """FR-020: after a restart without OIDC, an OIDC session gets HTTP 401."""
    first = make_oidc_client()
    sign_in(first, provider)
    restarted = make_oidc_client(oidc_issuer_url=None)
    restarted.cookies.set(COOKIE_NAME, first.cookies[COOKIE_NAME])
    assert restarted.get("/api/configurations").status_code == 401


def test_session_ends_when_groups_are_no_longer_allowed(make_oidc_client, provider):
    """FR-020: after a restart with other allowed groups, an OIDC session gets HTTP 401."""
    first = make_oidc_client(oidc_allowed_groups="ops")
    sign_in(first, provider, groups=["ops"])
    token = first.cookies[COOKIE_NAME]
    same = make_oidc_client(oidc_allowed_groups="ops,dev")
    same.cookies.set(COOKIE_NAME, token)
    assert same.get("/api/configurations").status_code == 200
    changed = make_oidc_client(oidc_allowed_groups="dev")
    changed.cookies.set(COOKIE_NAME, token)
    assert changed.get("/api/configurations").status_code == 401


def test_logout_signs_out_at_the_provider(client: TestClient, provider: FakeProvider):
    """FR-020: logging out of an OIDC session returns the provider's end-session URL."""
    sign_in(client, provider)
    response = client.post("/api/auth/logout")
    url = response.json()["end_session_url"]
    query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    assert url.startswith(f"{ISSUER}/logout?")
    assert query == {"client_id": CLIENT_ID, "post_logout_redirect_uri": f"{PUBLIC_URL}/login"}
    assert client.get("/api/configurations").status_code == 401


def test_logout_without_end_session_endpoint(client: TestClient, provider: FakeProvider):
    """FR-020: without end_session_endpoint, only the app session ends."""
    provider.end_session = False
    sign_in(client, provider)
    assert client.post("/api/auth/logout").json() == {"end_session_url": None}


def test_local_and_oidc_user_with_the_same_name(client: TestClient, provider: FakeProvider):
    """FR-020: deleting the local `bob` does not end the session of the OIDC user `bob`, and
    the OIDC `alice` may delete the local `alice`."""
    login(client, "alice", ALICE_PASSWORD)
    client.post("/api/users", json={"username": "bob", "password": "bob-password-123"})
    oidc_bob = TestClient(client.app, base_url=BASE_URL)
    sign_in(oidc_bob, provider, preferred_username="bob")
    assert client.delete("/api/users/bob").status_code == 204
    assert oidc_bob.get("/api/configurations").status_code == 200
    oidc_alice = TestClient(client.app, base_url=BASE_URL)
    sign_in(oidc_alice, provider, preferred_username="alice")
    assert oidc_alice.delete("/api/users/alice").status_code == 204


def test_oidc_sessions_expire_like_local_ones(client: TestClient, provider, clock: Clock):
    """FR-020: OIDC sessions have the same lifetimes as FR-017."""
    sign_in(client, provider)
    clock.advance(hours=12, minutes=1)
    assert client.get("/api/configurations").status_code == 401


def test_jwks_is_reloaded_after_key_rotation(client: TestClient, provider, monkeypatch):
    """FR-020: an unknown key ID reloads the JWKS, but at most once per minute (protection
    against requests with made-up key IDs)."""
    import app.auth.oidc as oidc

    offset = [0.0]
    real = oidc.time.monotonic
    monkeypatch.setattr(oidc.time, "monotonic", lambda: real() + offset[0])
    sign_in(client, provider)
    provider.key, provider.kid = new_key(), "key-2"
    client.cookies.clear()
    assert sign_in(client, provider) == "/login?error=oidc_failed"
    assert provider.requests.count("GET /realms/test/jwks") == 1
    offset[0] = 61
    assert sign_in(client, provider) == "/configurations/abc"
    assert provider.requests.count("GET /realms/test/jwks") == 2


@pytest.mark.parametrize("missing", ["oidc_client_id", "oidc_client_secret", "public_url"])
def test_incomplete_oidc_settings_stop_startup(missing: str):
    """FR-020: OIDC_ISSUER_URL without client ID, secret or PUBLIC_URL is a startup error."""
    values = {
        "oidc_issuer_url": ISSUER,
        "oidc_client_id": CLIENT_ID,
        "oidc_client_secret": CLIENT_SECRET,
        "public_url": PUBLIC_URL,
        missing: None,
    }
    with pytest.raises(ValidationError, match=missing.upper()):
        Settings(**values)


@pytest.mark.parametrize("url", ["ftp://idp", "idp.example.com", "https://idp?x=1"])
def test_invalid_issuer_url(url: str):
    """FR-020: the issuer must be an http(s) URL."""
    with pytest.raises(ValidationError):
        Settings(
            oidc_issuer_url=url, oidc_client_id="c", oidc_client_secret="s", public_url="https://a"
        )


def test_oidc_ignored_without_authentication(make_oidc_client, caplog):
    """FR-020: with AUTH_ENABLED=false the OIDC settings are ignored, with a warning."""
    caplog.set_level(logging.WARNING)
    client = make_oidc_client(auth_enabled=False)
    assert "OIDC_* settings ignored" in caplog.text
    assert client.get("/api/auth/session").json()["oidc_label"] is None


def test_plain_http_issuer_warns(make_oidc_client, caplog):
    """R-13: an http:// issuer works but logs a warning."""
    caplog.set_level(logging.WARNING)
    make_oidc_client(oidc_issuer_url="http://dex.local:5556/dex")
    assert "R-13" in caplog.text
