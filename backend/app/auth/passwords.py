"""Password hashes of app users (NFR-018): salted scrypt from the standard library.

Format (PHC-like): `$scrypt$ln=<log2 N>,r=<r>,p=<p>$<salt>$<hash>`, base64 without padding.
The parameters are part of the hash, so they can be raised later without breaking
existing hashes. Not to be confused with the crypt hashes for VM users (FR-010).
"""

import base64
import hashlib
import hmac
import os
import re

import anyio.to_thread

LOG2_N = 15
R = 8
P = 1
SALT_BYTES = 16
KEY_BYTES = 32
# scrypt needs 128 * r * N bytes (32 MiB here); OpenSSL's default limit is just below.
MAX_MEMORY = 64 * 1024 * 1024

_FORMAT = re.compile(
    r"\$scrypt\$ln=(?P<ln>\d{1,2}),r=(?P<r>\d{1,2}),p=(?P<p>\d{1,2})"
    r"\$(?P<salt>[A-Za-z0-9+/]+)\$(?P<key>[A-Za-z0-9+/]+)"
)


def _b64encode(data: bytes) -> str:
    return base64.b64encode(data).decode().rstrip("=")


def _b64decode(text: str) -> bytes:
    return base64.b64decode(text + "=" * (-len(text) % 4))


def _derive(password: str, salt: bytes, log2_n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(
        password.encode(), salt=salt, n=2**log2_n, r=r, p=p, maxmem=MAX_MEMORY, dklen=KEY_BYTES
    )


def hash_password_sync(password: str) -> str:
    salt = os.urandom(SALT_BYTES)
    key = _derive(password, salt, LOG2_N, R, P)
    return f"$scrypt$ln={LOG2_N},r={R},p={P}${_b64encode(salt)}${_b64encode(key)}"


def verify_password_sync(password: str, password_hash: str) -> bool:
    match = _FORMAT.fullmatch(password_hash)
    if match is None:
        return False
    try:
        key = _derive(
            password,
            _b64decode(match["salt"]),
            int(match["ln"]),
            int(match["r"]),
            int(match["p"]),
        )
        return hmac.compare_digest(key, _b64decode(match["key"]))
    except ValueError:
        # Broken base64 (binascii.Error) or parameters scrypt rejects.
        return False


async def hash_password(password: str) -> str:
    """Hash outside the event loop: scrypt takes tens of milliseconds by design."""
    return await anyio.to_thread.run_sync(hash_password_sync, password)


async def verify_password(password: str, password_hash: str) -> bool:
    """Constant-time comparison (NFR-018)."""
    return await anyio.to_thread.run_sync(verify_password_sync, password, password_hash)


# Verified against for unknown users, so the response time does not reveal whether a
# user exists (FR-017).
DUMMY_HASH = hash_password_sync(base64.b64encode(os.urandom(18)).decode())
