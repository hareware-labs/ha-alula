"""Fixtures for the Alula Home Assistant tests (no network: the client is mocked)."""

from __future__ import annotations

from collections.abc import Generator
import dataclasses
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alula.const import DOMAIN
from custom_components.alula.pyalula import AlarmPanel, ArmState, Zone, ZoneType

USERNAME = "User@Example.com"
PASSWORD = "hunter2-secret"
PANEL_ID = "panel-abc123"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load custom_components/ in every test."""


@pytest.fixture
def zones() -> list[Zone]:
    """Zones the fake panel reports."""
    return [
        Zone(id="0", name="Front Door", zone_type=ZoneType.DOOR, is_open=False),
        Zone(id="1", name="Hall Motion", zone_type=ZoneType.MOTION, is_open=True),
    ]


@pytest.fixture
def panel_state() -> AlarmPanel:
    """Mutable panel state returned (as a copy) by get_panel_status."""
    return AlarmPanel(
        id=PANEL_ID,
        name="Home",
        arm_state=ArmState.DISARMED,
        raw={
            "id": PANEL_ID,
            "attributes": {
                "friendlyName": "Home",
                "serialNumber": "SN-999",
                "address": "1 Secret Street",
            },
        },
    )


@pytest.fixture
def mock_client(panel_state: AlarmPanel, zones: list[Zone]) -> Generator[MagicMock]:
    """Patch AlulaClient everywhere the integration constructs it."""
    client = MagicMock()
    client.login = AsyncMock()
    client.close = AsyncMock()
    client.get_panel_status = AsyncMock(
        side_effect=lambda panel_id=None: dataclasses.replace(panel_state, zones=[])
    )
    client.connect_ws = AsyncMock()
    client.fetch_zone_statuses = AsyncMock(
        side_effect=lambda device_id=None: list(zones)
    )
    client.arm = AsyncMock()
    client.disarm = AsyncMock()
    client.ws_connected = False
    client.zones_supported = None
    client.partition_status = None
    client.on_arm_state_change = None
    with (
        patch("custom_components.alula.AlulaClient", return_value=client),
        patch("custom_components.alula.config_flow.AlulaClient", return_value=client),
    ):
        yield client


@pytest.fixture
def entry_options() -> dict[str, Any]:
    """Options for the config entry (no local code by default)."""
    return {}


@pytest.fixture
def config_entry(hass: HomeAssistant, entry_options: dict[str, Any]) -> MockConfigEntry:
    """A current-version Alula config entry."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=f"Alula ({USERNAME})",
        data={CONF_USERNAME: USERNAME, CONF_PASSWORD: PASSWORD},
        options=entry_options,
        unique_id=USERNAME.lower(),
        version=1,
        minor_version=2,
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def setup_integration(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_client: MagicMock
) -> MockConfigEntry:
    """Set up the integration with the mocked client."""
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return config_entry
