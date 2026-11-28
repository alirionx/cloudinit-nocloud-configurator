"""Login, logout and session state (FR-017), and the session check of protected routes."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, SecretStr

from app.auth.service import (
    COOKIE_NAME,
    AuthService,
    LoginFailedError,
    LoginLockedError,
)
from app.auth.sessions import Session

router = APIRouter(prefix="/api/auth", tags=["auth"])

DISABLED = "Authentication is disabled."


def get_auth(request: Request) -> AuthService:
    return request.app.state.auth


Auth = Annotated[AuthService, Depends(get_auth)]


async def require_session(request: Request, auth: Auth) -> Session | None:
    """Dependency of every protected router: HTTP 401 without a valid session (FR-017).
    With authentication disabled (FR-019), every request passes and the result is None."""
    if not auth.enabled:
        return None
    session = await auth.session(request.cookies.get(COOKIE_NAME))
    if session is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated.")
    return session


CurrentSession = Annotated[Session | None, Depends(require_session)]


class LoginRequest(BaseModel):
    # Not validated against the username rules: any input is just a failed login.
    username: str = Field(max_length=1024)
    password: SecretStr = Field(max_length=1024)


class SessionResponse(BaseModel):
    auth_enabled: bool
    username: str | None = Field(description="The logged-in user; null without a session.")


@router.post("/login", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def login(body: LoginRequest, auth: Auth) -> Response:
    """Sets the session cookie `cnc_session` (HttpOnly, SameSite=Strict)."""
    if not auth.enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, DISABLED)
    try:
        result = await auth.login(body.username, body.password.get_secret_value())
    except LoginLockedError as exc:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many failed login attempts. Try again later.",
            headers={"Retry-After": str(exc.retry_after)},
        ) from None
    except LoginFailedError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, exc.message) from None
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.set_cookie(
        COOKIE_NAME,
        result.token,
        max_age=auth.settings.auth_session_max_hours * 3600,
        path="/",
        httponly=True,
        samesite="strict",
        secure=auth.settings.auth_cookie_secure,
    )
    return response


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def logout(request: Request, auth: Auth) -> Response:
    """Ends the session in the datastore and deletes the cookie."""
    if auth.enabled:
        await auth.logout(request.cookies.get(COOKIE_NAME))
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(
        COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="strict",
        secure=auth.settings.auth_cookie_secure,
    )
    return response


@router.get("/session")
async def session(request: Request, auth: Auth) -> SessionResponse:
    """Never 401: tells the frontend whether to show the login page."""
    if not auth.enabled:
        return SessionResponse(auth_enabled=False, username=None)
    current = await auth.session(request.cookies.get(COOKIE_NAME))
    return SessionResponse(auth_enabled=True, username=current.username if current else None)
