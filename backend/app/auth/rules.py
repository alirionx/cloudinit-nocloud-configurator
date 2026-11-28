"""Rules for usernames and passwords of app users (FR-018).

Shared by the settings (initial user, FR-019) and the API, so both reject the same values.
"""

import re
from typing import Annotated

from pydantic import AfterValidator, BeforeValidator, SecretStr

USERNAME_PATTERN = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
PASSWORD_MIN_LENGTH = 12
PASSWORD_MAX_LENGTH = 1024


def normalize_username(value: object) -> object:
    """Usernames are compared case-insensitively and stored in lowercase (FR-017)."""
    return value.strip().lower() if isinstance(value, str) else value


def _check_username(value: str) -> str:
    if not USERNAME_PATTERN.fullmatch(value):
        raise ValueError(
            "must be 1 to 64 characters: letters, digits, '.', '_' or '-', "
            "starting with a letter or digit"
        )
    return value


def _check_password(value: SecretStr) -> SecretStr:
    if not PASSWORD_MIN_LENGTH <= len(value.get_secret_value()) <= PASSWORD_MAX_LENGTH:
        raise ValueError(f"must be {PASSWORD_MIN_LENGTH} to {PASSWORD_MAX_LENGTH} characters long")
    return value


Username = Annotated[str, BeforeValidator(normalize_username), AfterValidator(_check_username)]

# Plain-text passwords are write-only: SecretStr keeps them out of reprs and logs (NFR-007).
Password = Annotated[SecretStr, AfterValidator(_check_password)]
