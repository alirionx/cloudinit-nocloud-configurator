"""Fixtures for the authentication tests (FR-017 to FR-019)."""

from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.settings import Settings

INITIAL_PASSWORD = "initial-password-1"
ALICE_PASSWORD = "alice-password-1"
BOB_PASSWORD = "bob-password-123"

# TestClient talks to http://testserver; Secure cookies would not be sent back over it.
BASE_URL = "https://testserver"


@pytest.fixture
def make_settings(tmp_path: Path) -> Callable[..., Settings]:
    def make(**overrides: object) -> Settings:
        values: dict[str, object] = {
            "tinydb_path": tmp_path / "db.json",
            "auth_enabled": True,
            "auth_initial_username": "alice",
            "auth_initial_password": ALICE_PASSWORD,
        }
        values.update(overrides)
        return Settings(**values)  # type: ignore[arg-type]

    return make


@pytest.fixture
def make_client(make_settings: Callable[..., Settings]) -> Iterator[Callable[..., TestClient]]:
    """Clients on the same database file; each one is a separate app start."""
    clients: list[TestClient] = []

    def make(**overrides: object) -> TestClient:
        client = TestClient(create_app(make_settings(**overrides)), base_url=BASE_URL)
        client.__enter__()
        clients.append(client)
        return client

    yield make
    for client in reversed(clients):
        client.__exit__(None, None, None)


@pytest.fixture
def client(make_client: Callable[..., TestClient]) -> TestClient:
    """Not logged in; the initial user `alice` is created on her first login."""
    return make_client()


def login(client: TestClient, username: str, password: str) -> None:
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 204, response.text


@pytest.fixture
def alice(client: TestClient) -> TestClient:
    """`client`, logged in as the initial user `alice`."""
    login(client, "alice", ALICE_PASSWORD)
    return client


@pytest.fixture
def bob(alice: TestClient) -> TestClient:
    """A second client of the same app, logged in as `bob` (created by alice)."""
    response = alice.post("/api/users", json={"username": "bob", "password": BOB_PASSWORD})
    assert response.status_code == 201, response.text
    other = TestClient(alice.app, base_url=BASE_URL)
    login(other, "bob", BOB_PASSWORD)
    return other


class Clock:
    """Moves the session clock (app.auth.sessions.utc_now) forward."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.offset = timedelta()
        import app.auth.sessions as sessions
        import app.repository.base as base
        import app.repository.tinydb_repository as tinydb

        real = base.utc_now

        def now() -> datetime:
            return real() + self.offset

        for module in (sessions, tinydb):
            monkeypatch.setattr(module, "utc_now", now)

    def advance(self, **delta: float) -> None:
        self.offset += timedelta(**delta)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    return Clock(monkeypatch)
