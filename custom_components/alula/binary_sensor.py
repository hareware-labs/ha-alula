"""Binary sensor entities (one per zone) for the Alula integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import AlulaConfigEntry, AlulaCoordinator
from .entity import AlulaEntity
from .pyalula import Zone, ZoneType

# Read-only entities driven by the coordinator.
PARALLEL_UPDATES = 0

_DEVICE_CLASS_MAP: dict[ZoneType, BinarySensorDeviceClass] = {
    ZoneType.DOOR: BinarySensorDeviceClass.DOOR,
    ZoneType.WINDOW: BinarySensorDeviceClass.WINDOW,
    ZoneType.MOTION: BinarySensorDeviceClass.MOTION,
    ZoneType.SMOKE: BinarySensorDeviceClass.SMOKE,
    ZoneType.CO: BinarySensorDeviceClass.CO,
    ZoneType.GLASS_BREAK: BinarySensorDeviceClass.VIBRATION,
    ZoneType.OTHER: BinarySensorDeviceClass.OPENING,
}


def zone_unique_id(panel_id: str, zone_id: str) -> str:
    """Stable, panel-scoped unique id for a zone."""
    return f"alula_{panel_id}_zone_{zone_id}"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: AlulaConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a binary sensor per zone, including zones that appear later.

    Panels that do not report zones (e.g. Connect+ naks zone requests) get no
    zone entities instead of a set of permanently unavailable ones.
    """
    coordinator = entry.runtime_data
    known: set[str] = set()

    @callback
    def _add_new_zones() -> None:
        panel = coordinator.data
        if panel is None:
            return
        new = [zone for zone in panel.zones if zone.id not in known]
        if not new:
            return
        known.update(zone.id for zone in new)
        async_add_entities(AlulaZoneSensor(coordinator, zone) for zone in new)

    _add_new_zones()
    entry.async_on_unload(coordinator.async_add_listener(_add_new_zones))


class AlulaZoneSensor(AlulaEntity, BinarySensorEntity):
    """Binary sensor representing a single Alula zone."""

    def __init__(self, coordinator: AlulaCoordinator, zone: Zone) -> None:
        """Initialize the zone sensor."""
        super().__init__(coordinator)
        self._zone_id = zone.id
        self._attr_name = zone.name
        self._attr_unique_id = zone_unique_id(self._panel_id, zone.id)
        self._attr_device_class = _DEVICE_CLASS_MAP.get(
            zone.zone_type, BinarySensorDeviceClass.OPENING
        )

    def _current_zone(self) -> Zone | None:
        panel = self.coordinator.data
        if panel is None:
            return None
        return next((z for z in panel.zones if z.id == self._zone_id), None)

    @property
    def available(self) -> bool:
        """Available while the coordinator is healthy and reports the zone."""
        return super().available and self._current_zone() is not None

    @property
    def is_on(self) -> bool | None:
        """Return True when the zone is open/faulted."""
        zone = self._current_zone()
        return None if zone is None else zone.is_open

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return whether the zone is bypassed."""
        zone = self._current_zone()
        return None if zone is None else {"bypassed": zone.is_bypassed}
