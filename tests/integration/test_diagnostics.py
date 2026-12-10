"""Diagnostics tests."""

from __future__ import annotations

import json

from homeassistant.components.diagnostics import REDACTED
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alula.const import CONF_CODE_ARM_REQUIRED
from custom_components.alula.diagnostics import async_get_config_entry_diagnostics
from custom_components.alula.local_code import hash_code

from .conftest import PANEL_ID, PASSWORD, USERNAME


@pytest.fixture
def entry_options() -> dict:
    """An entry with a local code, so the hash and salt must be redacted."""
    return {**hash_code("1234", iterations=1000), CONF_CODE_ARM_REQUIRED: True}


async def test_diagnostics_redacts_secrets(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Credentials, ids, the code hash/salt and raw PII are redacted."""
    options = dict(setup_integration.options)
    diag = await async_get_config_entry_diagnostics(hass, setup_integration)
    dumped = json.dumps(diag)

    for secret in (
        PASSWORD,
        USERNAME,
        USERNAME.lower(),
        PANEL_ID,
        options["code_hash"],
        options["code_salt"],
        "SN-999",
        "1 Secret Street",
        '"Home"',  # the panel's friendly name (fixture name "Home")
        '"Front Door"',  # zone names (fixture zones)
        '"Hall Motion"',
    ):
        assert secret not in dumped, secret

    entry = diag["entry"]
    assert entry["data"] == {"username": REDACTED, "password": REDACTED}
    assert entry["options"]["code_hash"] == REDACTED
    assert entry["options"]["code_salt"] == REDACTED
    assert entry["options"]["code_arm_required"] is True
    assert entry["unique_id"] == REDACTED
    assert entry["title"] == REDACTED

    assert diag["panel"]["id"] == REDACTED
    assert diag["panel"]["name"] == REDACTED
    assert diag["panel"]["arm_state"] == "disarm"
    assert diag["panel"]["zone_count"] == 2
    assert diag["panel"]["zones"][0]["name"] == REDACTED
    assert diag["panel"]["zones"][0]["zone_type"] == "door"
    assert diag["coordinator"]["last_update_success"] is True
    assert diag["client"]["ws_connected"] is False
