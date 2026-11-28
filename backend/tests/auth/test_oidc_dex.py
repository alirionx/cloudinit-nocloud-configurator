"""Interoperability test of the OpenID Connect sign-in (FR-020) against a real Dex.

Dex runs in a throwaway Docker container (image: DEX_TEST_IMAGE). Without Docker the test is
skipped; set DEX_TEST_REQUIRED=1 (e.g. in CI) to fail instead.
"""

import os
import re
import shutil
import socket
import subprocess
import time
from collections.abc import Iterator
from html import unescape
from pathlib import Path
from urllib.parse import urljoin

import httpx2
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.settings import Settings
from tests.auth.conftest import BASE_URL

DEX_IMAGE = os.environ.get("DEX_TEST_IMAGE", "ghcr.io/dexidp/dex:v2.46.0")
CLIENT_SECRET = "dex-test-secret"
# bcrypt of "password", from the Dex examples.
PASSWORD_HASH = "$2a$10$2b2cU8CPhOTaGrs1HRQuAueS7JTT5ZHsHSzYiFPm1leZck7Mc8T4W"


def _unavailable(reason: str) -> None:
    if os.environ.get("DEX_TEST_REQUIRED") == "1":
        pytest.fail(f"Dex required but unavailable: {reason}")
    pytest.skip(f"Dex unavailable: {reason}")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="module")
def dex(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """A Dex with two static users; yields the issuer URL."""
    docker = shutil.which("docker")
    if docker is None or subprocess.run([docker, "version"], capture_output=True).returncode:
        _unavailable("Docker is not available")
    port = _free_port()
    issuer = f"http://127.0.0.1:{port}/dex"
    config = Path(tmp_path_factory.mktemp("dex")) / "config.yaml"
    config.write_text(
        f"""issuer: {issuer}
storage:
  type: memory
web:
  http: 0.0.0.0:5556
oauth2:
  skipApprovalScreen: true
enablePasswordDB: true
staticClients:
  - id: cloudinit
    name: cloudinit-nocloud-configurator
    secret: {CLIENT_SECRET}
    redirectURIs: ["{BASE_URL}/api/auth/oidc/callback"]
staticPasswords:
  - email: alice@example.com
    username: alice
    preferredUsername: alice
    userID: 1b4c06a2-7c0e-4f55-9c1e-5a1f0d8d1a01
    hash: "{PASSWORD_HASH}"
    groups: [ops]
  - email: carol@example.com
    username: carol
    preferredUsername: carol
    userID: 3d6e28c4-9e20-4b77-9e30-7c3b2fa03c03
    hash: "{PASSWORD_HASH}"
"""
    )
    config.chmod(0o644)
    container = subprocess.run(
        [docker, "run", "-d", "--rm", "-p", f"127.0.0.1:{port}:5556",
         "-v", f"{config}:/etc/dex/config.yaml:ro", DEX_IMAGE,
         "dex", "serve", "/etc/dex/config.yaml"],
        capture_output=True, text=True,
    )  # fmt: skip
    if container.returncode:
        _unavailable(f"could not start {DEX_IMAGE}: {container.stderr.strip()[:200]}")
    container_id = container.stdout.strip()
    try:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            try:
                url = f"{issuer}/.well-known/openid-configuration"
                if httpx2.get(url, timeout=2).status_code == 200:
                    break
            except httpx2.HTTPError:
                pass
            time.sleep(0.5)
        else:
            logs = subprocess.run([docker, "logs", container_id], capture_output=True, text=True)
            pytest.fail(f"Dex did not come up: {logs.stderr[-500:]}")
        yield issuer
    finally:
        subprocess.run([docker, "rm", "-f", container_id], capture_output=True)


def _sign_in_at_dex(start_url: str, username: str) -> str:
    """What the browser does at Dex: follow to the login form, submit it, and return the
    redirect back to the app (callback URL with code and state)."""
    with httpx2.Client(timeout=10) as browser:
        page = browser.get(start_url, follow_redirects=True)
        assert page.status_code == 200, page.text[:300]
        action = re.search(r'<form[^>]*action="([^"]+)"', page.text)
        assert action, "no login form at Dex"
        response = browser.post(
            urljoin(str(page.url), unescape(action.group(1))),
            data={"login": f"{username}@example.com", "password": "password"},
        )
        for _ in range(5):
            location = response.headers.get("location", "")
            if location.startswith(BASE_URL):
                return location
            assert response.status_code in (302, 303), response.text[:300]
            response = browser.get(urljoin(str(response.url), location))
        raise AssertionError("Dex did not redirect back to the app")


def _app(tmp_path: Path, issuer: str, **overrides: object) -> TestClient:
    settings = Settings(
        tinydb_path=tmp_path / "db.json",
        public_url=BASE_URL,
        oidc_issuer_url=issuer,
        oidc_client_id="cloudinit",
        oidc_client_secret=CLIENT_SECRET,
        oidc_scopes="openid profile email groups",
        **overrides,  # type: ignore[arg-type]
    )
    return TestClient(create_app(settings), base_url=BASE_URL)


def _flow(client: TestClient, username: str) -> str:
    start = client.get("/api/auth/oidc/login?redirect=/users", follow_redirects=False)
    assert start.status_code == 302
    callback = _sign_in_at_dex(start.headers["location"], username)
    path = callback.removeprefix(BASE_URL)
    return client.get(path, follow_redirects=False).headers["location"]


def test_sign_in_with_dex(dex: str, tmp_path: Path):
    """FR-020: the whole flow against a real provider: discovery, PKCE, code exchange,
    ID token validation via JWKS, groups and the end-session URL."""
    with _app(tmp_path, dex, oidc_allowed_groups="ops") as client:
        assert _flow(client, "alice") == "/users"
        session = client.get("/api/auth/session").json()
        assert (session["username"], session["kind"]) == ("alice", "oidc")
        assert client.get("/api/configurations").status_code == 200
        # Dex has no end_session_endpoint: only the app session ends.
        assert client.post("/api/auth/logout").json() == {"end_session_url": None}
        assert client.get("/api/configurations").status_code == 401


def test_dex_user_without_allowed_group_is_denied(dex: str, tmp_path: Path):
    """FR-020: a Dex user in none of the allowed groups gets no session."""
    with _app(tmp_path, dex, oidc_allowed_groups="ops") as client:
        assert _flow(client, "carol") == "/login?error=oidc_denied"
        assert client.get("/api/configurations").status_code == 401
