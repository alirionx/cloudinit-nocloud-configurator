"""Login, logout and session state (FR-017), sign-in with OpenID Connect (FR-020), and the
session check of protected routes."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, SecretStr

from app.auth.oidc import FLOW_COOKIE, FLOW_COOKIE_PATH, FLOW_MAX_AGE, Flow, OidcError
from app.auth.service import (
    COOKIE_NAME,
    AuthService,
    LoginFailedError,
    LoginLockedError,
    LoginResult,
    OidcAccessDeniedError,
)
from app.auth.sessions import Session

logger = logging.getLogger(__name__)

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
    kind: str | None = Field(
        default=None, description="`local` or `oidc` (FR-020); null without a session."
    )
    oidc_label: str | None = Field(
        default=None, description="Button text for OpenID Connect; null if not configured."
    )


class LogoutResponse(BaseModel):
    end_session_url: str | None = Field(
        description="Sign out at the OpenID Connect provider too (FR-020); null otherwise."
    )


def _set_session_cookie(response: Response, auth: AuthService, result: LoginResult) -> None:
    response.set_cookie(
        COOKIE_NAME,
        result.token,
        max_age=auth.settings.auth_session_max_hours * 3600,
        path="/",
        httponly=True,
        samesite="strict",
        secure=auth.settings.auth_cookie_secure,
    )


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
    _set_session_cookie(response, auth, result)
    return response


@router.post("/logout")
async def logout(request: Request, response: Response, auth: Auth) -> LogoutResponse:
    """Ends the session in the datastore and deletes the cookie. For an OpenID Connect
    session, `end_session_url` signs out at the provider too (FR-020)."""
    end_session_url = None
    if auth.enabled:
        token = request.cookies.get(COOKIE_NAME)
        end_session_url = await auth.end_session_url(await auth.session(token))
        await auth.logout(token)
    response.delete_cookie(
        COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="strict",
        secure=auth.settings.auth_cookie_secure,
    )
    return LogoutResponse(end_session_url=end_session_url)


@router.get("/session")
async def session(request: Request, auth: Auth) -> SessionResponse:
    """Never 401: tells the frontend whether to show the login page."""
    if not auth.enabled:
        return SessionResponse(auth_enabled=False, username=None)
    current = await auth.session(request.cookies.get(COOKIE_NAME))
    return SessionResponse(
        auth_enabled=True,
        username=current.username if current else None,
        kind=current.kind if current else None,
        oidc_label=auth.oidc.label if auth.oidc else None,
    )


# --- OpenID Connect (FR-020) ---------------------------------------------------------


def safe_return_path(value: str | None) -> str:
    """Only paths inside the app (as the frontend's safeRedirect, FR-017)."""
    if not value or not value.startswith("/") or value.startswith(("//", "/\\")):
        return "/"
    if value.startswith(("/api/", "/login")) or len(value) > 2048:
        return "/"
    return value


def _to_login(error: str) -> RedirectResponse:
    response = RedirectResponse(f"/login?error={error}", status_code=status.HTTP_302_FOUND)
    response.delete_cookie(FLOW_COOKIE, path=FLOW_COOKIE_PATH)
    return response


@router.get("/oidc/login", response_class=RedirectResponse, status_code=302)
async def oidc_login(auth: Auth, redirect: str | None = None) -> RedirectResponse:
    """Starts the sign-in at the OpenID Connect provider. `redirect` is the app path to
    return to. 404 without OpenID Connect."""
    if auth.oidc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "OpenID Connect is not configured.")
    try:
        url, flow = await auth.oidc.begin(safe_return_path(redirect))
    except OidcError as exc:
        logger.warning("OIDC sign-in could not start: %s", exc)
        return _to_login("oidc_failed")
    response = RedirectResponse(url, status_code=status.HTTP_302_FOUND)
    # SameSite=Lax: the return from the provider is a cross-site navigation (FR-020).
    response.set_cookie(
        FLOW_COOKIE,
        flow.encode(),
        max_age=FLOW_MAX_AGE,
        path=FLOW_COOKIE_PATH,
        httponly=True,
        samesite="lax",
        secure=auth.settings.auth_cookie_secure,
    )
    return response


@router.get("/oidc/callback", response_class=RedirectResponse, status_code=302)
async def oidc_callback(
    request: Request,
    auth: Auth,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    """Return from the provider: validates state, PKCE and the ID token, sets the session
    cookie and redirects into the app. Failures lead to the login page."""
    if auth.oidc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "OpenID Connect is not configured.")
    if error:
        logger.warning("OIDC provider answered error %r", error[:64])
        return _to_login("oidc_cancelled" if error == "access_denied" else "oidc_failed")
    flow = Flow.decode(request.cookies.get(FLOW_COOKIE))
    if flow is None or not code or not state:
        logger.warning("OIDC callback without a sign-in started here (or expired)")
        return _to_login("oidc_failed")
    try:
        identity = await auth.oidc.complete(code, state, flow)
        result = await auth.login_oidc(identity)
    except OidcError as exc:
        logger.warning("OIDC sign-in failed: %s", exc)
        return _to_login("oidc_failed")
    except OidcAccessDeniedError:
        return _to_login("oidc_denied")
    response = RedirectResponse(flow.return_path, status_code=status.HTTP_302_FOUND)
    response.delete_cookie(FLOW_COOKIE, path=FLOW_COOKIE_PATH)
    _set_session_cookie(response, auth, result)
    return response
