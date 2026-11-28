"""Sign-in with an OpenID Connect provider (FR-020).

Authorization code flow with PKCE (S256), state and nonce, as a confidential client. The
backend runs the whole flow: the provider's tokens are validated and dropped, the browser only
gets the app's own session cookie (FR-017). The ID token is validated with pyjwt against the
provider's JWKS; the HTTP requests use httpx2.
"""

import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlencode

import httpx2
import jwt

from app.settings import Settings

logger = logging.getLogger(__name__)

CALLBACK_PATH = "/api/auth/oidc/callback"
FLOW_COOKIE = "cnc_oidc"
FLOW_COOKIE_PATH = "/api/auth/oidc"
FLOW_MAX_AGE = 10 * 60
TIMEOUT = 10.0
CACHE_SECONDS = 60 * 60
JWKS_RELOAD_SECONDS = 60
LEEWAY_SECONDS = 60
# Asymmetric algorithms only: HS* would use the client secret as key, "none" no key at all.
ALGORITHMS = [
    "RS256", "RS384", "RS512", "PS256", "PS384", "PS512",
    "ES256", "ES384", "ES512", "EdDSA",
]  # fmt: skip
MAX_COOKIE_VALUE = 4096


class OidcError(Exception):
    """The sign-in failed; the message is logged, never shown with details."""


@dataclass(frozen=True)
class Identity:
    subject: str
    issuer: str
    name: str
    groups: list[str]


@dataclass(frozen=True)
class Flow:
    """What the browser keeps in the flow cookie between login and callback."""

    state: str
    nonce: str
    verifier: str
    return_path: str

    def encode(self) -> str:
        data = {"s": self.state, "n": self.nonce, "v": self.verifier, "r": self.return_path}
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

    @classmethod
    def decode(cls, value: str | None) -> "Flow | None":
        if not value or len(value) > MAX_COOKIE_VALUE:
            return None
        try:
            data = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
            fields = (data["s"], data["n"], data["v"], data["r"])
        except (ValueError, KeyError, TypeError):
            return None
        if not all(isinstance(field, str) and field for field in fields):
            return None
        return cls(*fields)


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def claim(claims: dict[str, Any], path: str) -> Any:
    """A claim by name, or by dotted path such as `realm_access.roles` (Keycloak)."""
    if path in claims:
        return claims[path]
    value: Any = claims
    for part in path.split("."):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


def _groups(value: Any) -> list[str] | None:
    """Groups from a claim value: a list of strings or a single string; None if missing."""
    if value is None:
        return None
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [item for item in value if isinstance(item, str)]
    return []


class OidcProvider:
    """One OpenID Connect provider, configured via the environment (section 8.6)."""

    def __init__(self, settings: Settings, client: httpx2.AsyncClient | None = None) -> None:
        assert settings.oidc_issuer_url and settings.oidc_client_id
        assert settings.oidc_client_secret and settings.public_url
        self.issuer = settings.oidc_issuer_url
        self.label = settings.oidc_button_label
        self._client_id = settings.oidc_client_id
        self._client_secret = settings.oidc_client_secret
        self._scopes = settings.oidc_scope_list
        self._username_claim = settings.oidc_username_claim
        self._groups_claim = settings.oidc_groups_claim
        public_url = settings.public_url.rstrip("/")
        # Never derived from the request's Host header, which the client controls (FR-020).
        self.redirect_uri = public_url + CALLBACK_PATH
        self.post_logout_uri = public_url + "/login"
        self._http = client or httpx2.AsyncClient(timeout=TIMEOUT)
        self._metadata: dict[str, Any] | None = None
        self._metadata_loaded = 0.0
        self._jwks: jwt.PyJWKSet | None = None
        self._jwks_loaded = 0.0

    async def close(self) -> None:
        await self._http.aclose()

    async def _get_json(self, url: str, **kwargs: Any) -> dict[str, Any]:
        try:
            response = await self._http.get(url, **kwargs)
        except httpx2.HTTPError as exc:
            raise OidcError(f"provider not reachable ({type(exc).__name__}): {url}") from exc
        if response.status_code != 200:
            raise OidcError(f"provider answered HTTP {response.status_code}: {url}")
        try:
            data = response.json()
        except ValueError as exc:
            raise OidcError(f"provider answered no JSON: {url}") from exc
        if not isinstance(data, dict):
            raise OidcError(f"provider answered unexpected JSON: {url}")
        return data

    async def metadata(self) -> dict[str, Any]:
        """The discovery document, cached for an hour."""
        if self._metadata is None or time.monotonic() - self._metadata_loaded > CACHE_SECONDS:
            url = self.issuer.rstrip("/") + "/.well-known/openid-configuration"
            metadata = await self._get_json(url)
            if metadata.get("issuer") != self.issuer:
                raise OidcError(
                    f"the discovery document names the issuer {metadata.get('issuer')!r}, "
                    f"not {self.issuer!r} (OIDC_ISSUER_URL must match exactly)"
                )
            for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
                if not isinstance(metadata.get(key), str):
                    raise OidcError(f"the discovery document has no {key}")
            self._metadata = metadata
            self._metadata_loaded = time.monotonic()
        return self._metadata

    async def _signing_key(self, kid: str | None) -> jwt.PyJWK:
        """The key of the JWKS for `kid`; reloaded once per minute at most on unknown keys."""
        now = time.monotonic()
        stale = now - self._jwks_loaded > CACHE_SECONDS
        for attempt in range(2):
            if (
                self._jwks is None
                or stale
                or (attempt and now - self._jwks_loaded > JWKS_RELOAD_SECONDS)
            ):
                metadata = await self.metadata()
                try:
                    self._jwks = jwt.PyJWKSet.from_dict(await self._get_json(metadata["jwks_uri"]))
                except jwt.PyJWTError as exc:
                    raise OidcError(f"unusable JWKS: {exc}") from exc
                self._jwks_loaded = now = time.monotonic()
                stale = False
            keys = [key for key in self._jwks.keys if key.public_key_use in (None, "sig")]
            if kid is None and len(keys) == 1:
                return keys[0]
            for key in keys:
                if key.key_id == kid:
                    return key
        raise OidcError(f"no signing key {kid!r} in the provider's JWKS")

    async def begin(self, return_path: str) -> tuple[str, Flow]:
        """The URL of the provider's authorization endpoint and the flow to remember."""
        metadata = await self.metadata()
        flow = Flow(
            state=secrets.token_urlsafe(32),
            nonce=secrets.token_urlsafe(32),
            verifier=secrets.token_urlsafe(48),
            return_path=return_path,
        )
        challenge = _b64url(hashlib.sha256(flow.verifier.encode()).digest())
        query = urlencode(
            {
                "response_type": "code",
                "client_id": self._client_id,
                "redirect_uri": self.redirect_uri,
                "scope": " ".join(self._scopes),
                "state": flow.state,
                "nonce": flow.nonce,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
        )
        endpoint = metadata["authorization_endpoint"]
        return f"{endpoint}{'&' if '?' in endpoint else '?'}{query}", flow

    async def _exchange(self, code: str, verifier: str) -> dict[str, Any]:
        metadata = await self.metadata()
        # RFC 6749 2.3.1: client ID and secret are form-encoded before Basic encoding.
        secret = self._client_secret.get_secret_value()
        credentials = f"{quote(self._client_id, safe='')}:{quote(secret, safe='')}"
        try:
            response = await self._http.post(
                metadata["token_endpoint"],
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": self.redirect_uri,
                    "code_verifier": verifier,
                },
                headers={
                    "Authorization": "Basic " + base64.b64encode(credentials.encode()).decode(),
                    "Accept": "application/json",
                },
            )
        except httpx2.HTTPError as exc:
            raise OidcError(f"token endpoint not reachable ({type(exc).__name__})") from exc
        if response.status_code != 200:
            # The body may name the error (e.g. invalid_client); it contains no tokens then.
            try:
                error = response.json().get("error")
            except ValueError:
                error = None
            raise OidcError(f"token endpoint answered HTTP {response.status_code} ({error})")
        try:
            tokens = response.json()
        except ValueError as exc:
            raise OidcError("token endpoint answered no JSON") from exc
        if not isinstance(tokens, dict) or not isinstance(tokens.get("id_token"), str):
            raise OidcError("token response without id_token")
        return tokens

    async def _validate(self, id_token: str, nonce: str) -> dict[str, Any]:
        try:
            header = jwt.get_unverified_header(id_token)
        except jwt.PyJWTError as exc:
            raise OidcError(f"malformed ID token: {exc}") from exc
        algorithm = header.get("alg")
        if algorithm not in ALGORITHMS:
            raise OidcError(f"ID token algorithm {algorithm!r} not allowed")
        key = await self._signing_key(header.get("kid"))
        try:
            claims = jwt.decode(
                id_token,
                key=key.key,
                algorithms=[algorithm],
                audience=self._client_id,
                issuer=self.issuer,
                leeway=LEEWAY_SECONDS,
                options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            )
        except jwt.PyJWTError as exc:
            raise OidcError(f"invalid ID token: {exc}") from exc
        if not hmac.compare_digest(str(claims.get("nonce", "")), nonce):
            raise OidcError("ID token nonce does not match")
        audience = claims["aud"]
        if (
            isinstance(audience, list)
            and len(audience) > 1
            and claims.get("azp") != self._client_id
        ):
            raise OidcError("ID token azp does not name this client")
        if not isinstance(claims["sub"], str) or not claims["sub"]:
            raise OidcError("ID token without subject")
        return claims

    async def _userinfo(self, access_token: str | None, subject: str) -> dict[str, Any]:
        endpoint = (await self.metadata()).get("userinfo_endpoint")
        if not isinstance(endpoint, str) or not access_token:
            return {}
        info = await self._get_json(endpoint, headers={"Authorization": f"Bearer {access_token}"})
        if info.get("sub") != subject:
            raise OidcError("UserInfo names a different subject")
        return info

    async def complete(self, code: str, state: str, flow: Flow) -> Identity:
        """Handle the callback: check state, exchange the code, validate the ID token."""
        if not hmac.compare_digest(state, flow.state):
            raise OidcError("state does not match")
        tokens = await self._exchange(code, flow.verifier)
        claims = await self._validate(tokens["id_token"], flow.nonce)
        groups = _groups(claim(claims, self._groups_claim))
        if groups is None:
            # Some providers put the groups into UserInfo only.
            info = await self._userinfo(tokens.get("access_token"), claims["sub"])
            groups = _groups(claim(info, self._groups_claim)) or []
            claims = {**info, **claims}
        name = next(
            (
                value
                for value in (claim(claims, self._username_claim), claims.get("email"))
                if isinstance(value, str) and value
            ),
            claims["sub"],
        )
        return Identity(subject=claims["sub"], issuer=self.issuer, name=name, groups=groups)

    async def end_session_url(self) -> str | None:
        """RP-initiated logout at the provider, if it offers it (FR-020)."""
        try:
            endpoint = (await self.metadata()).get("end_session_endpoint")
        except OidcError as exc:
            logger.warning("No sign-out at the OpenID Connect provider: %s", exc)
            return None
        if not isinstance(endpoint, str):
            return None
        query = urlencode(
            {"client_id": self._client_id, "post_logout_redirect_uri": self.post_logout_uri}
        )
        return f"{endpoint}{'&' if '?' in endpoint else '?'}{query}"
