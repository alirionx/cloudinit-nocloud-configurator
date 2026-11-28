"""User management (FR-018). Every logged-in user may manage every user (no roles, OQ-06).

Password hashes are never part of a response (NFR-018).
"""

import logging
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Response, status
from pydantic import BaseModel

from app.api.auth import DISABLED, Auth, CurrentSession
from app.auth.rules import Password, Username, normalize_username
from app.auth.sessions import LOCAL, Session
from app.auth.users import User, UserExistsError, UserNotFoundError

logger = logging.getLogger(__name__)


async def require_enabled(auth: Auth) -> None:
    """Without authentication (FR-019) there are no users to manage."""
    if not auth.enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, DISABLED)


router = APIRouter(prefix="/api/users", tags=["users"], dependencies=[Depends(require_enabled)])

NOT_FOUND = "User not found."


class UserResponse(BaseModel):
    username: str
    created_at: datetime
    modified_at: datetime

    @classmethod
    def of(cls, user: User) -> "UserResponse":
        return cls(username=user.username, created_at=user.created_at, modified_at=user.modified_at)


class UserCreate(BaseModel):
    username: Username
    password: Password


class PasswordUpdate(BaseModel):
    password: Password


# Path parameters are only normalized: an invalid name simply does not exist (404).
PathUsername = Annotated[str, Path(max_length=1024)]


def _session(current: Session | None) -> Session:
    # Guaranteed by require_enabled + require_session.
    assert current is not None
    return current


@router.get("")
async def list_users(auth: Auth) -> list[UserResponse]:
    return [UserResponse.of(user) for user in await auth.users.list()]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_user(body: UserCreate, auth: Auth, current: CurrentSession) -> UserResponse:
    try:
        user = await auth.users.create(body.username, body.password.get_secret_value())
    except UserExistsError:
        raise HTTPException(status.HTTP_409_CONFLICT, "User already exists.") from None
    logger.info("User %r created by %r", user.username, _session(current).username)
    return UserResponse.of(user)


@router.put("/{username}/password", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def set_password(
    username: PathUsername, body: PasswordUpdate, auth: Auth, current: CurrentSession
) -> Response:
    """Ends all sessions of the user, except the one making the change."""
    name = str(normalize_username(username))
    try:
        await auth.users.set_password(name, body.password.get_secret_value())
    except UserNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND) from None
    session = _session(current)
    await auth.sessions.delete_for_user(name, keep=session.id)
    logger.info("Password of user %r set by %r", name, session.username)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/{username}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def delete_user(username: PathUsername, auth: Auth, current: CurrentSession) -> Response:
    """A user cannot delete themselves, so at least one user always remains."""
    name = str(normalize_username(username))
    session = _session(current)
    # An OIDC user with the same name is someone else (FR-020).
    if name == session.username and session.kind == LOCAL:
        raise HTTPException(status.HTTP_409_CONFLICT, "You cannot delete yourself.")
    try:
        await auth.users.delete(name)
    except UserNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND) from None
    await auth.sessions.delete_for_user(name)
    logger.info("User %r deleted by %r", name, session.username)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
