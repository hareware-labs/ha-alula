"""Zone binary sensor tests."""

from __future__ import annotations


from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.alula.const import DEFAULT_SCAN_INTERVAL
from custom_components.alula.pyalula import Zone, ZoneType

from .conftest import PANEL_ID


async def _tick(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.tick(DEFAULT_SCAN_INTERVAL + 1)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_zone_entities(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Each zone becomes a binary sensor on the panel device."""
    door = hass.states.get("binary_sensor.home_front_door")
    motion = hass.states.get("binary_sensor.home_hall_motion")
    assert door.state == STATE_OFF
    assert door.attributes["device_class"] == "door"
    assert door.attributes["bypassed"] is False
    assert motion.state == STATE_ON
    assert motion.attributes["device_class"] == "motion"

    entry = entity_registry.async_get("binary_sensor.home_front_door")
    assert entry.unique_id == f"alula_{PANEL_ID}_zone_0"
    panel = entity_registry.async_get("alarm_control_panel.home")
    assert entry.device_id == panel.device_id


@pytest.mark.parametrize("zones", [[]])
async def test_no_zones_no_entities(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Panels that report no zones get no zone entities."""
    assert hass.states.async_entity_ids("binary_sensor") == []


@pytest.mark.parametrize("zones", [[]])
async def test_zones_added_when_they_appear(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    zones: list[Zone],
    freezer: FrozenDateTimeFactory,
) -> None:
    """Zones reported after setup are added without a reload."""
    zones.append(
        Zone(id="5", name="Back Window", zone_type=ZoneType.WINDOW, is_open=True)
    )
    await _tick(hass, freezer)
    assert hass.states.get("binary_sensor.home_back_window").state == STATE_ON

    await _tick(hass, freezer)
    assert hass.states.async_entity_ids("binary_sensor") == [
        "binary_sensor.home_back_window"
    ]


async def test_missing_zone_unavailable(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    zones: list[Zone],
    freezer: FrozenDateTimeFactory,
) -> None:
    """A zone that disappears from the panel report becomes unavailable."""
    zones.pop(0)
    await _tick(hass, freezer)
    assert hass.states.get("binary_sensor.home_front_door").state == STATE_UNAVAILABLE
    assert hass.states.get("binary_sensor.home_hall_motion").state == STATE_ON


# --- partition status sensors -------------------------------------------------
def _partition(**raw):
    from custom_components.alula.pyalula import PartitionStatus

    base = {"readyToArm": True, "systemTrouble": False, "lowBatteryZones": False}
    base.update(raw)
    return PartitionStatus.from_mfd(0, base)


async def test_partition_sensors_created_with_values(
    hass: HomeAssistant,
    mock_client,
    config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Ready to arm / battery / system trouble come from partitionStatus."""
    mock_client.partition_status = _partition(
        readyToArm=False, systemTrouble=True, lowBatteryZones=True
    )
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    ready = entity_registry.async_get_entity_id(
        "binary_sensor", "alula", f"alula_{PANEL_ID}_ready_to_arm"
    )
    battery = entity_registry.async_get_entity_id(
        "binary_sensor", "alula", f"alula_{PANEL_ID}_low_battery"
    )
    trouble = entity_registry.async_get_entity_id(
        "binary_sensor", "alula", f"alula_{PANEL_ID}_system_trouble"
    )
    assert hass.states.get(ready).state == STATE_OFF
    assert hass.states.get(battery).state == STATE_ON
    assert hass.states.get(trouble).state == STATE_ON
    assert hass.states.get(battery).attributes["device_class"] == "battery"
    assert hass.states.get(trouble).attributes["device_class"] == "problem"
    assert entity_registry.async_get(trouble).entity_category == "diagnostic"


async def test_partition_sensors_absent_without_partition_status(
    hass: HomeAssistant,
    mock_client,
    config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Panels that never answer partitionStatus get no partition sensors."""
    mock_client.partition_status = None
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert (
        entity_registry.async_get_entity_id(
            "binary_sensor", "alula", f"alula_{PANEL_ID}_ready_to_arm"
        )
        is None
    )


async def test_partition_sensor_unavailable_when_status_goes_stale(
    hass: HomeAssistant,
    mock_client,
    config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A stale snapshot makes the sensors unavailable instead of lying."""
    mock_client.partition_status = _partition()
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    ready = entity_registry.async_get_entity_id(
        "binary_sensor", "alula", f"alula_{PANEL_ID}_ready_to_arm"
    )
    assert hass.states.get(ready).state == STATE_ON

    stale = _partition()
    stale.received_at -= 10_000
    mock_client.partition_status = stale
    await _tick(hass, freezer)
    assert hass.states.get(ready).state == STATE_UNAVAILABLE


async def test_partition_sensor_missing_flag_is_unavailable(
    hass: HomeAssistant,
    mock_client,
    config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """A panel that omits a flag shows that sensor unavailable, not off."""
    from custom_components.alula.pyalula import PartitionStatus

    mock_client.partition_status = PartitionStatus.from_mfd(0, {"lowBatteryZones": False})
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    ready = entity_registry.async_get_entity_id(
        "binary_sensor", "alula", f"alula_{PANEL_ID}_ready_to_arm"
    )
    battery = entity_registry.async_get_entity_id(
        "binary_sensor", "alula", f"alula_{PANEL_ID}_low_battery"
    )
    assert hass.states.get(ready).state == STATE_UNAVAILABLE
    assert hass.states.get(battery).state == STATE_OFF
