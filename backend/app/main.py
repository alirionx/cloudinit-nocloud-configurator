"""FastAPI application factory."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx2
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from app import health, images
from app.api import auth, configurations, defaults, parse, preview, users
from app.auth.oidc import OidcProvider
from app.auth.service import AuthService
from app.configurations.sections.users import PasswordHashingError
from app.configurations.service import ConfigurationInvalidError
from app.configurations.yaml_input import YamlInputError
from app.repository import (
    ConflictError,
    Datastore,
    DatastoreUnavailableError,
    NotFoundError,
    create_datastore,
)
from app.settings import Settings

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    datastore: Datastore | None = None,
    oidc_client: httpx2.AsyncClient | None = None,
) -> FastAPI:
    """Build the app. `datastore` overrides the one selected by the settings, `oidc_client`
    the HTTP client for the OpenID Connect provider (tests)."""
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # An unusable datastore configuration aborts startup here (DS-004).
        store = datastore or create_datastore(settings)
        app.state.datastore = store
        app.state.repository = store.configurations
        oidc = OidcProvider(settings, oidc_client) if settings.oidc_enabled else None
        app.state.auth = AuthService(settings, store, oidc)
        _log_auth_settings(settings)
        health.register_readiness_check(app, "datastore", store.check)
        health.register_readiness_check(app, "image-tools", _check_image_tools)
        if missing := images.missing_tools():
            logger.error("Image tools missing, downloads will fail: %s", ", ".join(missing))
        if settings.datastore_backend == "tinydb" and datastore is None:
            logger.warning("TinyDB datastore active: run exactly one replica and one worker (R-02)")
        try:
            await store.check()
        except Exception as exc:
            # Not fatal: the datastore may become available later; /readyz reports it.
            logger.warning("Datastore not ready at startup: %s", type(exc).__name__)
        try:
            yield
        finally:
            if oidc is not None:
                await oidc.close()
            await store.close()

    # The docs are served by `_add_docs` (local assets, NFR-012); ReDoc is disabled.
    app = FastAPI(
        title="cloudinit-nocloud-configurator",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.readiness_checks = {}
    app.include_router(health.router)
    app.include_router(auth.router)
    # FR-017: everything else under /api/ needs a session (while AUTH_ENABLED).
    protected = [Depends(auth.require_session)]
    for module in (configurations, preview, defaults, parse, users):
        app.include_router(module.router, dependencies=protected)
    _add_error_handlers(app)
    _add_docs(app, settings.static_dir)
    if settings.static_dir is not None:
        # Registered last so that API and health routes take precedence.
        _mount_frontend(app, settings.static_dir)
    return app


def _log_auth_settings(settings: Settings) -> None:
    if not settings.auth_enabled:
        logger.warning(
            "Authentication disabled (AUTH_ENABLED=false): protect the app upstream (FR-019)"
        )
    elif settings.auth_initial_password is None and not settings.oidc_enabled:
        logger.warning(
            "AUTH_INITIAL_PASSWORD is not set: if no user exists yet, nobody can log in (FR-019)"
        )
    if not settings.auth_enabled and settings.oidc_issuer_url:
        logger.warning("OIDC_* settings ignored: authentication is disabled (FR-020)")
    if settings.oidc_enabled:
        logger.info("OpenID Connect sign-in via %s (FR-020)", settings.oidc_issuer_url)
        if str(settings.oidc_issuer_url).startswith("http://"):
            logger.warning("OIDC_ISSUER_URL uses plain http://: use https:// in production (R-13)")


async def _check_image_tools() -> None:
    """FR-002: seed images can only be built if all image tools are installed."""
    if missing := images.missing_tools():
        raise RuntimeError(f"missing image tools: {', '.join(missing)}")


def _add_docs(app: FastAPI, static_dir: Path | None) -> None:
    """NFR-010: Swagger UI at /docs. NFR-012: its assets come from the built frontend
    (copied from swagger-ui-dist), not from a CDN."""
    local = static_dir is not None and (static_dir / "swagger" / "swagger-ui-bundle.js").is_file()
    if not local:
        logger.warning("Swagger UI assets not found in STATIC_DIR; /docs loads them from a CDN")

    @app.get("/docs", include_in_schema=False)
    async def docs() -> HTMLResponse:
        if not local:
            return get_swagger_ui_html(openapi_url="/openapi.json", title=f"{app.title} - API")
        return get_swagger_ui_html(
            openapi_url="/openapi.json",
            title=f"{app.title} - API",
            swagger_js_url="/swagger/swagger-ui-bundle.js",
            swagger_css_url="/swagger/swagger-ui.css",
            swagger_favicon_url="/favicon.svg",
            # The validator badge would load an image from validator.swagger.io.
            swagger_ui_parameters={"validatorUrl": None},
        )


def _add_error_handlers(app: FastAPI) -> None:
    """Map backend-independent repository errors to HTTP responses."""

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        """FR-004: field-level errors. Submitted values are never echoed back, because
        they may contain secrets such as plain-text passwords (FR-010, NFR-007)."""
        detail = [
            {
                "loc": list(error["loc"]),
                "msg": str(error["msg"]).removeprefix("Value error, "),
                "type": error["type"],
            }
            for error in exc.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": detail})

    @app.exception_handler(ConfigurationInvalidError)
    async def invalid_configuration(
        request: Request, exc: ConfigurationInvalidError
    ) -> JSONResponse:
        """Cross-field errors, in the same format as field validation errors."""
        detail = [
            {"loc": ["body", *issue.loc], "msg": issue.msg, "type": "value_error"}
            for issue in exc.issues
        ]
        return JSONResponse(status_code=422, content={"detail": detail})

    @app.exception_handler(YamlInputError)
    async def invalid_yaml(request: Request, exc: YamlInputError) -> JSONResponse:
        """FR-014: YAML errors with line numbers."""
        detail = [
            {
                "loc": ["body", "content", *issue.path],
                "line": issue.line,
                "msg": issue.msg,
                "type": "yaml_error",
            }
            for issue in exc.issues
        ]
        return JSONResponse(status_code=422, content={"detail": detail})

    @app.exception_handler(PasswordHashingError)
    async def hashing_failed(request: Request, exc: PasswordHashingError) -> JSONResponse:
        logger.error("Password hashing failed: %s", exc)
        return JSONResponse(status_code=500, content={"detail": "Password hashing failed."})

    @app.exception_handler(NotFoundError)
    async def not_found(request: Request, exc: NotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": "Configuration not found."})

    @app.exception_handler(ConflictError)
    async def conflict(request: Request, exc: ConflictError) -> JSONResponse:
        # DS-003, FR-015: never overwrite concurrent changes silently.
        return JSONResponse(
            status_code=409,
            content={
                "detail": "The configuration was changed in the meantime. "
                "Reload it and apply your changes again."
            },
        )

    @app.exception_handler(DatastoreUnavailableError)
    async def unavailable(request: Request, exc: DatastoreUnavailableError) -> JSONResponse:
        logger.error("Datastore unavailable: %s", exc)
        return JSONResponse(status_code=503, content={"detail": "Datastore unavailable."})


def _mount_frontend(app: FastAPI, static_dir: Path) -> None:
    """Serve the built Vue app; unknown non-API paths fall back to index.html."""
    root = static_dir.resolve()
    index = root / "index.html"

    @app.get("/{path:path}", include_in_schema=False)
    async def frontend(path: str) -> FileResponse:
        if path == "api" or path.startswith("api/"):
            raise HTTPException(status_code=404)
        candidate = (root / path).resolve()
        if path and candidate.is_relative_to(root) and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(index)
