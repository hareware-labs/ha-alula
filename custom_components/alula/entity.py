"""Base entity for the Alula integration."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import AlulaCoordinator


class AlulaEntity(CoordinatorEntity[AlulaCoordinator]):
    """Common device info for every entity of one Alula panel."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: AlulaCoordinator) -> None:
        """Initialize the entity; the coordinator has data after setup."""
        super().__init__(coordinator)
        panel = coordinator.data
        self._panel_id = panel.id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, panel.id)},
            name=panel.name,
            manufacturer=MANUFACTURER,
        )
