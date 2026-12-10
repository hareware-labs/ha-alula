"""Setup, unload, migration and coordinator error handling tests."""

from __future__ import annotations

from unittest.mock import MagicMock

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.alula.const import DEFAULT_SCAN_INTERVAL, DOMAIN
from custom_components.alula.pyalula import AlulaApiError, AlulaAuthError

from .conftest import PANEL_ID, PASSWORD, USERNAME


async def _tick(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.tick(DEFAULT_SCAN_INTERVAL + 1)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_setup_and_unload(
    hass: HomeAssistant, setup_integration: MockConfigEntry, mock_client: MagicMock
) -> None:
    """The entry loads, stores the coordinator in runtime_data and closes cleanly."""
    entry = setup_integration
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.client is mock_client
    mock_client.login.assert_awaited_once_with(USERNAME, PASSWORD)

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    mock_client.close.assert_awaited()
    assert hass.states.get("alarm_control_panel.home").state == STATE_UNAVAILABLE


async def test_setup_auth_failure_starts_reauth(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_client: MagicMock
) -> None:
    """Rejected credentials put the entry in SETUP_ERROR and start reauth."""
    mock_client.login.side_effect = AlulaAuthError("bad password")
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == [SOURCE_REAUTH]
    mock_client.close.assert_awaited()


@pytest.mark.parametrize("failing", ["login", "get_panel_status"])
async def test_setup_not_ready(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    mock_client: MagicMock,
    failing: str,
) -> None:
    """API failures during setup retry later and close the client."""
    getattr(mock_client, failing).side_effect = AlulaApiError("down")
    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_RETRY
    mock_client.close.assert_awaited()


async def test_expired_token_relogs_in(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    mock_client: MagicMock,
    freezer: FrozenDateTimeFactory,
) -> None:
    """An auth error during polling triggers one silent re-login."""
    original = mock_client.get_panel_status.side_effect
    calls = {"n": 0}

    def flaky(panel_id=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise AlulaAuthError("token expired")
        return original(panel_id)

    mock_client.get_panel_status.side_effect = flaky
    await _tick(hass, freezer)
    assert mock_client.login.await_count == 2
    assert setup_integration.runtime_data.last_update_success
    assert not hass.config_entries.flow.async_progress()


async def test_revoked_credentials_start_reauth(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    mock_client: MagicMock,
    freezer: FrozenDateTimeFactory,
) -> None:
    """If re-login fails too, the user is asked to re-authenticate."""
    mock_client.get_panel_status.side_effect = AlulaAuthError("token expired")
    mock_client.login.side_effect = AlulaAuthError("password changed")
    await _tick(hass, freezer)
    flows = hass.config_entries.flow.async_progress()
    assert [f["context"]["source"] for f in flows] == [SOURCE_REAUTH]
    assert hass.states.get("alarm_control_panel.home").state == STATE_UNAVAILABLE


async def test_api_error_marks_unavailable_then_recovers(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    mock_client: MagicMock,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Entities follow coordinator.last_update_success."""
    original = mock_client.get_panel_status.side_effect
    mock_client.get_panel_status.side_effect = AlulaApiError("503")
    await _tick(hass, freezer)
    assert hass.states.get("alarm_control_panel.home").state == STATE_UNAVAILABLE

    mock_client.get_panel_status.side_effect = original
    await _tick(hass, freezer)
    assert hass.states.get("alarm_control_panel.home").state == "disarmed"


async def test_zone_errors_do_not_break_arm_state(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    mock_client: MagicMock,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A nak'd zone request keeps the panel available and the last zones."""
    mock_client.fetch_zone_statuses.side_effect = AlulaApiError("nak")
    await _tick(hass, freezer)
    coordinator = setup_integration.runtime_data
    assert coordinator.last_update_success
    assert coordinator.zone_error == "nak"
    assert len(coordinator.data.zones) == 2
    assert hass.states.get("alarm_control_panel.home").state == "disarmed"
    assert hass.states.get("binary_sensor.home_front_door").state == "off"


async def test_zones_unsupported_creates_no_zone_entities(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_client: MagicMock
) -> None:
    """Zones unsupported: the library call still runs (it skips zone requests
    itself and refreshes partitionStatus), but no zone entities are created."""
    mock_client.zones_supported = False
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    mock_client.fetch_zone_statuses.assert_awaited()
    assert hass.states.async_entity_ids("binary_sensor") == []
    assert hass.states.get("alarm_control_panel.home").state == "disarmed"


async def test_migrate_legacy_entry(
    hass: HomeAssistant,
    mock_client: MagicMock,
    entity_registry: er.EntityRegistry,
) -> None:
    """Upstream entries gain a unique_id; zone unique ids move, entity ids stay."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=f"Alula ({USERNAME})",
        data={CONF_USERNAME: USERNAME, CONF_PASSWORD: PASSWORD},
        unique_id=None,
        version=1,
        minor_version=1,
    )
    entry.add_to_hass(hass)
    panel = entity_registry.async_get_or_create(
        "alarm_control_panel",
        DOMAIN,
        f"alula_{PANEL_ID}_panel",
        config_entry=entry,
        suggested_object_id="my_alarm",
    )
    zone = entity_registry.async_get_or_create(
        "binary_sensor",
        DOMAIN,
        "alula_zone_0",
        config_entry=entry,
        suggested_object_id="my_front_door",
    )

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert entry.unique_id == USERNAME.lower()
    assert entry.minor_version == 2
    assert entity_registry.async_get(panel.entity_id).unique_id == (
        f"alula_{PANEL_ID}_panel"
    )
    migrated = entity_registry.async_get(zone.entity_id)
    assert migrated.entity_id == "binary_sensor.my_front_door"
    assert migrated.unique_id == f"alula_{PANEL_ID}_zone_0"
    assert hass.states.get("binary_sensor.my_front_door").state == "off"
    assert hass.states.get("alarm_control_panel.my_alarm").state == "disarmed"


async def test_migrate_legacy_entry_duplicate_account(
    hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    """A legacy duplicate of an existing account keeps no unique_id but loads."""
    legacy = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_USERNAME: USERNAME, CONF_PASSWORD: PASSWORD},
        unique_id=None,
        version=1,
        minor_version=1,
    )
    legacy.add_to_hass(hass)
    assert await hass.config_entries.async_setup(legacy.entry_id)
    await hass.async_block_till_done()
    assert legacy.unique_id is None
    assert legacy.minor_version == 2


async def test_migrate_normalizes_legacy_unique_id(
    hass: HomeAssistant, mock_client: MagicMock
) -> None:
    """Upstream stored ``username.lower()`` without strip(); migration fixes it."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_USERNAME: USERNAME, CONF_PASSWORD: PASSWORD},
        unique_id=f" {USERNAME.lower()} ",
        version=1,
        minor_version=1,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.unique_id == USERNAME.lower()
    assert entry.minor_version == 2


async def test_migrate_from_future_version_fails(
    hass: HomeAssistant, mock_client: MagicMock
) -> None:
    """Downgrades from a newer major version are refused."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_USERNAME: USERNAME, CONF_PASSWORD: PASSWORD},
        version=2,
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.MIGRATION_ERROR


async def test_keypad_push_requests_refresh(
    hass: HomeAssistant, setup_integration: MockConfigEntry, mock_client: MagicMock
) -> None:
    """The library's arm-state callback schedules a refresh."""
    before = mock_client.get_panel_status.await_count
    mock_client.on_arm_state_change()
    await hass.async_block_till_done(wait_background_tasks=True)
    # Debounced request_refresh runs immediately on the first call.
    assert mock_client.get_panel_status.await_count == before + 1


async def test_unknown_panel_id_at_setup_is_config_error(
    hass: HomeAssistant, config_entry: MockConfigEntry, mock_client: MagicMock
) -> None:
    """A saved panel id that is not on the account stops retrying."""
    from custom_components.alula.pyalula import AlulaPanelNotFoundError

    mock_client.get_panel_status.side_effect = AlulaPanelNotFoundError("not found")
    assert not await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    assert config_entry.reason and "Panel ID" in config_entry.reason
