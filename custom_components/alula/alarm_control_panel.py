"""Alarm control panel entity for Alula."""

from __future__ import annotations

import logging

from homeassistant.components.alarm_control_panel import (
    AlarmControlPanelEntity,
    AlarmControlPanelEntityFeature,
    AlarmControlPanelState,
    CodeFormat,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DATA_CLIENT, DATA_COORDINATOR, DOMAIN
from .coordinator import AlulaCoordinator

try:
    from .pyalula import AlulaApiError, AlulaClient, AlarmPanel, ArmState
except ImportError:
    pass

_LOGGER = logging.getLogger(__name__)

# Map Alula ArmState → HA AlarmControlPanelState
_STATE_MAP: dict["ArmState", AlarmControlPanelState] = {
    ArmState.DISARMED: AlarmControlPanelState.DISARMED,
    ArmState.ARMED_AWAY: AlarmControlPanelState.ARMED_AWAY,
    ArmState.ARMED_HOME: AlarmControlPanelState.ARMED_HOME,
    ArmState.ARMED_NIGHT: AlarmControlPanelState.ARMED_NIGHT,
    ArmState.TRIGGERED: AlarmControlPanelState.TRIGGERED,
}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Alula alarm control panel."""
    data = hass.data[DOMAIN][entry.entry_id]
    coordinator: AlulaCoordinator = data[DATA_COORDINATOR]
    client: AlulaClient = data[DATA_CLIENT]
    async_add_entities([AlulaAlarmPanel(coordinator, client, entry)])


class AlulaAlarmPanel(CoordinatorEntity[AlulaCoordinator], AlarmControlPanelEntity):
    """Representation of the Alula alarm panel."""

    _attr_has_entity_name = True
    _attr_name = None  # use device name as entity name
    _attr_code_format = CodeFormat.NUMBER
    _attr_code_arm_required = False  # set True if API requires code to arm
    _attr_supported_features = (
        AlarmControlPanelEntityFeature.ARM_AWAY
        | AlarmControlPanelEntityFeature.ARM_HOME
        | AlarmControlPanelEntityFeature.ARM_NIGHT
    )

    def __init__(
        self,
        coordinator: AlulaCoordinator,
        client: "AlulaClient",
        entry: ConfigEntry,
    ) -> None:
        super().__init__(coordinator)
        self._client = client
        self._entry = entry

    @property
    def unique_id(self) -> str:
        panel: AlarmPanel = self.coordinator.data
        return f"alula_{panel.id}_panel"

    @property
    def device_info(self) -> DeviceInfo:
        panel: AlarmPanel = self.coordinator.data
        return DeviceInfo(
            identifiers={(DOMAIN, panel.id)},
            name=panel.name,
            manufacturer="Alula",
        )

    @property
    def alarm_state(self) -> AlarmControlPanelState | None:
        if self.coordinator.data is None:
            return None
        return _STATE_MAP.get(self.coordinator.data.arm_state)

    async def _run(self, action: str, coro) -> None:
        """Run an arm/disarm command; surface panel rejections in the UI."""
        try:
            await coro
        except AlulaApiError as err:
            raise HomeAssistantError(f"Alula could not {action}: {err}") from err
        finally:
            await self.coordinator.async_request_refresh()

    async def async_alarm_disarm(self, code: str | None = None) -> None:
        # The PIN is optional: partitionArmingLevelChange needs none. If given,
        # it is only used for the legacy changeArmingLevelUsingCode fallback.
        await self._run("disarm", self._client.disarm(pin=code or None))

    async def async_alarm_arm_away(self, code: str | None = None) -> None:
        await self._run("arm away", self._client.arm("away"))

    async def async_alarm_arm_home(self, code: str | None = None) -> None:
        await self._run("arm home", self._client.arm("stay"))

    async def async_alarm_arm_night(self, code: str | None = None) -> None:
        await self._run("arm night", self._client.arm("night"))
