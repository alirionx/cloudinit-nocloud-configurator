"""Initial user and switching authentication off (FR-019)."""

import logging

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.settings import Settings
from tests.auth.conftest import ALICE_PASSWORD, BOB_PASSWORD, login

NO_USERS = "No users exist. Set AUTH_INITIAL_PASSWORD to create the first user."


def test_initial_user_is_created_on_first_login(client: TestClient):
    """FR-019: with no users, logging in as the initial user creates it."""
    login(client, "alice", ALICE_PASSWORD)
    assert [user["username"] for user in client.get("/api/users").json()] == ["alice"]


def test_initial_user_defaults_to_admin(make_client, monkeypatch):
    """FR-019, section 8.6: AUTH_INITIAL_USERNAME defaults to `admin`."""
    monkeypatch.delenv("AUTH_INITIAL_USERNAME", raising=False)
    assert Settings().auth_initial_username == "admin"


def test_initial_password_does_not_overwrite_a_changed_password(make_client):
    """FR-019: the variables only apply while no user exists; a restart with the old
    initial password does not reset a changed password."""
    first = make_client()
    login(first, "alice", ALICE_PASSWORD)
    assert first.put("/api/users/alice/password", json={"password": "changed-pass-1"}).status_code
    restarted = make_client()
    response = restarted.post(
        "/api/auth/login", json={"username": "alice", "password": ALICE_PASSWORD}
    )
    assert response.status_code == 401
    login(restarted, "alice", "changed-pass-1")


def test_initial_user_is_not_created_while_other_users_exist(make_client):
    """FR-019: the initial user is only created while no user exists at all."""
    first = make_client()
    login(first, "alice", ALICE_PASSWORD)
    first.post("/api/users", json={"username": "bob", "password": BOB_PASSWORD})
    # Another deployment setting: the initial user would now be `carol`.
    other = make_client(auth_initial_username="carol", auth_initial_password=ALICE_PASSWORD)
    response = other.post("/api/auth/login", json={"username": "carol", "password": ALICE_PASSWORD})
    assert response.status_code == 401
    login(other, "bob", BOB_PASSWORD)
    assert [user["username"] for user in other.get("/api/users").json()] == ["alice", "bob"]


def test_initial_user_needs_the_initial_password(client: TestClient):
    """FR-019: a wrong password for the initial user fails like any other login."""
    response = client.post("/api/auth/login", json={"username": "alice", "password": "x" * 12})
    assert response.status_code == 401
    login(client, "alice", ALICE_PASSWORD)


def test_no_users_and_no_initial_password(make_client, caplog):
    """FR-019: without users and AUTH_INITIAL_PASSWORD, nobody can log in; the login
    and a startup warning say how to fix it."""
    caplog.set_level(logging.WARNING)
    client = make_client(auth_initial_password=None)
    assert "AUTH_INITIAL_PASSWORD is not set" in caplog.text
    response = client.post("/api/auth/login", json={"username": "alice", "password": "x" * 12})
    assert response.status_code == 401
    assert response.json() == {"detail": NO_USERS}


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("AUTH_INITIAL_PASSWORD", "short"),
        ("AUTH_INITIAL_PASSWORD", "x" * 1025),
        ("AUTH_INITIAL_USERNAME", "not valid"),
        ("AUTH_SESSION_IDLE_HOURS", "0"),
        ("AUTH_SESSION_MAX_HOURS", "0"),
        ("AUTH_ENABLED", "maybe"),
    ],
)
def test_invalid_auth_settings_are_rejected(monkeypatch, name: str, value: str):
    """FR-019, DS-004: invalid authentication settings abort startup."""
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        Settings()


def test_short_initial_password_stops_startup_naming_the_variable(monkeypatch, capsys):
    """FR-019: the error names the variable but not the value (NFR-007)."""
    from app.__main__ import load_settings

    monkeypatch.setenv("AUTH_INITIAL_PASSWORD", "short-s3cr")
    with pytest.raises(SystemExit):
        load_settings()
    err = capsys.readouterr().err
    assert "AUTH_INITIAL_PASSWORD" in err
    assert "12" in err
    assert "short-s3cr" not in err


def test_authentication_can_be_disabled(make_client, caplog):
    """FR-019: with AUTH_ENABLED=false, the API is open, the session endpoint says so,
    login and user management do not exist, and a warning is logged."""
    caplog.set_level(logging.WARNING)
    client = make_client(auth_enabled=False)
    assert "Authentication disabled" in caplog.text
    assert client.get("/api/configurations").status_code == 200
    assert client.get("/api/auth/session").json() == {
        "auth_enabled": False,
        "username": None,
        "kind": None,
        "oidc_label": None,
    }
    login_response = client.post(
        "/api/auth/login", json={"username": "alice", "password": ALICE_PASSWORD}
    )
    assert login_response.status_code == 404
    assert client.get("/api/users").status_code == 404
    assert client.post("/api/auth/logout").status_code == 200


def test_authentication_is_enabled_by_default(monkeypatch):
    """FR-019: AUTH_ENABLED defaults to true, the secure cookie too (section 8.6)."""
    for name in ("AUTH_ENABLED", "AUTH_COOKIE_SECURE"):
        monkeypatch.delenv(name, raising=False)
    settings = Settings()
    assert settings.auth_enabled is True
    assert settings.auth_cookie_secure is True
    assert (settings.auth_session_idle_hours, settings.auth_session_max_hours) == (12, 168)
