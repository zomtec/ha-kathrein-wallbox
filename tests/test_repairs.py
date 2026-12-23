"""Tests for the repair issues."""

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import issue_registry as ir
from modbus_connection import IllegalDataAddressError, ModbusConnectionError

from custom_components.kathrein_wallbox.const import DOMAIN, ISSUES_URL
from custom_components.kathrein_wallbox.model import (
    LINE_MAPPING_ADDRESS,
    MAPPING_VERSION_ADDRESS,
)


def _issue(hass, entry) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(
        DOMAIN, f"invalid_phase_rotation_{entry.entry_id}"
    )


@pytest.mark.parametrize(
    ("line_mapping", "expected"),
    [(1, "L1-L3-L2"), (3, "L2-L1-L3"), (5, "L3-L2-L1")],
)
async def test_invalid_phase_rotation_creates_issue(
    hass, entry, mock_modbus_unit, setup_integration, line_mapping, expected
) -> None:
    """Raise a repair issue naming the reported invalid line mapping."""
    mock_modbus_unit.holding[LINE_MAPPING_ADDRESS] = line_mapping
    await setup_integration()

    issue = _issue(hass, entry)
    assert issue is not None
    assert issue.severity is ir.IssueSeverity.WARNING
    assert not issue.is_fixable
    assert issue.translation_key == "invalid_phase_rotation"
    assert issue.translation_placeholders == {
        "title": entry.title,
        "line_mapping": expected,
    }


@pytest.mark.parametrize("line_mapping", [0, 2, 4])
async def test_valid_phase_rotation_creates_no_issue(
    hass, entry, mock_modbus_unit, setup_integration, line_mapping
) -> None:
    """Leave valid line mappings without a repair issue."""
    mock_modbus_unit.holding[LINE_MAPPING_ADDRESS] = line_mapping
    await setup_integration()

    assert _issue(hass, entry) is None


async def test_reload_with_valid_phase_rotation_removes_issue(
    hass, entry, mock_modbus_unit, setup_integration
) -> None:
    """Check the phase rotation again when the integration is reloaded."""
    mock_modbus_unit.holding[LINE_MAPPING_ADDRESS] = 1
    await setup_integration()
    assert _issue(hass, entry) is not None
    mock_modbus_unit.holding[LINE_MAPPING_ADDRESS] = 0

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert _issue(hass, entry) is None


async def test_removing_entry_removes_issue(
    hass, entry, mock_modbus_unit, setup_integration
) -> None:
    """Drop the repair issue together with the Wallbox."""
    mock_modbus_unit.holding[LINE_MAPPING_ADDRESS] = 1
    await setup_integration()
    assert _issue(hass, entry) is not None

    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()

    assert _issue(hass, entry) is None


def _mapping_issue(hass, entry) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(
        DOMAIN, f"unsupported_mapping_version_{entry.entry_id}"
    )


@pytest.mark.parametrize("version", [1, 3])
async def test_unsupported_mapping_version_creates_issue(
    hass, entry, mock_modbus_unit, setup_integration, version
) -> None:
    """Raise a repair issue naming the reported version and keep the entry loaded."""
    mock_modbus_unit.holding[MAPPING_VERSION_ADDRESS] = version
    await setup_integration()

    issue = _mapping_issue(hass, entry)
    assert issue is not None
    assert issue.severity is ir.IssueSeverity.WARNING
    assert not issue.is_fixable
    assert issue.translation_key == "unsupported_mapping_version"
    assert issue.translation_placeholders == {
        "title": entry.title,
        "mapping_version": str(version),
        "supported_version": "2",
        "issues_url": ISSUES_URL,
    }
    assert entry.state is ConfigEntryState.LOADED


@pytest.mark.parametrize("version", [0, 2])
async def test_supported_or_missing_mapping_version_creates_no_issue(
    hass, entry, mock_modbus_unit, setup_integration, version
) -> None:
    """Stay quiet for the supported version and for an empty register."""
    mock_modbus_unit.holding[MAPPING_VERSION_ADDRESS] = version
    await setup_integration()

    assert _mapping_issue(hass, entry) is None


async def test_firmware_update_is_noticed_while_running(
    hass, entry, mock_modbus_unit, setup_integration, poll
) -> None:
    """Create and remove the issue from regular polls, without a reload."""
    mock_modbus_unit.holding[MAPPING_VERSION_ADDRESS] = 2
    await setup_integration()

    mock_modbus_unit.holding[MAPPING_VERSION_ADDRESS] = 3
    await poll()
    assert _mapping_issue(hass, entry) is not None

    mock_modbus_unit.holding[MAPPING_VERSION_ADDRESS] = 2
    await poll()
    assert _mapping_issue(hass, entry) is None


@pytest.mark.parametrize(
    "error", [ModbusConnectionError("down"), IllegalDataAddressError("no")]
)
@pytest.mark.parametrize("version", [2, 3])
async def test_failed_read_leaves_mapping_issue_unchanged(
    hass, entry, mock_modbus_unit, setup_integration, poll, version, error
) -> None:
    """Neither raise nor clear the issue while the version cannot be read."""
    mock_modbus_unit.holding[MAPPING_VERSION_ADDRESS] = version
    await setup_integration()
    before = _mapping_issue(hass, entry)

    mock_modbus_unit.fail_read(MAPPING_VERSION_ADDRESS, error)
    mock_modbus_unit.holding[MAPPING_VERSION_ADDRESS] = 5 - version
    await poll()

    assert _mapping_issue(hass, entry) == before


async def test_removing_entry_removes_mapping_issue(
    hass, entry, mock_modbus_unit, setup_integration
) -> None:
    """Drop the mapping version issue together with the Wallbox."""
    mock_modbus_unit.holding[MAPPING_VERSION_ADDRESS] = 3
    await setup_integration()

    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()

    assert _mapping_issue(hass, entry) is None
