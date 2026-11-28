"""App users (FR-018), stored in the `users` collection (DS-009).

The document ID is a UUIDv5 of the username, so creating a user is atomic and usernames
are unique across replicas. Password hashes are only read by the login and are never
returned by the API (NFR-018).
"""

import uuid
from dataclasses import dataclass
from datetime import datetime

from app.auth.passwords import hash_password
from app.repository import ConflictError, Document, NotFoundError, Repository

# Fixed namespace for user IDs; changing it would orphan all existing users.
USER_NAMESPACE = uuid.uuid5(
    uuid.NAMESPACE_URL, "https://github.com/alirionx/cloudinit-nocloud-configurator/users"
)
UPDATE_ATTEMPTS = 3


class UserExistsError(Exception):
    """A user with this username exists already."""


class UserNotFoundError(Exception):
    """There is no user with this username."""


@dataclass(frozen=True)
class User:
    username: str
    created_at: datetime
    modified_at: datetime


def user_id(username: str) -> str:
    return str(uuid.uuid5(USER_NAMESPACE, username))


def _user(document: Document) -> User:
    return User(
        username=document.data["username"],
        created_at=document.created_at,
        modified_at=document.modified_at,
    )


class UserStore:
    """Usernames passed in are already normalized and validated (app.auth.rules)."""

    def __init__(self, repository: Repository) -> None:
        self._repository = repository

    async def _document(self, username: str) -> Document | None:
        try:
            return await self._repository.get(user_id(username))
        except NotFoundError:
            return None

    async def list(self) -> list[User]:
        users = [_user(doc) for doc in await self._repository.list()]
        return sorted(users, key=lambda user: user.username)

    async def exists_any(self) -> bool:
        return bool(await self._repository.list())

    async def create(self, username: str, password: str) -> User:
        data = {"username": username, "password_hash": await hash_password(password)}
        try:
            return _user(await self._repository.create(data, document_id=user_id(username)))
        except ConflictError:
            raise UserExistsError(username) from None

    async def set_password(self, username: str, password: str) -> None:
        password_hash = await hash_password(password)
        for _ in range(UPDATE_ATTEMPTS):
            document = await self._document(username)
            if document is None:
                raise UserNotFoundError(username)
            data = {**document.data, "password_hash": password_hash}
            try:
                await self._repository.update(document.id, data, document.revision)
                return
            except ConflictError:
                continue  # changed concurrently: retry on the new revision
            except NotFoundError:
                raise UserNotFoundError(username) from None
        raise ConflictError(username)

    async def delete(self, username: str) -> None:
        try:
            await self._repository.delete(user_id(username))
        except NotFoundError:
            raise UserNotFoundError(username) from None

    async def password_hash(self, username: str) -> str | None:
        """For the login only: the stored hash, or None for an unknown user."""
        document = await self._document(username)
        return document.data["password_hash"] if document else None
