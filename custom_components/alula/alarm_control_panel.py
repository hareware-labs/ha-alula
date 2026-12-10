"""Alarm control panel entity for Alula."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
import logging

import aiohttp
from homeassistant.components.alarm_control_panel import (
    AlarmControlPanelEntity,
    AlarmControlPanelEntityFeature,
    AlarmControlPanelState,
    CodeFormat,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_CODE_ARM_REQUIRED, CONF_CODE_HASH, DOMAIN
from .coordinator import PARTITION_STATUS_MAX_AGE, AlulaConfigEntry, AlulaCoordinator
from .entity import AlulaEntity
from .local_code import verify_code
from .pyalula import AlulaApiError, AlulaAuthError, AlulaCommandTimeout, ArmState

_LOGGER = logging.getLogger(__name__)

# Commands are sent one at a time; the panel acks/naks each in turn.
PARALLEL_UPDATES = 1

_STATE_MAP: dict[ArmState, AlarmControlPanelState] = {
    ArmState.DISARMED: AlarmControlPanelState.DISARMED,
    ArmState.ARMED_AWAY: AlarmControlPanelState.ARMED_AWAY,
    ArmState.ARMED_HOME: AlarmControlPanelState.ARMED_HOME,
    ArmState.ARMED_NIGHT: AlarmControlPanelState.ARMED_NIGHT,
    ArmState.TRIGGERED: AlarmControlPanelState.TRIGGERED,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AlulaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Alula alarm control panel."""
    async_add_entities([AlulaAlarmPanel(entry.runtime_data)])


class AlulaAlarmPanel(AlulaEntity, AlarmControlPanelEntity):
    """The Alula alarm panel (partition 1)."""

    _attr_name = None  # use the device name
    _attr_supported_features = (
        AlarmControlPanelEntityFeature.ARM_AWAY
        | AlarmControlPanelEntityFeature.ARM_HOME
        | AlarmControlPanelEntityFeature.ARM_NIGHT
    )

    def __init__(self, coordinator: AlulaCoordinator) -> None:
        """Initialize the panel entity."""
        super().__init__(coordinator)
        # Unchanged from upstream so existing entity ids are preserved.
        self._attr_unique_id = f"alula_{self._panel_id}_panel"
        self._code_options = dict(coordinator.config_entry.options)
        self._has_code = bool(self._code_options.get(CONF_CODE_HASH))
        if self._has_code:
            self._attr_code_format = CodeFormat.NUMBER
            self._attr_code_arm_required = bool(
                self._code_options.get(CONF_CODE_ARM_REQUIRED, False)
            )
        else:
            # Like the official app: the Alula account is the authorization,
            # so Home Assistant shows no keypad.
            self._attr_code_format = None
            self._attr_code_arm_required = False

    @property
    def alarm_state(self) -> AlarmControlPanelState | None:
        """Return the current arm state."""
        data = self.coordinator.data
        if data is None:
            return None
        # ArmState.UNKNOWN (unrecognised armingLevel) maps to None: unknown.
        state = _STATE_MAP.get(data.arm_state)
        # partitionStatus refines the REST arm state when the panel reports it,
        # but only while fresh: a stale "exit delay" snapshot must never pin
        # the panel at ARMING when REST says disarmed. Entry delay / alarm only
        # count while armed, so a lingering alarm-memory flag after disarming
        # never shows as triggered.
        part = getattr(data, "partition_status", None)
        if part is not None and part.is_fresh(PARTITION_STATUS_MAX_AGE):
            if part.is_arming:
                return AlarmControlPanelState.ARMING
            if state not in (None, AlarmControlPanelState.DISARMED):
                if part.is_triggered:
                    return AlarmControlPanelState.TRIGGERED
                if part.is_pending:
                    return AlarmControlPanelState.PENDING
        return state

    async def _async_check_code(self, code: str | None) -> None:
        """Verify the local code, if one is configured, before any command."""
        if not await self.hass.async_add_executor_job(
            verify_code, code, self._code_options
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="invalid_code",
                translation_placeholders={"entity_id": self.entity_id},
            )

    async def _run(
        self, action: str, command: Callable[[], Awaitable[None]]
    ) -> None:
        """Run an arm/disarm command; surface panel rejections in the UI.

        ``command`` is called again (once) only if the first attempt failed
        with an auth error raised before anything was sent to the panel and a
        fresh login with the stored credentials succeeded.
        """
        try:
            try:
                await command()
            except AlulaAuthError as err:
                # Usually the refresh token was rejected while the stored
                # password is still fine: log in again before asking the user.
                await self._async_relogin(action)
                if not err.command_not_sent:
                    # It may have reached the panel: never send it twice.
                    raise HomeAssistantError(
                        translation_domain=DOMAIN,
                        translation_key="command_unconfirmed",
                    ) from err
                _LOGGER.debug("Alula token rejected; logged in again, retrying %s", action)
                await command()
        except AlulaCommandTimeout as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="command_unconfirmed"
            ) from err
        except (AlulaApiError, AlulaAuthError, aiohttp.ClientError, TimeoutError) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={
                    "action": action,
                    "error": str(err) or type(err).__name__,
                },
            ) from err
        finally:
            await self.coordinator.async_request_refresh()

    async def _async_relogin(self, action: str) -> None:
        """Log in again; start reauth only if the stored credentials fail."""
        try:
            await self.coordinator.async_relogin()
        except AlulaAuthError as err:
            self.coordinator.config_entry.async_start_reauth(self.hass)
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="auth_failed"
            ) from err
        except (AlulaApiError, aiohttp.ClientError, TimeoutError) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={
                    "action": action,
                    "error": str(err) or type(err).__name__,
                },
            ) from err

    async def _async_arm(self, action: str, mode: str, code: str | None) -> None:
        if self._has_code and self._attr_code_arm_required:
            await self._async_check_code(code)
        await self._run(action, lambda: self.coordinator.client.arm(mode))

    async def async_alarm_disarm(self, code: str | None = None) -> None:
        """Disarm the panel.

        Alula needs no PIN for partitionArmingLevelChange. A code given here is
        passed on only for the library's legacy PIN fallback on older panels.
        """
        if self._has_code:
            await self._async_check_code(code)
        await self._run(
            "disarm", lambda: self.coordinator.client.disarm(pin=code or None)
        )

    async def async_alarm_arm_away(self, code: str | None = None) -> None:
        """Arm away."""
        await self._async_arm("arm away", "away", code)

    async def async_alarm_arm_home(self, code: str | None = None) -> None:
        """Arm home (Alula "stay")."""
        await self._async_arm("arm home", "stay", code)

    async def async_alarm_arm_night(self, code: str | None = None) -> None:
        """Arm night."""
        await self._async_arm("arm night", "night", code)
