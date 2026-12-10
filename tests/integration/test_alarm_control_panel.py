"""Alarm control panel entity tests."""

from __future__ import annotations

import time
from typing import Any
from unittest.mock import MagicMock

from homeassistant.components.alarm_control_panel import (
    DOMAIN as ACP_DOMAIN,
    AlarmControlPanelState,
)
from homeassistant.const import (
    ATTR_CODE,
    ATTR_ENTITY_ID,
    SERVICE_ALARM_ARM_AWAY,
    SERVICE_ALARM_ARM_HOME,
    SERVICE_ALARM_ARM_NIGHT,
    SERVICE_ALARM_DISARM,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alula.const import CONF_CODE_ARM_REQUIRED, DOMAIN
from custom_components.alula.local_code import hash_code
from custom_components.alula.pyalula import (
    AlarmPanel,
    AlulaAuthError,
    AlulaCommandError,
    AlulaCommandTimeout,
    ArmState,
    PartitionStatus,
)

from .conftest import PANEL_ID

ENTITY_ID = "alarm_control_panel.home"
CODE = "4321"


async def _call(hass: HomeAssistant, service: str, code: str | None = None) -> None:
    data: dict[str, Any] = {ATTR_ENTITY_ID: ENTITY_ID}
    if code is not None:
        data[ATTR_CODE] = code
    await hass.services.async_call(ACP_DOMAIN, service, data, blocking=True)


async def test_entity_and_device(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    device_registry: dr.DeviceRegistry,
) -> None:
    """The panel uses the device name, a stable unique id and no keypad."""
    state = hass.states.get(ENTITY_ID)
    assert state.state == AlarmControlPanelState.DISARMED
    assert state.attributes["code_format"] is None
    assert state.attributes["code_arm_required"] is False

    entry = entity_registry.async_get(ENTITY_ID)
    assert entry.unique_id == f"alula_{PANEL_ID}_panel"
    device = device_registry.async_get(entry.device_id)
    assert device.identifiers == {(DOMAIN, PANEL_ID)}
    assert device.name == "Home"
    assert device.manufacturer == "Alula"


@pytest.mark.parametrize(
    ("service", "mode"),
    [
        (SERVICE_ALARM_ARM_AWAY, "away"),
        (SERVICE_ALARM_ARM_HOME, "stay"),
        (SERVICE_ALARM_ARM_NIGHT, "night"),
    ],
)
async def test_arm_without_code(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    mock_client: MagicMock,
    service: str,
    mode: str,
) -> None:
    """Arming calls the client with the Alula mode."""
    await _call(hass, service)
    mock_client.arm.assert_awaited_once_with(mode)


async def test_disarm_without_code(
    hass: HomeAssistant, setup_integration: MockConfigEntry, mock_client: MagicMock
) -> None:
    """Without a local code, disarm needs no code (like the official app)."""
    await _call(hass, SERVICE_ALARM_DISARM)
    mock_client.disarm.assert_awaited_once_with(pin=None)


async def test_state_follows_panel(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    panel_state: AlarmPanel,
) -> None:
    """The entity reflects the polled arm state after a command."""
    panel_state.arm_state = ArmState.ARMED_AWAY
    await _call(hass, SERVICE_ALARM_ARM_AWAY)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY_ID).state == AlarmControlPanelState.ARMED_AWAY


async def test_nak_raises_home_assistant_error(
    hass: HomeAssistant, setup_integration: MockConfigEntry, mock_client: MagicMock
) -> None:
    """A panel nak becomes a translated HomeAssistantError."""
    mock_client.arm.side_effect = AlulaCommandError(
        "Panel rejected command: zone open", reasons=["zone open"]
    )
    with pytest.raises(HomeAssistantError) as exc_info:
        await _call(hass, SERVICE_ALARM_ARM_AWAY)
    assert exc_info.value.translation_key == "command_failed"
    assert exc_info.value.translation_domain == DOMAIN
    assert exc_info.value.translation_placeholders == {
        "action": "arm away",
        "error": "Panel rejected command: zone open",
    }
    assert (
        str(exc_info.value)
        == "Alula could not arm away: Panel rejected command: zone open"
    )


async def test_auth_error_on_command_starts_reauth(
    hass: HomeAssistant, setup_integration: MockConfigEntry, mock_client: MagicMock
) -> None:
    """Auth error while commanding: re-login first; reauth only if that fails."""
    mock_client.disarm.side_effect = AlulaAuthError("expired", command_not_sent=True)
    mock_client.login.side_effect = AlulaAuthError("password changed")
    with pytest.raises(HomeAssistantError) as exc_info:
        await _call(hass, SERVICE_ALARM_DISARM)
    assert exc_info.value.translation_key == "auth_failed"
    assert mock_client.login.await_count == 2  # setup + one re-login attempt
    assert mock_client.disarm.await_count == 1  # no retry without a session
    await hass.async_block_till_done()
    assert any(
        f["context"]["source"] == "reauth"
        for f in hass.config_entries.flow.async_progress()
    )


async def test_auth_error_on_command_relogs_in_and_retries(
    hass: HomeAssistant, setup_integration: MockConfigEntry, mock_client: MagicMock
) -> None:
    """A rejected refresh token (password still fine) re-logs in and retries once."""
    mock_client.disarm.side_effect = [
        AlulaAuthError("refresh rejected", command_not_sent=True),
        None,
    ]
    await _call(hass, SERVICE_ALARM_DISARM)
    assert mock_client.login.await_count == 2
    assert mock_client.disarm.await_count == 2
    await hass.async_block_till_done()
    assert not hass.config_entries.flow.async_progress()


async def test_auth_error_after_possible_send_is_not_retried(
    hass: HomeAssistant, setup_integration: MockConfigEntry, mock_client: MagicMock
) -> None:
    """If the command may have reached the panel, it is never sent twice."""
    mock_client.arm.side_effect = AlulaAuthError("expired")
    with pytest.raises(HomeAssistantError) as exc_info:
        await _call(hass, SERVICE_ALARM_ARM_AWAY)
    assert exc_info.value.translation_key == "command_unconfirmed"
    assert mock_client.login.await_count == 2
    assert mock_client.arm.await_count == 1
    await hass.async_block_till_done()
    assert not hass.config_entries.flow.async_progress()


async def test_command_timeout_is_not_success(
    hass: HomeAssistant, setup_integration: MockConfigEntry, mock_client: MagicMock
) -> None:
    """No ack from the panel surfaces as an error, and state is still refreshed."""
    mock_client.arm.side_effect = AlulaCommandTimeout("no reply")
    polls = mock_client.get_panel_status.await_count
    with pytest.raises(HomeAssistantError) as exc_info:
        await _call(hass, SERVICE_ALARM_ARM_AWAY)
    assert exc_info.value.translation_key == "command_unconfirmed"
    assert exc_info.value.translation_domain == DOMAIN
    # (HA drops the trailing period when rendering the translated message.)
    assert str(exc_info.value).rstrip(".") == (
        "The panel did not confirm the command. Check the alarm state"
    )
    await hass.async_block_till_done()
    assert mock_client.get_panel_status.await_count > polls


async def test_unknown_arm_state_is_unknown(
    hass: HomeAssistant,
    mock_client: MagicMock,
    panel_state: AlarmPanel,
    config_entry: MockConfigEntry,
) -> None:
    """An armingLevel we don't recognise is shown as unknown, not disarmed."""
    panel_state.arm_state = ArmState.UNKNOWN
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY_ID).state == "unknown"


class TestLocalCode:
    """Entity behaviour when a local code is configured in the options."""

    @pytest.fixture
    def entry_options(self, request: pytest.FixtureRequest) -> dict[str, Any]:
        """Options with a local code; arm requirement from the test's param."""
        arm_required = getattr(request, "param", False)
        return {
            **hash_code(CODE, iterations=1000),
            CONF_CODE_ARM_REQUIRED: arm_required,
        }

    async def test_local_code_disarm(
        self,
        hass: HomeAssistant,
        setup_integration: MockConfigEntry,
        mock_client: MagicMock,
    ) -> None:
        """With a local code: keypad shown, right code disarms, wrong/missing refused."""
        state = hass.states.get(ENTITY_ID)
        assert state.attributes["code_format"] == "number"
        assert state.attributes["code_arm_required"] is False

        for bad in ("0000", None, ""):
            with pytest.raises(ServiceValidationError) as exc_info:
                await _call(hass, SERVICE_ALARM_DISARM, bad)
            assert exc_info.value.translation_key == "invalid_code"
            assert exc_info.value.translation_domain == DOMAIN
        mock_client.disarm.assert_not_awaited()

        await _call(hass, SERVICE_ALARM_DISARM, CODE)
        mock_client.disarm.assert_awaited_once_with(pin=CODE)

        # Arming does not need the code unless configured to.
        await _call(hass, SERVICE_ALARM_ARM_HOME)
        mock_client.arm.assert_awaited_once_with("stay")

    @pytest.mark.parametrize("entry_options", [True], indirect=True)
    async def test_local_code_arm_required(
        self,
        hass: HomeAssistant,
        setup_integration: MockConfigEntry,
        mock_client: MagicMock,
    ) -> None:
        """When required, arming verifies the code locally before sending."""
        assert hass.states.get(ENTITY_ID).attributes["code_arm_required"] is True

        # Missing code: HA core rejects before the entity is called.
        with pytest.raises(ServiceValidationError):
            await _call(hass, SERVICE_ALARM_ARM_AWAY)
        with pytest.raises(ServiceValidationError) as exc_info:
            await _call(hass, SERVICE_ALARM_ARM_AWAY, "9999")
        assert exc_info.value.translation_key == "invalid_code"
        mock_client.arm.assert_not_awaited()

        await _call(hass, SERVICE_ALARM_ARM_AWAY, CODE)
        mock_client.arm.assert_awaited_once_with("away")


@pytest.mark.parametrize(
    ("arm_state", "flags", "expected"),
    [
        (ArmState.DISARMED, {"in_exit_delay": True}, AlarmControlPanelState.ARMING),
        (ArmState.ARMED_AWAY, {"in_exit_delay": True}, AlarmControlPanelState.ARMING),
        (ArmState.ARMED_AWAY, {"in_entry_delay": True}, AlarmControlPanelState.PENDING),
        (ArmState.ARMED_HOME, {"alarm_zones": True}, AlarmControlPanelState.TRIGGERED),
        # Alarm memory / entry flag while disarmed must not mislead.
        (ArmState.DISARMED, {"alarm_zones": True}, AlarmControlPanelState.DISARMED),
        (ArmState.DISARMED, {"in_entry_delay": True}, AlarmControlPanelState.DISARMED),
        (ArmState.ARMED_HOME, {}, AlarmControlPanelState.ARMED_HOME),
    ],
)
async def test_partition_status_refines_state(
    hass: HomeAssistant,
    mock_client,
    panel_state: AlarmPanel,
    config_entry: MockConfigEntry,
    arm_state: ArmState,
    flags: dict,
    expected: AlarmControlPanelState,
) -> None:
    """Exit/entry delay and alarm flags from partitionStatus refine the state."""
    from custom_components.alula.pyalula import PartitionStatus

    panel_state.arm_state = arm_state
    mock_client.partition_status = PartitionStatus(**flags)
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY_ID).state == expected


async def test_zones_unsupported_still_refreshes_partition_status(
    hass: HomeAssistant,
    mock_client,
    panel_state: AlarmPanel,
    config_entry: MockConfigEntry,
) -> None:
    """Connect+ path: zones rejected, partition status still applied."""
    from custom_components.alula.pyalula import PartitionStatus

    mock_client.zones_supported = False
    mock_client.fetch_zone_statuses.side_effect = lambda device_id=None: []
    mock_client.partition_status = PartitionStatus(in_exit_delay=True)
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_client.fetch_zone_statuses.await_count >= 1
    assert hass.states.get(ENTITY_ID).state == AlarmControlPanelState.ARMING


@pytest.mark.parametrize(
    ("arm_state", "expected"),
    [
        (ArmState.DISARMED, AlarmControlPanelState.DISARMED),
        (ArmState.ARMED_AWAY, AlarmControlPanelState.ARMED_AWAY),
    ],
)
async def test_stale_partition_status_is_ignored(
    hass: HomeAssistant,
    mock_client,
    panel_state: AlarmPanel,
    config_entry: MockConfigEntry,
    arm_state: ArmState,
    expected: AlarmControlPanelState,
) -> None:
    """A stale exit-delay/alarm snapshot never overrides the REST state."""
    panel_state.arm_state = arm_state
    mock_client.partition_status = PartitionStatus(
        in_exit_delay=True, alarm_zones=True, received_at=time.monotonic() - 3600
    )
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY_ID).state == expected
