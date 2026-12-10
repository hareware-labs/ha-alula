"""Binary sensors for the Alula integration: one per zone, plus partition status."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import PARTITION_STATUS_MAX_AGE, AlulaConfigEntry, AlulaCoordinator
from .entity import AlulaEntity
from .pyalula import PartitionStatus, Zone, ZoneType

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


@dataclass(frozen=True, kw_only=True)
class AlulaPartitionSensorDescription(BinarySensorEntityDescription):
    """A binary sensor read from the panel's partitionStatus."""

    value_fn: Callable[[PartitionStatus], bool | None]


def _raw_flag(key: str) -> Callable[[PartitionStatus], bool | None]:
    def _value(part: PartitionStatus) -> bool | None:
        value = part.raw.get(key)
        return value if isinstance(value, bool) else None

    return _value


PARTITION_SENSORS: tuple[AlulaPartitionSensorDescription, ...] = (
    AlulaPartitionSensorDescription(
        key="ready_to_arm",
        translation_key="ready_to_arm",
        value_fn=_raw_flag("readyToArm"),
    ),
    AlulaPartitionSensorDescription(
        key="low_battery",
        device_class=BinarySensorDeviceClass.BATTERY,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda part: part.low_battery_zones,
    ),
    AlulaPartitionSensorDescription(
        key="system_trouble",
        translation_key="system_trouble",
        device_class=BinarySensorDeviceClass.PROBLEM,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_raw_flag("systemTrouble"),
    ),
)


def _fresh_partition(coordinator: AlulaCoordinator) -> PartitionStatus | None:
    panel = coordinator.data
    part = getattr(panel, "partition_status", None) if panel else None
    if part is None or not part.is_fresh(PARTITION_STATUS_MAX_AGE):
        return None
    return part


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
    partition_added = False

    @callback
    def _add_new_entities() -> None:
        nonlocal partition_added
        panel = coordinator.data
        if panel is None:
            return
        # Partition sensors appear once the panel has answered partitionStatus.
        if not partition_added and _fresh_partition(coordinator) is not None:
            partition_added = True
            async_add_entities(
                AlulaPartitionSensor(coordinator, description)
                for description in PARTITION_SENSORS
            )
        new = [zone for zone in panel.zones if zone.id not in known]
        if not new:
            return
        known.update(zone.id for zone in new)
        async_add_entities(AlulaZoneSensor(coordinator, zone) for zone in new)

    _add_new_entities()
    entry.async_on_unload(coordinator.async_add_listener(_add_new_entities))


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


class AlulaPartitionSensor(AlulaEntity, BinarySensorEntity):
    """Panel-wide status flag from partitionStatus (partition 1)."""

    entity_description: AlulaPartitionSensorDescription

    def __init__(
        self,
        coordinator: AlulaCoordinator,
        description: AlulaPartitionSensorDescription,
    ) -> None:
        """Initialize the partition sensor."""
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"alula_{self._panel_id}_{description.key}"

    @property
    def available(self) -> bool:
        """Available while partition status is fresh and reports this flag."""
        part = _fresh_partition(self.coordinator)
        return (
            super().available
            and part is not None
            and self.entity_description.value_fn(part) is not None
        )

    @property
    def is_on(self) -> bool | None:
        """Return the flag's current value."""
        part = _fresh_partition(self.coordinator)
        return None if part is None else self.entity_description.value_fn(part)
