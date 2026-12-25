"""Tests for privacy-safe Wallbox diagnostics."""

import json

import pytest
from conftest import HOST, SERIAL
from homeassistant.const import CONF_HOST, CONF_PASSWORD
from modbus_connection import (
    IllegalDataAddressError,
    ModbusConnectionError,
    ModbusTimeoutError,
)
from modbus_connection.encode import encode_string
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)

from custom_components.kathrein_wallbox.const import CONF_PROXY_HOST
from custom_components.kathrein_wallbox.diagnostics import _redact_text


def _holding_addresses(diagnostics) -> set[int]:
    return {int(address) for address in diagnostics["registers"]["holding"]}


async def test_diagnostics_of_a_reachable_wallbox(
    hass, hass_client, entry, setup_integration
) -> None:
    """Report settings and every block, without serial registers or host."""
    await setup_integration()

    diagnostics = await get_diagnostics_for_config_entry(hass, hass_client, entry)

    assert diagnostics["entry_state"] == "loaded"
    assert diagnostics["scan_interval_seconds"] == 15
    assert diagnostics["allow_control"] is True
    assert diagnostics["control_method"] == "current_and_phases"
    assert diagnostics["meter_detected"] is False
    assert diagnostics["mapping_version"] == 0
    assert diagnostics["last_update_success"] is True
    assert diagnostics["last_error"] is None
    assert set(diagnostics["register_blocks"].values()) == {"ok"}
    holding = _holding_addresses(diagnostics)
    assert set(range(0x0011, 0x0019)).isdisjoint(holding)
    assert {0x001A, 0x0060, 0x00A0} <= holding
    assert HOST not in json.dumps(diagnostics)
    assert SERIAL not in json.dumps(diagnostics)


async def test_diagnostics_omit_charging_tag_and_session_id(
    hass, hass_client, entry, mock_modbus_unit, setup_integration
) -> None:
    """Keep the authorization tag and session GUID out of the register snapshot."""
    mock_modbus_unit.holding[0x0070] = encode_string("RFID:A07", length=4)
    mock_modbus_unit.holding[0x0088] = encode_string("3659", length=2)
    await setup_integration()

    diagnostics = await get_diagnostics_for_config_entry(hass, hass_client, entry)

    holding = _holding_addresses(diagnostics)
    assert set(range(0x0070, 0x009A)).isdisjoint(holding)
    assert 0x0060 in holding


@pytest.mark.parametrize(
    ("address", "failed_block"),
    [
        (0x0000, "identity"),
        (0x0060, "evse"),
        (0x00A0, "ems_control"),
        (0x0030, "meter"),
        (0x0069, "session_energy"),
    ],
)
@pytest.mark.parametrize("error", [IllegalDataAddressError(), ModbusTimeoutError()])
async def test_diagnostics_keep_the_blocks_that_answer(
    hass,
    hass_client,
    entry,
    mock_modbus_unit,
    setup_integration,
    address,
    failed_block,
    error,
) -> None:
    """One failing block leaves all others in the diagnostics."""
    await setup_integration()
    mock_modbus_unit.fail_read(address, error)

    diagnostics = await get_diagnostics_for_config_entry(hass, hass_client, entry)

    blocks = diagnostics["register_blocks"]
    assert blocks.pop(failed_block).startswith(type(error).__name__)
    # A timeout on the very first read means nothing answers at all.
    stops = failed_block == "identity" and isinstance(error, ModbusTimeoutError)
    assert set(blocks.values()) == {"not read" if stops else "ok"}
    if not stops:
        assert address not in _holding_addresses(diagnostics)


@pytest.mark.parametrize("error_type", [ModbusConnectionError, ModbusTimeoutError])
async def test_diagnostics_of_an_unreachable_wallbox(
    hass, hass_client, entry, mock_modbus_unit, setup_integration, poll, error_type
) -> None:
    """Keep the known values and redact the last error."""
    await setup_integration()
    mock_modbus_unit.fail_requests(
        error_type(f"could not connect to {HOST}:502 ({SERIAL})")
    )
    await poll()

    diagnostics = await get_diagnostics_for_config_entry(hass, hass_client, entry)

    assert diagnostics["last_update_success"] is False
    assert diagnostics["last_error"].startswith(
        f"{error_type.__name__}: could not connect to **REDACTED**:502"
    )
    assert diagnostics["mapping_version"] == 0
    assert diagnostics["last_successful_poll"]["updated"]
    assert diagnostics["registers"] == {}
    blocks = diagnostics["register_blocks"]
    assert blocks.pop("identity").startswith(error_type.__name__)
    assert set(blocks.values()) == {"not read"}
    assert HOST not in json.dumps(diagnostics)
    assert SERIAL not in json.dumps(diagnostics)


async def test_diagnostics_of_a_wallbox_unreachable_at_setup(
    hass, hass_client, entry, mock_modbus_unit
) -> None:
    """Answer from the stored settings while setup is being retried."""
    mock_modbus_unit.fail_requests(
        ModbusConnectionError(f"could not connect to {HOST}:502")
    )
    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    diagnostics = await get_diagnostics_for_config_entry(hass, hass_client, entry)

    assert diagnostics["entry_state"] == "setup_retry"
    assert diagnostics["allow_control"] is True
    assert diagnostics["model"] is None
    assert "**REDACTED**:502" in diagnostics["last_error"]
    assert HOST not in json.dumps(diagnostics)


@pytest.mark.parametrize(
    ("host", "text"),
    [
        ("kwb-garage.lan", "could not connect to KWB-Garage.lan:502"),
        ("kwb-garage.lan", "Connect call failed ('10.0.0.7', 502)"),
        ("kwb-garage.lan", "Connect call failed ('fe80::2d0:55ff:fe00:1%eth0', 502)"),
        ("2001:db8::5", "could not connect to 2001:db8::5:502"),
    ],
)
def test_redact_host_and_addresses(entry, hass, host, text) -> None:
    """Redact host names regardless of case, and IPv4 and IPv6 addresses."""
    hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_HOST: host})

    redacted = _redact_text(entry, text)

    assert "**REDACTED**" in redacted
    for private in ("garage", "10.0.0.7", "fe80", "db8"):
        assert private not in redacted.lower()


def test_redact_proxy_host_that_contains_the_wallbox_host(entry, hass) -> None:
    """Redact both host names completely, even if one is part of the other."""
    hass.config_entries.async_update_entry(
        entry,
        data={**entry.data, CONF_HOST: "garage", CONF_PROXY_HOST: "garage-evcc"},
    )

    assert (
        _redact_text(entry, "garage-evcc:1502 garage:502")
        == "**REDACTED**:1502 **REDACTED**:502"
    )


async def test_diagnostics_omit_the_web_interface_password(
    hass, hass_client, entry, host_unit, setup_integration, aioclient_mock
) -> None:
    """Keep the password out of the diagnostics."""
    aioclient_mock.get(f"https://{HOST}/wallbox/login.php", exc=TimeoutError())
    hass.config_entries.async_update_entry(
        entry,
        data={**entry.data, CONF_PASSWORD: "web-secret"},
    )
    await setup_integration()

    diagnostics = await get_diagnostics_for_config_entry(hass, hass_client, entry)

    # The test helper returns only the part written by this integration.
    assert "web-secret" not in json.dumps(diagnostics)
