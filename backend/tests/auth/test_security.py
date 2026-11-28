"""Password hashing (NFR-018) and the login limit (NFR-019)."""

import pytest
from fastapi.testclient import TestClient

import app.auth.limiter as limiter_module
from app.auth.limiter import LoginLimiter
from app.auth.passwords import hash_password_sync, verify_password_sync
from tests.auth.conftest import ALICE_PASSWORD, login


def test_hash_is_salted_scrypt():
    """NFR-018: salted scrypt with N=2^15, r=8, p=1; the same password gives different
    hashes."""
    first = hash_password_sync("correct horse battery")
    second = hash_password_sync("correct horse battery")
    assert first.startswith("$scrypt$ln=15,r=8,p=1$")
    assert first != second
    assert "correct horse" not in first


def test_hash_verifies_only_the_right_password():
    """NFR-018: verification succeeds for the right password only."""
    password_hash = hash_password_sync("correct horse battery")
    assert verify_password_sync("correct horse battery", password_hash)
    assert not verify_password_sync("correct horse batterY", password_hash)
    assert not verify_password_sync("", password_hash)


@pytest.mark.parametrize(
    "password_hash", ["", "plain", "$6$salt$hash", "$scrypt$ln=99,r=8,p=1$x$y", "$scrypt$"]
)
def test_malformed_hash_never_verifies(password_hash: str):
    """NFR-018: an unknown or broken hash format is rejected, not an error."""
    assert not verify_password_sync("anything", password_hash)


def test_stored_user_holds_only_the_hash(alice: TestClient, tmp_path):
    """NFR-018: the datastore contains the scrypt hash, not the password."""
    content = (tmp_path / "db.json").read_text()
    assert "$scrypt$" in content
    assert ALICE_PASSWORD not in content


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_limiter_locks_after_five_failures():
    """NFR-019: after 5 failures within 5 minutes, the username is locked for 5 minutes."""
    clock = FakeClock()
    limiter = LoginLimiter(clock)
    for _ in range(4):
        limiter.failed("alice")
    assert limiter.retry_after("alice") == 0
    limiter.failed("alice")
    assert limiter.retry_after("alice") == 300
    assert limiter.retry_after("bob") == 0
    clock.now += 299
    assert limiter.retry_after("alice") == 1
    clock.now += 1
    assert limiter.retry_after("alice") == 0


def test_limiter_counts_only_failures_within_the_window():
    """NFR-019: failures older than 5 minutes do not count."""
    clock = FakeClock()
    limiter = LoginLimiter(clock)
    for _ in range(4):
        limiter.failed("alice")
    clock.now += 301
    limiter.failed("alice")
    assert limiter.retry_after("alice") == 0


def test_limiter_success_resets_failures():
    """NFR-019: a successful login resets the count."""
    limiter = LoginLimiter(FakeClock())
    for _ in range(4):
        limiter.failed("alice")
    limiter.succeeded("alice")
    limiter.failed("alice")
    assert limiter.retry_after("alice") == 0


def test_limiter_memory_is_bounded(monkeypatch):
    """NFR-019: attempts with many usernames do not grow the bookkeeping without bound."""
    monkeypatch.setattr(limiter_module, "MAX_ENTRIES", 100)
    limiter = LoginLimiter(FakeClock())
    for i in range(1000):
        limiter.failed(f"user{i}")
    assert len(limiter._entries) <= 100


def test_locked_username_is_rejected_even_with_correct_password(client: TestClient):
    """NFR-019: HTTP 429 with Retry-After, also for the correct password."""
    login(client, "alice", ALICE_PASSWORD)
    client.cookies.clear()
    for _ in range(5):
        response = client.post("/api/auth/login", json={"username": "alice", "password": "x" * 12})
        assert response.status_code == 401
    response = client.post(
        "/api/auth/login", json={"username": "ALICE", "password": ALICE_PASSWORD}
    )
    assert response.status_code == 429
    assert response.headers["retry-after"] == "300"
    # Other users are not affected.
    response = client.post("/api/auth/login", json={"username": "bob", "password": "x" * 12})
    assert response.status_code == 401


def test_lock_expires(client: TestClient):
    """NFR-019: after the lock time, the correct password works again."""
    clock = FakeClock()
    client.app.state.auth.limiter = LoginLimiter(clock)
    for _ in range(5):
        client.post("/api/auth/login", json={"username": "alice", "password": "x" * 12})
    clock.now += 300
    login(client, "alice", ALICE_PASSWORD)
