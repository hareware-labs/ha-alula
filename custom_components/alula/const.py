"""Constants for the Alula Home Assistant integration."""

from __future__ import annotations

from typing import Final

DOMAIN: Final = "alula"

CONF_PANEL_ID: Final = "panel_id"

# Options: optional local alarm code (stored only as a salted PBKDF2 hash).
CONF_CODE: Final = "code"
CONF_CLEAR_CODE: Final = "clear_code"
CONF_CODE_ARM_REQUIRED: Final = "code_arm_required"
CONF_CODE_HASH: Final = "code_hash"
CONF_CODE_SALT: Final = "code_salt"
CONF_CODE_ITERATIONS: Final = "code_iterations"

DEFAULT_SCAN_INTERVAL: Final = 30  # seconds

MANUFACTURER: Final = "Alula"


def normalize_unique_id(username: str) -> str:
    """The config entry unique_id for an Alula account email."""
    return str(username).strip().lower()
