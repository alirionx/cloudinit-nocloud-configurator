"""An in-process OpenID Connect provider for the FR-020 tests (via httpx2.MockTransport).

It checks what a real provider checks (client authentication, PKCE, redirect URI, one-time
codes) and lets tests produce broken ID tokens on purpose.
"""

import base64
import hashlib
import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

import httpx2
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

ISSUER = "https://idp.test/realms/test"
CLIENT_ID = "cloudinit"
CLIENT_SECRET = "client-s3cret:with/specials"
PUBLIC_URL = "https://testserver"


def new_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@dataclass
class Grant:
    nonce: str
    challenge: str
    redirect_uri: str
    claims: dict[str, Any]


@dataclass
class FakeProvider:
    key: rsa.RSAPrivateKey = field(default_factory=new_key)
    kid: str = "key-1"
    issuer: str = ISSUER
    end_session: bool = True
    userinfo: dict[str, Any] | None = None
    reachable: bool = True
    grants: dict[str, Grant] = field(default_factory=dict)
    requests: list[str] = field(default_factory=list)
    # Broken ID tokens on purpose: signing key, header and claim overrides.
    sign_with: rsa.RSAPrivateKey | None = None
    header: dict[str, Any] = field(default_factory=dict)
    token_claims: dict[str, Any] = field(default_factory=dict)

    def client(self) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(transport=httpx2.MockTransport(self.handle))

    def metadata(self) -> dict[str, Any]:
        data = {
            "issuer": self.issuer,
            "authorization_endpoint": f"{ISSUER}/auth",
            "token_endpoint": f"{ISSUER}/token",
            "userinfo_endpoint": f"{ISSUER}/userinfo",
            "jwks_uri": f"{ISSUER}/jwks",
        }
        if self.end_session:
            data["end_session_endpoint"] = f"{ISSUER}/logout"
        return data

    def jwks(self) -> dict[str, Any]:
        public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
        return {"keys": [{**public, "kid": self.kid, "use": "sig", "alg": "RS256"}]}

    def authorize(self, url: str, **claims: Any) -> str:
        """What the provider does after the person signed in: returns the code."""
        query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        assert query["response_type"] == "code"
        assert query["client_id"] == CLIENT_ID
        assert query["code_challenge_method"] == "S256"
        assert "openid" in query["scope"].split()
        code = uuid.uuid4().hex
        self.grants[code] = Grant(
            nonce=query["nonce"],
            challenge=query["code_challenge"],
            redirect_uri=query["redirect_uri"],
            claims={"sub": "user-123", "preferred_username": "alice", **claims},
        )
        return code

    def id_token(self, grant: Grant) -> str:
        now = int(time.time())
        claims = {
            "iss": self.issuer,
            "aud": CLIENT_ID,
            "iat": now,
            "exp": now + 300,
            "nonce": grant.nonce,
            **grant.claims,
            **self.token_claims,
        }
        claims = {k: v for k, v in claims.items() if v is not None}
        headers = {"kid": self.kid, **self.header}
        return jwt.encode(claims, self.sign_with or self.key, algorithm="RS256", headers=headers)

    def _token(self, request: httpx2.Request) -> httpx2.Response:
        auth = request.headers.get("authorization", "")
        user, _, password = base64.b64decode(auth.removeprefix("Basic ")).decode().partition(":")
        if (unquote(user), unquote(password)) != (CLIENT_ID, CLIENT_SECRET):
            return httpx2.Response(401, json={"error": "invalid_client"})
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        grant = self.grants.pop(form.get("code", ""), None)  # codes are one-time
        if grant is None or form.get("redirect_uri") != grant.redirect_uri:
            return httpx2.Response(400, json={"error": "invalid_grant"})
        verifier = form.get("code_verifier", "")
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        if challenge.decode().rstrip("=") != grant.challenge:
            return httpx2.Response(400, json={"error": "invalid_grant"})
        return httpx2.Response(
            200,
            json={"id_token": self.id_token(grant), "access_token": "at-" + verifier[:8]},
        )

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        self.requests.append(f"{request.method} {path}")
        if not self.reachable:
            raise httpx2.ConnectError("unreachable", request=request)
        if path.endswith("/.well-known/openid-configuration"):
            return httpx2.Response(200, json=self.metadata())
        if path.endswith("/jwks"):
            return httpx2.Response(200, json=self.jwks())
        if path.endswith("/token") and request.method == "POST":
            return self._token(request)
        if path.endswith("/userinfo"):
            if not request.headers.get("authorization", "").startswith("Bearer at-"):
                return httpx2.Response(401)
            return httpx2.Response(200, json=self.userinfo or {"sub": "user-123"})
        return httpx2.Response(404)
