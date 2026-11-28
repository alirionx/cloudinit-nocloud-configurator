"""Application settings, read exclusively from environment variables (NFR-003)."""

from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import AnyHttpUrl, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.auth.rules import Password, Username


class Settings(BaseSettings):
    """Runtime configuration. Invalid values abort startup with a clear error (DS-004)."""

    model_config = SettingsConfigDict(extra="ignore")

    host: str = "0.0.0.0"
    port: int = Field(default=8000, ge=1, le=65535)
    log_level: Literal["debug", "info", "warning", "error", "critical"] = "info"
    # Directory containing the built frontend (index.html). Unset: API only.
    static_dir: Path | None = None

    # Datastore (section 8.3)
    datastore_backend: Literal["tinydb", "couchdb"] = "tinydb"
    tinydb_path: Path = Path("./data/db.json")
    couchdb_url: AnyHttpUrl | None = None
    couchdb_user: str | None = None
    couchdb_password: SecretStr | None = None
    # CouchDB database name rules: https://docs.couchdb.org/en/stable/api/database/common.html
    couchdb_database: str = Field(default="cloudinit", pattern=r"^[a-z][a-z0-9_$()+/-]*$")

    # Authentication (section 8.6, FR-017 to FR-019)
    auth_enabled: bool = True
    auth_initial_username: Username = "admin"
    auth_initial_password: Password | None = None
    auth_session_idle_hours: int = Field(default=12, ge=1)
    auth_session_max_hours: int = Field(default=168, ge=1)
    auth_cookie_secure: bool = True

    # OpenID Connect (section 8.6, FR-020): active when OIDC_ISSUER_URL is set.
    public_url: str | None = None
    oidc_issuer_url: str | None = None
    oidc_client_id: str | None = None
    oidc_client_secret: SecretStr | None = None
    oidc_scopes: str = "openid profile email"
    oidc_username_claim: str = Field(default="preferred_username", min_length=1)
    oidc_groups_claim: str = Field(default="groups", min_length=1)
    oidc_allowed_groups: str = ""
    oidc_button_label: str = Field(default="Sign in with OIDC", min_length=1, max_length=80)

    @field_validator("public_url", "oidc_issuer_url", "oidc_client_id", mode="before")
    @classmethod
    def _empty_is_unset(cls, value: object) -> object:
        # Compose passes unset variables as empty strings.
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("oidc_client_secret", mode="before")
    @classmethod
    def _empty_secret_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value else value

    @field_validator("public_url", "oidc_issuer_url")
    @classmethod
    def _http_url(cls, value: str | None) -> str | None:
        # Kept as given (no normalization): the issuer must match the discovery document
        # exactly, including a final "/".
        if value is not None:
            parsed = urlsplit(value)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise ValueError("must be an http:// or https:// URL")
            if parsed.query or parsed.fragment:
                raise ValueError("must not contain a query or fragment")
        return value

    @property
    def oidc_enabled(self) -> bool:
        return self.auth_enabled and self.oidc_issuer_url is not None

    @property
    def oidc_allowed_group_list(self) -> list[str]:
        return [group.strip() for group in self.oidc_allowed_groups.split(",") if group.strip()]

    @property
    def oidc_scope_list(self) -> list[str]:
        scopes = self.oidc_scopes.split()
        return scopes if "openid" in scopes else ["openid", *scopes]

    @model_validator(mode="after")
    def _oidc_settings_complete(self) -> Self:
        if self.oidc_issuer_url is not None:
            missing = [
                name.upper()
                for name in ("oidc_client_id", "oidc_client_secret", "public_url")
                if not getattr(self, name)
            ]
            if missing:
                raise ValueError(f"OIDC_ISSUER_URL requires {', '.join(missing)} to be set")
        return self

    @field_validator("log_level", "datastore_backend", mode="before")
    @classmethod
    def _lowercase(cls, value: object) -> object:
        return value.lower() if isinstance(value, str) else value

    @field_validator("static_dir")
    @classmethod
    def _static_dir_has_index(cls, value: Path | None) -> Path | None:
        if value is not None and not (value / "index.html").is_file():
            raise ValueError(f"STATIC_DIR '{value}' does not contain an index.html")
        return value

    @model_validator(mode="after")
    def _couchdb_settings_complete(self) -> Self:
        if self.datastore_backend == "couchdb":
            missing = [
                name.upper()
                for name in ("couchdb_url", "couchdb_user", "couchdb_password")
                if not getattr(self, name)
            ]
            if missing:
                raise ValueError(
                    f"DATASTORE_BACKEND=couchdb requires {', '.join(missing)} to be set"
                )
        return self
