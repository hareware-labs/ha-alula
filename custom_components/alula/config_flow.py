"""Config, reauth, reconfigure and options flows for the Alula integration."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import aiohttp
from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import voluptuous as vol

from .const import (
    CONF_CLEAR_CODE,
    CONF_CODE,
    CONF_CODE_ARM_REQUIRED,
    CONF_CODE_HASH,
    CONF_CODE_ITERATIONS,
    CONF_CODE_SALT,
    CONF_PANEL_ID,
    DOMAIN,
    normalize_unique_id,
)
from .coordinator import AlulaConfigEntry
from .local_code import hash_code, is_valid_code
from .pyalula import (
    AlulaApiError,
    AlulaAuthError,
    AlulaClient,
    AlulaPanelNotFoundError,
)

_LOGGER = logging.getLogger(__name__)

_EMAIL = TextSelector(
    TextSelectorConfig(type=TextSelectorType.EMAIL, autocomplete="username")
)
_PASSWORD = TextSelector(
    TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
)


def _user_schema(defaults: Mapping[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(
                CONF_USERNAME, default=defaults.get(CONF_USERNAME, vol.UNDEFINED)
            ): _EMAIL,
            vol.Required(CONF_PASSWORD): _PASSWORD,
            vol.Optional(
                CONF_PANEL_ID,
                description={"suggested_value": defaults.get(CONF_PANEL_ID)},
            ): str,
        }
    )


def _normalize(user_input: Mapping[str, Any]) -> dict[str, Any]:
    """Entry data from form input (panel id omitted when blank)."""
    data: dict[str, Any] = {
        CONF_USERNAME: str(user_input[CONF_USERNAME]).strip(),
        CONF_PASSWORD: user_input[CONF_PASSWORD],
    }
    if panel_id := str(user_input.get(CONF_PANEL_ID) or "").strip():
        data[CONF_PANEL_ID] = panel_id
    return data


async def _async_validate_login(
    username: str, password: str, panel_id: str | None = None
) -> dict[str, str]:
    """Try to log in (and find ``panel_id``, if given); return form errors."""
    client = AlulaClient()
    try:
        await client.login(username, password)
        if panel_id:
            await client.get_panel_status(panel_id=panel_id)
    except AlulaAuthError:
        return {"base": "invalid_auth"}
    except AlulaPanelNotFoundError:
        return {CONF_PANEL_ID: "panel_not_found"}
    except (AlulaApiError, aiohttp.ClientError, TimeoutError):
        return {"base": "cannot_connect"}
    except Exception:
        _LOGGER.exception("Unexpected error during Alula login")
        return {"base": "unknown"}
    finally:
        await client.close()
    return {}


class AlulaConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the setup UI for Alula."""

    VERSION = 1
    MINOR_VERSION = 2

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: AlulaConfigEntry) -> AlulaOptionsFlow:
        """Return the options flow."""
        return AlulaOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}
        if user_input is not None:
            data = _normalize(user_input)
            await self.async_set_unique_id(normalize_unique_id(data[CONF_USERNAME]))
            self._abort_if_unique_id_configured()
            if not (
                errors := await _async_validate_login(
                    data[CONF_USERNAME], data[CONF_PASSWORD], data.get(CONF_PANEL_ID)
                )
            ):
                return self.async_create_entry(
                    title=f"Alula ({data[CONF_USERNAME]})", data=data
                )

        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                _user_schema({}),
                {k: v for k, v in (user_input or {}).items() if k != CONF_PASSWORD},
            ),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start reauthentication after the stored credentials were rejected."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the new password of the configured account."""
        entry = self._get_reauth_entry()
        username = entry.data[CONF_USERNAME]
        errors: dict[str, str] = {}
        if user_input is not None:
            password = user_input[CONF_PASSWORD]
            # Panel already in use: only the password is being checked here.
            if not (errors := await _async_validate_login(username, password)):
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: password}
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): _PASSWORD}),
            description_placeholders={"username": username},
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the password or panel id of the configured account."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = _normalize(user_input)
            # Entries migrated from upstream may have no unique_id (a duplicate
            # of another entry's account) or one stored without strip().
            if entry.unique_id is not None and normalize_unique_id(
                entry.unique_id
            ) != normalize_unique_id(data[CONF_USERNAME]):
                return self.async_abort(reason="wrong_account")
            if entry.unique_id is None and any(
                other.entry_id != entry.entry_id
                and other.unique_id is not None
                and normalize_unique_id(other.unique_id)
                == normalize_unique_id(data[CONF_USERNAME])
                for other in self._async_current_entries(include_ignore=False)
            ):
                return self.async_abort(reason="already_configured")
            if not (
                errors := await _async_validate_login(
                    data[CONF_USERNAME], data[CONF_PASSWORD], data.get(CONF_PANEL_ID)
                )
            ):
                if CONF_PANEL_ID not in data:
                    # Blank panel id means "first panel": drop any old value.
                    new_data = {
                        k: v for k, v in entry.data.items() if k != CONF_PANEL_ID
                    }
                    return self.async_update_reload_and_abort(
                        entry, data={**new_data, **data}
                    )
                return self.async_update_reload_and_abort(entry, data_updates=data)

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_user_schema(user_input or entry.data),
            errors=errors,
        )


class AlulaOptionsFlow(OptionsFlowWithReload):
    """Optional local alarm code (stored hashed) and arm-code requirement."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the options."""
        current = self.config_entry.options
        has_code = bool(current.get(CONF_CODE_HASH))
        errors: dict[str, str] = {}

        if user_input is not None:
            code = str(user_input.get(CONF_CODE) or "").strip()
            clear = bool(user_input.get(CONF_CLEAR_CODE, False))
            arm_required = bool(user_input.get(CONF_CODE_ARM_REQUIRED, False))
            options: dict[str, Any] = {}

            if clear:
                pass  # drop hash, salt and the arm requirement
            elif code:
                if not is_valid_code(code):
                    errors[CONF_CODE] = "invalid_code_format"
                else:
                    options = await self.hass.async_add_executor_job(hash_code, code)
                    options[CONF_CODE_ARM_REQUIRED] = arm_required
            elif has_code:
                options = {
                    key: current[key]
                    for key in (CONF_CODE_HASH, CONF_CODE_SALT, CONF_CODE_ITERATIONS)
                    if key in current
                }
                options[CONF_CODE_ARM_REQUIRED] = arm_required
            elif arm_required:
                errors[CONF_CODE_ARM_REQUIRED] = "code_required_for_arm"

            if not errors:
                return self.async_create_entry(data=options)

        schema = vol.Schema(
            {
                vol.Optional(CONF_CODE): TextSelector(
                    TextSelectorConfig(
                        type=TextSelectorType.PASSWORD, autocomplete="off"
                    )
                ),
                vol.Required(
                    CONF_CODE_ARM_REQUIRED,
                    default=bool(current.get(CONF_CODE_ARM_REQUIRED, False)),
                ): BooleanSelector(),
            }
        )
        if has_code:
            schema = schema.extend(
                {vol.Required(CONF_CLEAR_CODE, default=False): BooleanSelector()}
            )
        return self.async_show_form(
            step_id="init",
            data_schema=schema,
            errors=errors,
        )
