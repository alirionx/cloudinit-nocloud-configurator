"""Login, logout and the session check of every protected request (FR-017, FR-019)."""

import logging
from dataclasses import dataclass

from app.auth.limiter import LoginLimiter
from app.auth.passwords import DUMMY_HASH, verify_password
from app.auth.rules import USERNAME_PATTERN, normalize_username
from app.auth.sessions import Session, SessionStore
from app.auth.users import UserExistsError, UserStore
from app.repository import Datastore
from app.settings import Settings

logger = logging.getLogger(__name__)

COOKIE_NAME = "cnc_session"
INVALID_CREDENTIALS = "Invalid username or password."
NO_USERS = "No users exist. Set AUTH_INITIAL_PASSWORD to create the first user."


class LoginFailedError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class LoginLockedError(Exception):
    def __init__(self, retry_after: int) -> None:
        super().__init__(f"locked for {retry_after}s")
        self.retry_after = retry_after


@dataclass(frozen=True)
class LoginResult:
    token: str
    username: str


def _for_log(username: str) -> str:
    """Usernames in logs come from user input: bounded and quoted."""
    return repr(username[:64])


class AuthService:
    def __init__(self, settings: Settings, datastore: Datastore) -> None:
        self.settings = settings
        self.users = UserStore(datastore.users)
        self.sessions = SessionStore(
            datastore.sessions, settings.auth_session_idle_hours, settings.auth_session_max_hours
        )
        self.limiter = LoginLimiter()

    @property
    def enabled(self) -> bool:
        return self.settings.auth_enabled

    async def _ensure_initial_user(self, username: str) -> None:
        """FR-019: create the initial user, but only while no user exists at all."""
        initial = self.settings.auth_initial_password
        if username != self.settings.auth_initial_username or initial is None:
            return
        if await self.users.exists_any():
            return
        try:
            await self.users.create(username, initial.get_secret_value())
            logger.info("Created the initial user %s (FR-019)", _for_log(username))
        except UserExistsError:
            pass  # created concurrently by another request or replica

    async def login(self, username: str, password: str) -> LoginResult:
        username = str(normalize_username(username))
        if retry_after := self.limiter.retry_after(username):
            logger.warning("Login for user %s rejected: too many failures", _for_log(username))
            raise LoginLockedError(retry_after)

        password_hash = None
        if USERNAME_PATTERN.fullmatch(username):
            password_hash = await self.users.password_hash(username)
            if password_hash is None:
                await self._ensure_initial_user(username)
                password_hash = await self.users.password_hash(username)

        # Unknown users are verified against a dummy hash: same response time (FR-017).
        valid = await verify_password(password, password_hash or DUMMY_HASH)
        if not valid or password_hash is None:
            self.limiter.failed(username)
            logger.warning("Login failed for user %s", _for_log(username))
            no_users = self.settings.auth_initial_password is None
            if no_users and not await self.users.exists_any():
                raise LoginFailedError(NO_USERS)
            raise LoginFailedError(INVALID_CREDENTIALS)

        self.limiter.succeeded(username)
        await self.sessions.delete_expired()
        token = await self.sessions.create(username)
        logger.info("Login succeeded for user %s", _for_log(username))
        return LoginResult(token=token, username=username)

    async def logout(self, token: str | None) -> None:
        await self.sessions.delete(token)

    async def session(self, token: str | None) -> Session | None:
        return await self.sessions.resolve(token)
