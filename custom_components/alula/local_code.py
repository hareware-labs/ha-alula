"""Optional local alarm code: salted PBKDF2 hashing and constant-time checks.

The Alula cloud authorizes arm/disarm for the logged-in account and needs no
PIN, so the code configured here is a Home Assistant-side gate only. It is
never stored in plain text. These functions are CPU-bound by design; call them
through ``hass.async_add_executor_job`` so they never block the event loop.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from typing import Any

from .const import CONF_CODE_HASH, CONF_CODE_ITERATIONS, CONF_CODE_SALT

HASH_NAME = "sha256"
DEFAULT_ITERATIONS = 100_000
SALT_BYTES = 16

CODE_PATTERN = re.compile(r"^\d{4,12}$")


def is_valid_code(code: str) -> bool:
    """Whether ``code`` is an acceptable numeric code (4-12 digits)."""
    return bool(CODE_PATTERN.fullmatch(code))


def _derive(code: str, salt: bytes, iterations: int) -> bytes:
    return hashlib.pbkdf2_hmac(HASH_NAME, code.encode(), salt, iterations)


def hash_code(code: str, iterations: int = DEFAULT_ITERATIONS) -> dict[str, Any]:
    """Return the options fragment that stores ``code`` as a salted hash."""
    salt = secrets.token_bytes(SALT_BYTES)
    return {
        CONF_CODE_HASH: _derive(code, salt, iterations).hex(),
        CONF_CODE_SALT: salt.hex(),
        CONF_CODE_ITERATIONS: iterations,
    }


def verify_code(code: str | None, stored: dict[str, Any]) -> bool:
    """Check ``code`` against the stored hash in constant time."""
    if not code or not stored.get(CONF_CODE_HASH) or not stored.get(CONF_CODE_SALT):
        return False
    try:
        salt = bytes.fromhex(stored[CONF_CODE_SALT])
        expected = bytes.fromhex(stored[CONF_CODE_HASH])
    except ValueError:
        return False
    iterations = int(stored.get(CONF_CODE_ITERATIONS, DEFAULT_ITERATIONS))
    return hmac.compare_digest(_derive(code, salt, iterations), expected)
