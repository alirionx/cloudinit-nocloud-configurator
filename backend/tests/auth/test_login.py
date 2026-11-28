"""Login, logout and sessions (FR-017)."""

import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.auth.service import COOKIE_NAME
from tests.auth.conftest import ALICE_PASSWORD, Clock, login

PROTECTED = [
    ("GET", "/api/configurations"),
    ("POST", "/api/configurations"),
    ("GET", "/api/configurations/00000000-0000-0000-0000-000000000000"),
    ("GET", "/api/configurations/00000000-0000-0000-0000-000000000000/image?format=iso"),
    ("POST", "/api/preview"),
    ("GET", "/api/defaults"),
    ("POST", "/api/parse"),
    ("GET", "/api/users"),
    ("POST", "/api/users"),
]


@pytest.mark.parametrize(("method", "path"), PROTECTED)
def test_api_requires_a_session(client: TestClient, method: str, path: str):
    """FR-017: without a session, the API answers HTTP 401."""
    response = client.request(method, path)
    assert response.status_code == 401
    assert response.json() == {"detail": "Not authenticated."}


def test_api_rejects_an_unknown_session(client: TestClient):
    """FR-017: a made-up cookie value does not grant access."""
    client.cookies.set(COOKIE_NAME, "made-up-token")
    assert client.get("/api/configurations").status_code == 401


@pytest.mark.parametrize("path", ["/healthz", "/docs", "/openapi.json", "/api/auth/session"])
def test_public_endpoints_need_no_session(client: TestClient, path: str):
    """FR-017: health, API docs and the session state stay public."""
    assert client.get(path).status_code == 200


def test_readyz_needs_no_session(client: TestClient):
    """FR-017: /readyz answers without a session (503 here only lacks image tools)."""
    assert client.get("/readyz").status_code in (200, 503)
    assert client.get("/readyz").json()["checks"]["datastore"] == "ok"


def test_frontend_is_public(make_client, tmp_path: Path):
    """FR-017: the start page loads without a session, so it can show the login page."""
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text('<div id="app"></div>')
    client = make_client(static_dir=static)
    assert '<div id="app">' in client.get("/").text
    assert '<div id="app">' in client.get("/configurations/some-id").text


def test_login_sets_a_secure_session_cookie(client: TestClient):
    """FR-017: HTTP 204 and a cookie with HttpOnly, SameSite=Strict, Secure, Max-Age."""
    response = client.post(
        "/api/auth/login", json={"username": "alice", "password": ALICE_PASSWORD}
    )
    assert response.status_code == 204
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{COOKIE_NAME}=")
    attributes = {part.strip().split("=")[0].lower() for part in cookie.split(";")[1:]}
    assert {"httponly", "secure", "max-age", "path", "samesite"} <= attributes
    assert "samesite=strict" in cookie.lower()
    assert f"max-age={168 * 3600}" in cookie.lower()
    assert client.get("/api/configurations").status_code == 200


def test_cookie_without_secure_flag_when_disabled(make_client):
    """FR-017, section 8.6: AUTH_COOKIE_SECURE=false omits the Secure attribute."""
    client = make_client(auth_cookie_secure=False)
    response = client.post(
        "/api/auth/login", json={"username": "alice", "password": ALICE_PASSWORD}
    )
    assert response.status_code == 204
    assert "secure" not in response.headers["set-cookie"].lower()


def test_session_endpoint_reports_the_user(client: TestClient):
    """FR-017: GET /api/auth/session tells the frontend whether a user is logged in."""
    expected = {"auth_enabled": True, "username": None, "kind": None, "oidc_label": None}
    assert client.get("/api/auth/session").json() == expected
    login(client, "alice", ALICE_PASSWORD)
    expected.update(username="alice", kind="local")
    assert client.get("/api/auth/session").json() == expected


@pytest.mark.parametrize("username", ["ALICE", " Alice "])
def test_username_is_case_insensitive(client: TestClient, username: str):
    """FR-017: usernames are compared case-insensitively."""
    login(client, username, ALICE_PASSWORD)
    assert client.get("/api/auth/session").json()["username"] == "alice"


def test_wrong_password_and_unknown_user_look_the_same(alice: TestClient):
    """FR-017: same status and message for an unknown user and a wrong password."""
    alice.cookies.clear()
    wrong = alice.post("/api/auth/login", json={"username": "alice", "password": "x" * 12})
    unknown = alice.post("/api/auth/login", json={"username": "nobody", "password": "x" * 12})
    invalid = alice.post("/api/auth/login", json={"username": "not valid!", "password": "x"})
    for response in (wrong, unknown, invalid):
        assert response.status_code == 401
        assert response.json() == {"detail": "Invalid username or password."}
        assert "set-cookie" not in response.headers


def test_unknown_user_is_verified_against_a_dummy_hash(alice: TestClient, monkeypatch):
    """FR-017: the response time does not reveal whether a user exists: a hash is
    verified for unknown users too."""
    import app.auth.service as service

    calls: list[str] = []
    real = service.verify_password

    async def spy(password: str, password_hash: str) -> bool:
        calls.append(password_hash)
        return await real(password, password_hash)

    monkeypatch.setattr(service, "verify_password", spy)
    alice.post("/api/auth/login", json={"username": "nobody", "password": "x" * 12})
    assert calls == [service.DUMMY_HASH]


def test_logout_invalidates_the_cookie(alice: TestClient):
    """FR-017: after logout, the old cookie value no longer grants access. A local session
    has no end-session URL (v0.27, FR-020)."""
    token = alice.cookies[COOKIE_NAME]
    response = alice.post("/api/auth/logout")
    assert response.status_code == 200
    assert response.json() == {"end_session_url": None}
    assert COOKIE_NAME not in alice.cookies
    alice.cookies.set(COOKIE_NAME, token)
    assert alice.get("/api/configurations").status_code == 401


def test_logout_without_session_succeeds(client: TestClient):
    """FR-017: logging out twice is harmless."""
    assert client.post("/api/auth/logout").status_code == 200


def test_session_expires_after_idle_timeout(alice: TestClient, clock: Clock):
    """FR-017: a session without requests for longer than the idle timeout expires."""
    clock.advance(hours=11)
    assert alice.get("/api/configurations").status_code == 200
    # The last request counts as activity: another 11 hours later it is still valid.
    clock.advance(hours=11)
    assert alice.get("/api/configurations").status_code == 200
    clock.advance(hours=12, minutes=1)
    assert alice.get("/api/configurations").status_code == 401


def test_activity_is_written_at_most_every_five_minutes(alice: TestClient, clock: Clock):
    """FR-017: requests within 5 minutes do not write the session again."""
    sessions = alice.app.state.datastore.sessions
    import anyio

    def modified() -> object:
        return anyio.run(sessions.list)[0].modified_at

    before = modified()
    clock.advance(minutes=4)
    alice.get("/api/configurations")
    assert modified() == before
    clock.advance(minutes=2)
    alice.get("/api/configurations")
    assert modified() > before


def test_session_expires_after_maximum_lifetime(alice: TestClient, clock: Clock):
    """FR-017: a session expires at the latest after the maximum lifetime, even if used."""
    for _ in range(16):
        clock.advance(hours=10)
        assert alice.get("/api/configurations").status_code == 200
    clock.advance(hours=9)
    assert alice.get("/api/configurations").status_code == 401


def test_expired_sessions_are_removed_on_login(alice: TestClient, clock: Clock):
    """FR-017: expired sessions are deleted from the datastore on the next login."""
    import anyio

    sessions = alice.app.state.datastore.sessions
    clock.advance(hours=13)
    alice.cookies.clear()
    login(alice, "alice", ALICE_PASSWORD)
    assert len(anyio.run(sessions.list)) == 1


def test_session_token_is_not_stored(alice: TestClient, tmp_path: Path):
    """FR-017: the datastore holds only a hash of the session token."""
    token = alice.cookies[COOKIE_NAME]
    assert token not in (tmp_path / "db.json").read_text()


def test_passwords_and_tokens_are_not_logged(client: TestClient, caplog):
    """FR-017, NFR-007: logins are logged with username and result, never secrets."""
    caplog.set_level(logging.DEBUG)
    client.post("/api/auth/login", json={"username": "alice", "password": "wrong-pass-123"})
    login(client, "alice", ALICE_PASSWORD)
    assert "Login failed for user 'alice'" in caplog.text
    assert "Login succeeded for user 'alice'" in caplog.text
    for secret in ("wrong-pass-123", ALICE_PASSWORD, client.cookies[COOKIE_NAME]):
        assert secret not in caplog.text


def test_sessions_work_across_app_instances(make_client):
    """FR-017, DS-009: sessions live in the datastore, so another app instance (replica)
    on the same datastore accepts them."""
    first = make_client()
    login(first, "alice", ALICE_PASSWORD)
    second = make_client()
    second.cookies.set(COOKIE_NAME, first.cookies[COOKIE_NAME])
    assert second.get("/api/auth/session").json()["username"] == "alice"
