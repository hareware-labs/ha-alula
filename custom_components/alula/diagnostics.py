"""Diagnostics support for the Alula integration."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import REDACTED, async_redact_data
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from .const import CONF_CODE_HASH, CONF_CODE_SALT, CONF_PANEL_ID
from .coordinator import AlulaConfigEntry

# Credentials, account/panel identifiers, the local code hash and anything in
# raw API payloads that identifies a person, place or device.
TO_REDACT = {
    CONF_USERNAME,
    CONF_PASSWORD,
    CONF_PANEL_ID,
    CONF_CODE_HASH,
    CONF_CODE_SALT,
    "unique_id",
    "title",
    "id",
    "user_id",
    "userId",
    "requestId",
    "deviceId",
    "access_token",
    "refresh_token",
    "token",
    "pin",
    "code",
    "email",
    "phone",
    "address",
    "street",
    "city",
    "state",
    "zip",
    "postalCode",
    "latitude",
    "longitude",
    "serialNumber",
    "serial",
    "macAddress",
    "mac",
    "imei",
    "iccid",
    "dealerId",
    "customerId",
    "ownerId",
    "friendlyName",
    "links",
    "relationships",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: AlulaConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data
    client = coordinator.client
    panel = coordinator.data

    panel_info: dict[str, Any] | None = None
    if panel is not None:
        panel_info = {
            "id": panel.id,
            # The panel's friendly name often names the home or the owner.
            "name": REDACTED,
            "arm_state": panel.arm_state.value,
            "zone_count": len(panel.zones),
            "zones": [
                {
                    "id": zone.id,
                    # Zone names often name people or rooms.
                    "name": REDACTED,
                    "zone_type": zone.zone_type.value,
                    "is_open": zone.is_open,
                    "is_bypassed": zone.is_bypassed,
                    "raw": zone.raw,
                }
                for zone in panel.zones
            ],
            "raw": panel.raw,
        }

    partition = getattr(client, "partition_status", None)
    if partition is not None:
        try:
            partition = asdict(partition)
        except TypeError:
            partition = repr(partition)

    return {
        "entry": async_redact_data(entry.as_dict(), TO_REDACT),
        "coordinator": {
            "last_update_success": coordinator.last_update_success,
            "update_interval": str(coordinator.update_interval),
            "zone_error": coordinator.zone_error,
        },
        "client": {
            "ws_connected": client.ws_connected,
            "zones_supported": getattr(client, "zones_supported", None),
            "partition_status": async_redact_data(partition, TO_REDACT)
            if isinstance(partition, dict)
            else partition,
        },
        "panel": async_redact_data(panel_info, TO_REDACT) if panel_info else None,
    }
