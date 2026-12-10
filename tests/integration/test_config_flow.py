"""Config, reauth, reconfigure and options flow tests."""

from __future__ import annotations

from unittest.mock import MagicMock

import aiohttp
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alula.const import (
    CONF_CLEAR_CODE,
    CONF_CODE,
    CONF_CODE_ARM_REQUIRED,
    CONF_CODE_HASH,
    CONF_CODE_SALT,
    CONF_PANEL_ID,
    DOMAIN,
)
from custom_components.alula.local_code import verify_code
from custom_components.alula.pyalula import (
    AlulaApiError,
    AlulaAuthError,
    AlulaPanelNotFoundError,
)

from .conftest import PASSWORD, USERNAME


async def test_user_flow_success(hass: HomeAssistant, mock_client: MagicMock) -> None:
    """A valid login creates an entry keyed by the lower-cased email."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_USERNAME: f" {USERNAME} ",
            CONF_PASSWORD: PASSWORD,
            CONF_PANEL_ID: " 42 ",
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {
        CONF_USERNAME: USERNAME,
        CONF_PASSWORD: PASSWORD,
        CONF_PANEL_ID: "42",
    }
    assert result["result"].unique_id == USERNAME.lower()
    mock_client.login.assert_awaited_with(USERNAME, PASSWORD)
    mock_client.close.assert_awaited()


async def test_user_flow_blank_panel_id_omitted(
    hass: HomeAssistant, mock_client: MagicMock
) -> None:
    """A blank panel id is not stored."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: USERNAME, CONF_PASSWORD: PASSWORD}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_PANEL_ID not in result["data"]


@pytest.mark.parametrize(
    ("side_effect", "error"),
    [
        (AlulaAuthError("bad"), "invalid_auth"),
        (AlulaApiError("down"), "cannot_connect"),
        (aiohttp.ClientConnectionError(), "cannot_connect"),
        (TimeoutError(), "cannot_connect"),
        (RuntimeError("boom"), "unknown"),
    ],
)
async def test_user_flow_errors_then_recover(
    hass: HomeAssistant,
    mock_client: MagicMock,
    side_effect: Exception,
    error: str,
) -> None:
    """Login errors map to form errors; the flow recovers on retry."""
    mock_client.login.side_effect = side_effect
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: USERNAME, CONF_PASSWORD: PASSWORD}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}
    mock_client.close.assert_awaited()

    mock_client.login.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: USERNAME, CONF_PASSWORD: PASSWORD}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_user_flow_already_configured(
    hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    """The same account (any email case) cannot be added twice."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_USERNAME: USERNAME.upper(), CONF_PASSWORD: "other"},
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    mock_client.login.assert_not_awaited()


async def test_reauth_flow(
    hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    """Reauth checks the new password, then updates the entry."""
    result = await config_entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    assert result["description_placeholders"]["username"] == USERNAME

    mock_client.login.side_effect = AlulaAuthError("still bad")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "wrong"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}

    mock_client.login.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new-password"}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert config_entry.data[CONF_PASSWORD] == "new-password"
    assert config_entry.data[CONF_USERNAME] == USERNAME
    mock_client.login.assert_awaited_with(USERNAME, "new-password")


async def test_reconfigure_flow(
    hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    """Reconfigure updates password and panel id for the same account."""
    result = await config_entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_USERNAME: USERNAME, CONF_PASSWORD: "pw2", CONF_PANEL_ID: "77"},
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert config_entry.data[CONF_PASSWORD] == "pw2"
    assert config_entry.data[CONF_PANEL_ID] == "77"

    # Blank panel id removes the stored one.
    result = await config_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: USERNAME, CONF_PASSWORD: "pw2"}
    )
    await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    assert CONF_PANEL_ID not in config_entry.data


async def test_reconfigure_wrong_account(
    hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    """Reconfigure refuses to switch the entry to another account."""
    result = await config_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: "someone@else.com", CONF_PASSWORD: "x"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_account"
    assert config_entry.data[CONF_PASSWORD] == PASSWORD


async def test_user_flow_unknown_panel_id(
    hass: HomeAssistant, mock_client: MagicMock
) -> None:
    """A panel id that isn't on the account is a form error, not a silent default."""
    original = mock_client.get_panel_status.side_effect

    def lookup(panel_id=None):
        if panel_id == "typo":
            raise AlulaPanelNotFoundError("Panel ID not found on this account")
        return original(panel_id)

    mock_client.get_panel_status.side_effect = lookup
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_USERNAME: USERNAME, CONF_PASSWORD: PASSWORD, CONF_PANEL_ID: "typo"},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_PANEL_ID: "panel_not_found"}
    mock_client.close.assert_awaited()

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_USERNAME: USERNAME, CONF_PASSWORD: PASSWORD, CONF_PANEL_ID: "real"},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_PANEL_ID] == "real"
    mock_client.get_panel_status.assert_awaited_with(panel_id="real")


async def test_reconfigure_unknown_panel_id(
    hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    """Reconfigure validates the panel id too."""
    mock_client.get_panel_status.side_effect = AlulaPanelNotFoundError("nope")
    result = await config_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {CONF_USERNAME: USERNAME, CONF_PASSWORD: "pw2", CONF_PANEL_ID: "typo"},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_PANEL_ID: "panel_not_found"}
    assert config_entry.data[CONF_PASSWORD] == PASSWORD


@pytest.mark.parametrize("stored_unique_id", [None, f" {USERNAME} "])
async def test_reconfigure_legacy_unique_id(
    hass: HomeAssistant, mock_client: MagicMock, stored_unique_id: str | None
) -> None:
    """Entries with no or unnormalized unique_id can still be reconfigured."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_USERNAME: USERNAME, CONF_PASSWORD: PASSWORD},
        unique_id=stored_unique_id,
        version=1,
        minor_version=2,
    )
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: USERNAME, CONF_PASSWORD: "pw2"}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_PASSWORD] == "pw2"


async def test_reconfigure_cannot_connect(
    hass: HomeAssistant, mock_client: MagicMock, config_entry: MockConfigEntry
) -> None:
    """Reconfigure shows login errors on the form."""
    mock_client.login.side_effect = AlulaApiError("down")
    result = await config_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: USERNAME, CONF_PASSWORD: "x"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def _options(
    hass: HomeAssistant, entry: MockConfigEntry, user_input: dict
) -> dict:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input
    )
    await hass.async_block_till_done()
    return result


async def test_options_set_keep_and_clear_code(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Setting a code stores only a salted hash; blank keeps it; clear removes it."""
    entry = setup_integration
    result = await _options(
        hass, entry, {CONF_CODE: "1234", CONF_CODE_ARM_REQUIRED: True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    options = dict(entry.options)
    assert "1234" not in repr(options)
    assert CONF_CODE not in options
    assert len(bytes.fromhex(options[CONF_CODE_SALT])) == 16
    assert options[CONF_CODE_ARM_REQUIRED] is True
    assert verify_code("1234", options)
    assert not verify_code("1235", options)

    # A second hash of the same code uses a fresh salt.
    await _options(hass, entry, {CONF_CODE: "1234", CONF_CODE_ARM_REQUIRED: True})
    assert entry.options[CONF_CODE_SALT] != options[CONF_CODE_SALT]
    options = dict(entry.options)

    # Blank code keeps the stored hash; the arm flag can still change.
    result = await _options(
        hass, entry, {CONF_CODE_ARM_REQUIRED: False, CONF_CLEAR_CODE: False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_CODE_HASH] == options[CONF_CODE_HASH]
    assert entry.options[CONF_CODE_ARM_REQUIRED] is False

    # Clearing removes everything.
    result = await _options(
        hass, entry, {CONF_CODE_ARM_REQUIRED: True, CONF_CLEAR_CODE: True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert dict(entry.options) == {}


@pytest.mark.parametrize("bad_code", ["12", "12ab", "1234567890123"])
async def test_options_invalid_code(
    hass: HomeAssistant, setup_integration: MockConfigEntry, bad_code: str
) -> None:
    """Codes must be 4-12 digits."""
    result = await _options(
        hass, setup_integration, {CONF_CODE: bad_code, CONF_CODE_ARM_REQUIRED: False}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_CODE: "invalid_code_format"}


async def test_options_arm_required_without_code(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """Requiring a code to arm needs a code."""
    result = await _options(hass, setup_integration, {CONF_CODE_ARM_REQUIRED: True})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_CODE_ARM_REQUIRED: "code_required_for_arm"}


async def test_options_change_reloads_entry(
    hass: HomeAssistant, setup_integration: MockConfigEntry, mock_client: MagicMock
) -> None:
    """Changing options reloads the entry so the entity picks up the code."""
    assert mock_client.login.await_count == 1
    await _options(
        hass, setup_integration, {CONF_CODE: "2468", CONF_CODE_ARM_REQUIRED: False}
    )
    assert mock_client.login.await_count == 2
    state = hass.states.get("alarm_control_panel.home")
    assert state.attributes["code_format"] == "number"


async def test_reconfigure_no_unique_id_rejects_duplicate_account(
    hass: HomeAssistant, mock_client: MagicMock
) -> None:
    """A migrated entry without unique_id cannot take another entry's account."""
    other = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_USERNAME: "other@example.com", CONF_PASSWORD: PASSWORD},
        unique_id="other@example.com",
        version=1,
        minor_version=2,
    )
    other.add_to_hass(hass)
    legacy = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_USERNAME: USERNAME, CONF_PASSWORD: PASSWORD},
        unique_id=None,
        version=1,
        minor_version=2,
    )
    legacy.add_to_hass(hass)
    result = await legacy.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: " Other@Example.com ", CONF_PASSWORD: "pw2"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert legacy.data[CONF_USERNAME] == USERNAME
