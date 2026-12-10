"""DataUpdateCoordinator for the Alula integration."""

from __future__ import annotations

from datetime import timedelta
import logging

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import CONF_PANEL_ID, DEFAULT_SCAN_INTERVAL, DOMAIN
from .pyalula import (
    AlarmPanel,
    AlulaApiError,
    AlulaAuthError,
    AlulaClient,
    AlulaPanelNotFoundError,
)

_LOGGER = logging.getLogger(__name__)

# Network-level failures the vendored client can let through unwrapped.
_TRANSPORT_ERRORS = (aiohttp.ClientError, TimeoutError)

# partitionStatus snapshots older than about two polls are ignored.
PARTITION_STATUS_MAX_AGE = 2 * DEFAULT_SCAN_INTERVAL

type AlulaConfigEntry = ConfigEntry[AlulaCoordinator]


class AlulaCoordinator(DataUpdateCoordinator[AlarmPanel]):
    """Polls the Alula REST API for arm state and the WebSocket for zones."""

    config_entry: AlulaConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: AlulaConfigEntry,
        client: AlulaClient,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=DEFAULT_SCAN_INTERVAL),
        )
        self.client = client
        self._panel_id: str | None = config_entry.data.get(CONF_PANEL_ID) or None
        # Zones that failed to load once are not fatal: arm state still works.
        self.zone_error: str | None = None
        client.on_arm_state_change = self._on_arm_state_change
        client.partition_status_max_age = PARTITION_STATUS_MAX_AGE

    @callback
    def _on_arm_state_change(self) -> None:
        """Refresh soon after a keypad push reports an arm-state transition."""
        self.config_entry.async_create_task(
            self.hass, self.async_request_refresh(), "alula arm state refresh"
        )

    async def async_relogin(self) -> None:
        """Log in again with the stored credentials (library errors unmapped)."""
        await self.client.login(
            self.config_entry.data[CONF_USERNAME],
            self.config_entry.data[CONF_PASSWORD],
        )

    async def _async_login(self) -> None:
        """Log in with the stored credentials, mapping errors for HA."""
        try:
            await self.async_relogin()
        except AlulaAuthError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="auth_failed"
            ) from err
        except (AlulaApiError, *_TRANSPORT_ERRORS) as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"error": str(err) or type(err).__name__},
            ) from err

    async def _async_setup(self) -> None:
        """Log in once before the first refresh."""
        await self._async_login()

    async def _async_update_data(self) -> AlarmPanel:
        """Fetch the panel arm state, then (best effort) zone state."""
        try:
            panel = await self._fetch_panel()
        except AlulaAuthError:
            # The refresh token expired or was revoked (a cause of the upstream
            # "stops responding" reports). Log in again once with the stored
            # credentials before asking the user to re-authenticate.
            _LOGGER.debug("Alula token rejected; logging in again")
            await self._async_login()
            try:
                panel = await self._fetch_panel()
            except AlulaAuthError as err:
                raise ConfigEntryAuthFailed(
                    translation_domain=DOMAIN, translation_key="auth_failed"
                ) from err

        await self._async_update_zones(panel)
        return panel

    async def _fetch_panel(self) -> AlarmPanel:
        try:
            return await self.client.get_panel_status(panel_id=self._panel_id)
        except AlulaAuthError:
            raise
        except AlulaPanelNotFoundError as err:
            # Setup with a panel id that is not on the account: stop retrying
            # and point the user at Reconfigure. Later polls stay UpdateFailed.
            if self.data is None:
                raise ConfigEntryError(
                    translation_domain=DOMAIN, translation_key="panel_not_found"
                ) from err
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err) or type(err).__name__},
            ) from err
        except (AlulaApiError, *_TRANSPORT_ERRORS) as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err) or type(err).__name__},
            ) from err

    async def _async_update_zones(self, panel: AlarmPanel) -> None:
        """Attach zone state to ``panel`` without failing the whole update.

        Some panels (e.g. Connect+) nak zone requests; arm/disarm must keep
        working regardless, so zone errors only keep the previous zone list.
        """
        # Always call the library: it skips zone requests itself once a panel
        # has rejected them, but still refreshes partitionStatus in the same call.
        try:
            if not self.client.ws_connected:
                await self.client.connect_ws()
            zones = await self.client.fetch_zone_statuses(device_id=panel.id)
            if getattr(self.client, "zones_supported", None) is False:
                panel.zones = []
                self.zone_error = "unsupported"
            else:
                panel.zones = zones
                self.zone_error = None
            panel.partition_status = getattr(self.client, "partition_status", None)
        except (AlulaApiError, AlulaAuthError, *_TRANSPORT_ERRORS) as err:
            if self.zone_error is None:
                _LOGGER.warning("Could not refresh Alula zone state: %s", err)
            self.zone_error = str(err) or type(err).__name__
            panel.zones = list(self.data.zones) if self.data else []
