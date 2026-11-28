"""Login sessions (FR-017), stored in the `sessions` collection (DS-009).

The browser holds a random token; the datastore only holds a document whose ID is derived
from the SHA-256 hash of the token. Reading the datastore therefore does not reveal valid
tokens, and a session is looked up by ID without a query.

Timestamps come from the repository: `created_at` is the login, `modified_at` the last
activity, which is written at most every `TOUCH_INTERVAL`.
"""

import contextlib
import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.repository import ConflictError, Document, NotFoundError, Repository
from app.repository.base import utc_now

TOKEN_BYTES = 32  # 256 bit (FR-017)
MAX_TOKEN_LENGTH = 256
TOUCH_INTERVAL = timedelta(minutes=5)


def session_id(token: str) -> str:
    digest = hashlib.sha256(token.encode()).digest()
    return str(uuid.UUID(bytes=digest[:16]))


LOCAL = "local"
OIDC = "oidc"


@dataclass(frozen=True)
class Session:
    id: str
    username: str
    # `local` (FR-017) or `oidc` (FR-020); OIDC sessions also hold the person's identity.
    kind: str = LOCAL
    subject: str | None = None
    issuer: str | None = None
    groups: tuple[str, ...] = ()


def _session(document: Document) -> Session:
    data = document.data
    return Session(
        id=document.id,
        username=data["username"],
        kind=data.get("kind", LOCAL),
        subject=data.get("subject"),
        issuer=data.get("issuer"),
        groups=tuple(data.get("groups", ())),
    )


class SessionStore:
    def __init__(self, repository: Repository, idle_hours: int, max_hours: int) -> None:
        self._repository = repository
        self._idle = timedelta(hours=idle_hours)
        self._max = timedelta(hours=max_hours)

    def _expired(self, document: Document, now: datetime) -> bool:
        return now - document.modified_at > self._idle or now - document.created_at > self._max

    async def create(
        self,
        username: str,
        kind: str = LOCAL,
        subject: str | None = None,
        issuer: str | None = None,
        groups: list[str] | None = None,
    ) -> str:
        """Start a session and return its token (for the cookie only)."""
        token = secrets.token_urlsafe(TOKEN_BYTES)
        data: dict[str, object] = {"username": username, "kind": kind}
        if kind == OIDC:
            data.update(subject=subject, issuer=issuer, groups=list(groups or []))
        await self._repository.create(data, document_id=session_id(token))
        return token

    async def resolve(self, token: str | None) -> Session | None:
        """The valid session for `token`, or None. Expired sessions are deleted."""
        if not token or len(token) > MAX_TOKEN_LENGTH:
            return None
        try:
            document = await self._repository.get(session_id(token))
        except NotFoundError:
            return None
        now = utc_now()
        if self._expired(document, now):
            await self._delete(document.id)
            return None
        if now - document.modified_at > TOUCH_INTERVAL:
            try:
                await self._repository.update(document.id, document.data, document.revision)
            except ConflictError:
                pass  # touched concurrently by another request
            except NotFoundError:
                return None  # logged out concurrently
        return _session(document)

    async def _delete(self, document_id: str) -> None:
        with contextlib.suppress(NotFoundError):
            await self._repository.delete(document_id)

    async def delete(self, token: str | None) -> None:
        if token and len(token) <= MAX_TOKEN_LENGTH:
            await self._delete(session_id(token))

    async def delete_for_user(self, username: str, keep: str | None = None) -> None:
        """End all sessions of a local user (FR-018), except the session with ID `keep`.
        OIDC sessions with the same name belong to someone else (FR-020)."""
        for document in await self._repository.list():
            data = document.data
            local = data.get("kind", LOCAL) == LOCAL
            if local and data.get("username") == username and document.id != keep:
                await self._delete(document.id)

    async def delete_expired(self) -> None:
        now = utc_now()
        for document in await self._repository.list():
            if self._expired(document, now):
                await self._delete(document.id)
