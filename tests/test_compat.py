"""Tests for the temporary use of newer Home Assistant features (AGENTS.md)."""

import logging
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.helpers import issue_registry as ir, update_coordinator
from homeassistant.helpers.update_coordinator import UpdateFailed
from modbus_connection import (
    GatewayPathUnavailableError,
    GatewayTargetError,
    IllegalDataAddressError,
    ModbusConnectionError,
    ModbusProtocolError,
    ModbusTimeoutError,
)

import custom_components.kathrein_wallbox as integration
from custom_components.kathrein_wallbox import coordinator
from custom_components.kathrein_wallbox.const import DOMAIN
from custom_components.kathrein_wallbox.model import (
    LINE_MAPPING_ADDRESS,
    MAPPING_VERSION_ADDRESS,
)

CHARGING_STATE_ADDRESS = 0x0060
EMS_CONTROL_ADDRESS = 0x00A0

HAS_UNREACHABLE = hasattr(update_coordinator, "UpdateFailedUnreachable")
HAS_ISSUE_LINK = hasattr(ir.IssueRegistry, "async_clear_config_entry")


class _Unreachable(UpdateFailed):
    """Stand in for UpdateFailedUnreachable on every Home Assistant release."""


@pytest.fixture
def unreachable_class(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(coordinator, "UPDATE_FAILED_UNREACHABLE", _Unreachable)


@pytest.mark.parametrize(
    ("address", "error", "expected"),
    [
        (CHARGING_STATE_ADDRESS, ModbusConnectionError("down"), _Unreachable),
        (CHARGING_STATE_ADDRESS, ModbusTimeoutError("slow"), _Unreachable),
        (CHARGING_STATE_ADDRESS, IllegalDataAddressError(), UpdateFailed),
        (CHARGING_STATE_ADDRESS, ModbusProtocolError("garbled"), UpdateFailed),
        # The Wallbox answered the first block, so it is reachable.
        (EMS_CONTROL_ADDRESS, ModbusTimeoutError("slow"), UpdateFailed),
    ],
)
async def test_only_an_unanswered_poll_counts_as_unreachable(
    entry,
    mock_modbus_unit,
    setup_integration,
    poll,
    unreachable_class,
    address,
    error,
    expected,
) -> None:
    """Keep every other failure a plain update failure."""
    await setup_integration()
    mock_modbus_unit.fail_read(address, error)

    await poll()

    assert type(entry.runtime_data.last_exception) is expected


@pytest.mark.parametrize("error", [GatewayPathUnavailableError(), GatewayTargetError()])
async def test_gateway_without_answer_counts_as_unreachable(
    entry, mock_modbus_unit, setup_integration, poll, unreachable_class, error
) -> None:
    """A gateway that cannot reach the Wallbox refuses every read."""
    await setup_integration()
    mock_modbus_unit.fail_requests(error)

    await poll()

    assert type(entry.runtime_data.last_exception) is _Unreachable


async def test_unreachable_wallbox_log_level(
    mock_modbus_unit, setup_integration, poll, caplog
) -> None:
    """Log an unreachable Wallbox as info where Home Assistant can, else as error."""
    await setup_integration()
    mock_modbus_unit.fail_read(CHARGING_STATE_ADDRESS, ModbusConnectionError("down"))
    caplog.clear()
    caplog.set_level(logging.INFO)

    await poll()

    levels = [
        record.levelno
        for record in caplog.records
        if record.name == f"custom_components.{DOMAIN}.coordinator"
    ]
    assert levels == [logging.INFO if HAS_UNREACHABLE else logging.ERROR]


@pytest.mark.parametrize("can_link", [True, False])
async def test_repair_issues_are_linked_only_where_supported(
    entry, mock_modbus_unit, setup_integration, monkeypatch, can_link
) -> None:
    """Pass the config entry to both repair issues only if Home Assistant takes it."""
    monkeypatch.setattr(integration, "CAN_LINK_ISSUES", can_link)
    mock_modbus_unit.holding[LINE_MAPPING_ADDRESS] = 1
    mock_modbus_unit.holding[MAPPING_VERSION_ADDRESS] = 3

    with patch.object(ir, "async_create_issue") as create_issue:
        await setup_integration()

    links = {
        call.kwargs["translation_key"]: call.kwargs.get("config_entry_id")
        for call in create_issue.call_args_list
        if call.args[1] == DOMAIN
    }
    expected = entry.entry_id if can_link else None
    assert links == {
        "invalid_phase_rotation": expected,
        "unsupported_mapping_version": expected,
    }


@pytest.mark.skipif(not HAS_ISSUE_LINK, reason="needs Home Assistant 2026.11")
async def test_disabling_entry_hides_repair_issues(
    hass, entry, mock_modbus_unit, setup_integration
) -> None:
    """Hide the repair issues of a disabled Wallbox."""
    mock_modbus_unit.holding[LINE_MAPPING_ADDRESS] = 1
    mock_modbus_unit.holding[MAPPING_VERSION_ADDRESS] = 3
    await setup_integration()
    issues = [
        issue
        for (domain, _), issue in ir.async_get(hass).issues.items()
        if domain == DOMAIN
    ]
    assert len(issues) == 2
    assert not any(ir.async_get(hass).async_is_hidden(issue) for issue in issues)

    await hass.config_entries.async_set_disabled_by(
        entry.entry_id, ConfigEntryDisabler.USER
    )
    await hass.async_block_till_done()

    assert all(ir.async_get(hass).async_is_hidden(issue) for issue in issues)
