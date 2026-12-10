"""Alula alarm panel integration for Home Assistant."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.const import CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN, normalize_unique_id
from .coordinator import AlulaConfigEntry, AlulaCoordinator

# hareware-dist: pyalula is vendored in ./pyalula (copied from the repo-root
# pyalula/ package; tests/test_vendored.py keeps the two identical), so the
# integration installs without a PyPI release.
from .pyalula import AlulaClient

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.ALARM_CONTROL_PANEL, Platform.BINARY_SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: AlulaConfigEntry) -> bool:
    """Set up Alula from a config entry."""
    client = AlulaClient()
    coordinator = AlulaCoordinator(hass, entry, client)
    try:
        # Logs in (coordinator._async_setup), then fetches the first state.
        # Raises ConfigEntryAuthFailed / ConfigEntryNotReady as appropriate.
        await coordinator.async_config_entry_first_refresh()
    except BaseException:
        await client.close()
        raise

    entry.runtime_data = coordinator
    entry.async_on_unload(client.close)

    await _async_migrate_zone_unique_ids(hass, entry, coordinator.data.id)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: AlulaConfigEntry) -> bool:
    """Unload a config entry (the client is closed by the on_unload hook)."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_migrate_entry(hass: HomeAssistant, entry: AlulaConfigEntry) -> bool:
    """Migrate older config entries.

    1.1 -> 1.2: entries created by upstream (pschorf/ha-alula 0.1.x) may have
    no unique_id. Give them the normalized username the config flow uses, so
    duplicate detection and reauth work; entity ids are unaffected.
    """
    if entry.version > 1:
        # Downgrade from a future major version is not supported.
        return False

    if entry.version == 1 and entry.minor_version < 2:
        # Upstream stored username.lower() without strip(), or nothing at all.
        unique_id = entry.unique_id
        source = unique_id if unique_id is not None else entry.data[CONF_USERNAME]
        candidate = normalize_unique_id(source)
        if candidate != unique_id:
            taken = any(
                other.unique_id is not None
                and normalize_unique_id(other.unique_id) == candidate
                for other in hass.config_entries.async_entries(DOMAIN)
                if other.entry_id != entry.entry_id
            )
            if taken:
                _LOGGER.warning(
                    "Another Alula entry already uses this account; "
                    "leaving the unique ID of entry %s unchanged",
                    entry.entry_id,
                )
            else:
                unique_id = candidate
        hass.config_entries.async_update_entry(
            entry, unique_id=unique_id, minor_version=2
        )
    return True


async def _async_migrate_zone_unique_ids(
    hass: HomeAssistant, entry: AlulaConfigEntry, panel_id: str
) -> None:
    """Scope zone unique ids to their panel, keeping existing entity ids.

    Earlier versions named zones ``alula_zone_<index>``, which collides when two
    panels are configured. Rename to ``alula_<panel>_zone_<index>`` in place.
    """
    registry = er.async_get(hass)

    @callback
    def _migrate(entity_entry: er.RegistryEntry) -> dict[str, Any] | None:
        old = entity_entry.unique_id
        if entity_entry.domain != Platform.BINARY_SENSOR or not old.startswith(
            "alula_zone_"
        ):
            return None
        new = f"alula_{panel_id}_zone_{old.removeprefix('alula_zone_')}"
        if registry.async_get_entity_id(Platform.BINARY_SENSOR, DOMAIN, new):
            _LOGGER.debug("Not migrating %s: %s already exists", old, new)
            return None
        return {"new_unique_id": new}

    await er.async_migrate_entries(hass, entry.entry_id, _migrate)
