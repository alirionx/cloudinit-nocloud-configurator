"""User management (FR-018)."""

import pytest
from fastapi.testclient import TestClient

from tests.auth.conftest import ALICE_PASSWORD, BASE_URL, BOB_PASSWORD, login


def test_added_user_is_listed_and_can_log_in(alice: TestClient):
    """FR-018: a new user appears in the list and can log in."""
    response = alice.post("/api/users", json={"username": "bob", "password": BOB_PASSWORD})
    assert response.status_code == 201
    assert response.json()["username"] == "bob"
    assert [user["username"] for user in alice.get("/api/users").json()] == ["alice", "bob"]
    other = TestClient(alice.app, base_url=BASE_URL)
    login(other, "bob", BOB_PASSWORD)


def test_username_is_stored_in_lowercase(alice: TestClient):
    """FR-018: input is converted to lowercase."""
    response = alice.post("/api/users", json={"username": " Carol.X ", "password": BOB_PASSWORD})
    assert response.json()["username"] == "carol.x"


@pytest.mark.parametrize("username", ["bob", "BOB"])
def test_existing_username_is_a_conflict(alice: TestClient, username: str):
    """FR-018: an existing username returns HTTP 409."""
    alice.post("/api/users", json={"username": "bob", "password": BOB_PASSWORD})
    response = alice.post("/api/users", json={"username": username, "password": BOB_PASSWORD})
    assert response.status_code == 409
    assert response.json() == {"detail": "User already exists."}


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"username": "", "password": BOB_PASSWORD}, "username"),
        ({"username": "-bob", "password": BOB_PASSWORD}, "username"),
        ({"username": "bob smith", "password": BOB_PASSWORD}, "username"),
        ({"username": "b" * 65, "password": BOB_PASSWORD}, "username"),
        ({"username": "bob", "password": "short-pass1"}, "password"),
        ({"username": "bob", "password": "x" * 1025}, "password"),
    ],
)
def test_invalid_user_is_rejected_with_field_error(alice: TestClient, body: dict, field: str):
    """FR-018: invalid usernames or passwords return HTTP 422 with a field error;
    the submitted password is not echoed (NFR-007)."""
    response = alice.post("/api/users", json=body)
    assert response.status_code == 422
    assert [error["loc"] for error in response.json()["detail"]] == [["body", field]]
    assert body["password"] not in response.text


def test_password_hashes_are_never_returned(alice: TestClient, bob: TestClient):
    """FR-018, NFR-018: no user endpoint returns a password hash."""
    responses = [
        alice.get("/api/users"),
        alice.post("/api/users", json={"username": "carol", "password": BOB_PASSWORD}),
    ]
    for response in responses:
        assert "scrypt" not in response.text
        assert "password" not in response.text


def test_setting_a_password_ends_the_users_sessions(alice: TestClient, bob: TestClient):
    """FR-018: after a new password, the user's sessions end; only the new one works."""
    response = alice.put("/api/users/bob/password", json={"password": "new-bob-password"})
    assert response.status_code == 204
    assert bob.get("/api/configurations").status_code == 401
    bob.cookies.clear()
    failed = bob.post("/api/auth/login", json={"username": "bob", "password": BOB_PASSWORD})
    assert failed.status_code == 401
    login(bob, "bob", "new-bob-password")


def test_setting_the_own_password_keeps_the_current_session(alice: TestClient):
    """FR-018: the session making the change stays valid; other sessions of the user end."""
    other = TestClient(alice.app, base_url=BASE_URL)
    login(other, "alice", ALICE_PASSWORD)
    response = alice.put("/api/users/ALICE/password", json={"password": "new-alice-password"})
    assert response.status_code == 204
    assert alice.get("/api/configurations").status_code == 200
    assert other.get("/api/configurations").status_code == 401


def test_set_password_validates_the_password(alice: TestClient):
    """FR-018: the password rules also apply when setting a password."""
    response = alice.put("/api/users/alice/password", json={"password": "short"})
    assert response.status_code == 422


def test_deleting_a_user_ends_their_sessions(alice: TestClient, bob: TestClient):
    """FR-018: a deleted user's sessions end and the user can no longer log in."""
    assert alice.delete("/api/users/bob").status_code == 204
    assert bob.get("/api/configurations").status_code == 401
    bob.cookies.clear()
    response = bob.post("/api/auth/login", json={"username": "bob", "password": BOB_PASSWORD})
    assert response.status_code == 401
    assert [user["username"] for user in alice.get("/api/users").json()] == ["alice"]


def test_users_cannot_delete_themselves(alice: TestClient):
    """FR-018: deleting yourself returns HTTP 409 and the user remains."""
    response = alice.delete("/api/users/alice")
    assert response.status_code == 409
    assert response.json() == {"detail": "You cannot delete yourself."}
    assert alice.get("/api/configurations").status_code == 200


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("PUT", "/api/users/nobody/password", {"password": BOB_PASSWORD}),
        ("DELETE", "/api/users/nobody", None),
        ("DELETE", "/api/users/not%20valid", None),
    ],
)
def test_unknown_user_is_not_found(alice: TestClient, method: str, path: str, body):
    """FR-018: unknown users return HTTP 404."""
    response = alice.request(method, path, json=body)
    assert response.status_code == 404
    assert response.json() == {"detail": "User not found."}


def test_all_users_see_all_configurations(alice: TestClient, bob: TestClient):
    """OQ-06 (v0.26): no ownership; every user sees and edits all configurations."""
    created = alice.post("/api/configurations", json={"name": "shared"}).json()
    assert [c["id"] for c in bob.get("/api/configurations").json()] == [created["id"]]
    assert bob.delete(f"/api/configurations/{created['id']}").status_code == 204
