"""Tests for the Kathrein Wallbox config flow."""

from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from http import HTTPStatus
from unittest.mock import Mock, patch

import pytest
from aiohttp import ClientError
from homeassistant.config_entries import (
    SOURCE_DHCP,
    SOURCE_IGNORE,
    SOURCE_USER,
    ConfigEntryDisabler,
    ConfigEntryState,
)
from homeassistant.data_entry_flow import section
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from homeassistant.helpers.translation import async_get_translations
from modbus_connection import ModbusError
from modbus_connection.encode import encode_string
from modbus_connection.mock import MockModbusConnection, MockModbusUnit
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.kathrein_wallbox import model
from custom_components.kathrein_wallbox.const import (
    DEFAULT_UNIT_ID,
    DEVICE_NAME,
    DOMAIN,
    SUPPORTED_MAPPING_VERSIONS,
)
from custom_components.kathrein_wallbox.model import (
    DEVICE_TYPE_ADDRESS,
    MAPPING_VERSION_ADDRESS,
    SERIAL_ADDRESS,
    SERIAL_REGISTER_COUNT,
)

DEVICE_TYPE_REGISTERS = [0x4B57, 0x422D, 0x4143, 0x3131]
OTHER_SERIAL = "G0R7654321"
NO_SECTIONS: dict[str, dict] = {"proxy": {}, "web_interface": {}}
EMPTY_SECTIONS = {
    "proxy": {"proxy_host": None, "proxy_port": None, "unit_id": 0},
    "web_interface": {"password": None},
}
PROXY = {"proxy_host": "proxy.local", "proxy_port": 1502}


def _serve_wallbox(unit: MockModbusUnit) -> MockModbusUnit:
    """Add the identity of a supported Wallbox to the unit."""
    unit.holding[MAPPING_VERSION_ADDRESS] = [SUPPORTED_MAPPING_VERSIONS[-1]]
    unit.holding[DEVICE_TYPE_ADDRESS] = DEVICE_TYPE_REGISTERS
    return unit


def _other_wallbox() -> MockModbusUnit:
    """Return a supported Wallbox with a different serial number."""
    unit = _serve_wallbox(MockModbusUnit(MockModbusConnection(), 1))
    unit.holding[SERIAL_ADDRESS] = encode_string(
        OTHER_SERIAL, length=SERIAL_REGISTER_COUNT
    )
    return unit


def _unreachable_wallbox() -> MockModbusUnit:
    """Return a unit that refuses every request."""
    unit = MockModbusUnit(MockModbusConnection(), 1)
    unit.fail_requests(ModbusError("connection refused"))
    return unit


@pytest.fixture
def unit_ids() -> dict[str, int]:
    """Return the expected unit ID of hosts that are not asked for unit 0."""
    return {}


@pytest.fixture
def wallbox_hosts(unit_ids) -> Iterator[dict[str, MockModbusUnit]]:
    """Serve units by host name through the flow's temporary Modbus unit."""
    hosts: dict[str, MockModbusUnit] = {}

    @asynccontextmanager
    async def temporary_unit(hass, params, unit_id) -> AsyncIterator[MockModbusUnit]:
        port = PROXY["proxy_port"] if params.host == PROXY["proxy_host"] else 502
        assert (params.port, unit_id) == (
            port,
            unit_ids.get(params.host, DEFAULT_UNIT_ID),
        )
        yield hosts[params.host]

    with patch.object(model, "async_get_temporary_unit", temporary_unit):
        yield hosts


@pytest.fixture
def wallbox_unit(mock_modbus_unit, wallbox_hosts) -> MockModbusUnit:
    """Serve a supported Wallbox at the configured host."""
    wallbox_hosts["wallbox.local"] = _serve_wallbox(mock_modbus_unit)
    return mock_modbus_unit


async def test_user_flow_creates_entry_with_the_fixed_wallbox_address(
    hass, enable_custom_integrations, wallbox_unit
) -> None:
    """Store the port and unit ID of the Wallbox and keep control off by default."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "host": "wallbox.local",
            "scan_interval": 20.0,
            **NO_SECTIONS,
        },
    )

    assert result["type"] == "create_entry"
    assert result["title"] == "KWB-AC11"
    assert result["data"] == {
        "host": "wallbox.local",
        "port": 502,
        "unit_id": 0,
    }
    assert result["options"] == {"scan_interval": 20, "allow_control": False}


CONNECTION = {
    "host": "wallbox.local",
    "port": 502,
    "unit_id": 0,
}
HOST_INPUT = {"host": "wallbox.local"}
OPTIONS = {"scan_interval": 20, "allow_control": True}
NEW_CONNECTION = {**CONNECTION, "host": "new-wallbox.local"}


@pytest.fixture
def wallbox_entry(hass, enable_custom_integrations, serial) -> MockConfigEntry:
    """Add a configured Wallbox entry whose setup is not exercised."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=serial,
        data=CONNECTION,
        options=OPTIONS,
        title="Garage links",
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture(autouse=True)
def skip_entry_setup():
    """Avoid loading the integration when a flow reloads its entry."""
    with patch(
        "custom_components.kathrein_wallbox.async_setup_entry", return_value=True
    ):
        yield


@pytest.mark.parametrize("version", SUPPORTED_MAPPING_VERSIONS)
async def test_flows_accept_every_supported_mapping_version(
    hass, wallbox_entry, wallbox_hosts, wallbox_unit, serial, version
) -> None:
    """Reconfigure and follow a moved Wallbox with an older or newer register map."""
    wallbox_unit.holding[MAPPING_VERSION_ADDRESS] = [version]
    wallbox_hosts["new-wallbox.local"] = wallbox_unit
    result = await wallbox_entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": "new-wallbox.local", **NO_SECTIONS}
    )
    assert result["reason"] == "reconfigure_successful"

    wallbox_hosts["new-wallbox.local"] = _unreachable_wallbox()
    wallbox_hosts[DISCOVERED_IP] = wallbox_unit
    await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=_dhcp_info(serial)
    )

    assert wallbox_entry.data == {**CONNECTION, "host": DISCOVERED_IP}


async def test_user_flow_aborts_for_already_configured_wallbox(
    hass, wallbox_entry, wallbox_hosts, wallbox_unit
) -> None:
    """Prevent configuring the same Wallbox twice."""
    wallbox_hosts["new-wallbox.local"] = wallbox_unit
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": "new-wallbox.local", **NO_SECTIONS}
    )

    assert result["type"] == "abort"
    assert result["reason"] == "already_configured"
    assert wallbox_entry.data == CONNECTION


async def test_reconfigure_updates_connection_data(
    hass, wallbox_entry, wallbox_hosts, wallbox_unit
) -> None:
    """Store the new connection settings, keeping options and the user's title."""
    wallbox_hosts["new-wallbox.local"] = wallbox_unit
    result = await wallbox_entry.start_reconfigure_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": "new-wallbox.local", **NO_SECTIONS}
    )

    assert result["type"] == "abort"
    assert result["reason"] == "reconfigure_successful"
    assert wallbox_entry.data == NEW_CONNECTION
    assert wallbox_entry.options == OPTIONS
    assert wallbox_entry.title == "Garage links"


async def test_reconfigure_aborts_for_a_different_wallbox(
    hass, wallbox_entry, wallbox_hosts
) -> None:
    """Refuse to repoint an entry to another Wallbox."""
    wallbox_hosts["new-wallbox.local"] = _other_wallbox()
    result = await wallbox_entry.start_reconfigure_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": "new-wallbox.local", **NO_SECTIONS}
    )

    assert result["type"] == "abort"
    assert result["reason"] == "unique_id_mismatch"
    assert wallbox_entry.data == CONNECTION


def _prefilled(result: dict) -> dict:
    """Return the values a form shows for its fields, including its sections."""

    def _suggested(schema) -> dict:
        return {
            str(key): _suggested(value.schema)
            if isinstance(value, section)
            else (key.description or {}).get("suggested_value")
            for key, value in schema.schema.items()
        }

    return _suggested(result["data_schema"])


def _expanded(result: dict) -> set[str]:
    """Return the sections a form shows opened."""
    return {
        str(key)
        for key, value in result["data_schema"].schema.items()
        if isinstance(value, section) and not value.options["collapsed"]
    }


async def test_user_flow_prefills_the_defaults(
    hass, enable_custom_integrations
) -> None:
    """Show the connection and option fields with their default values."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    assert _prefilled(result) == {
        "host": None,
        "scan_interval": 15,
        "allow_control": False,
        **EMPTY_SECTIONS,
    }


async def test_reconfigure_prefills_the_host(hass, wallbox_entry) -> None:
    """Show the stored host and no proxy for a direct connection."""
    result = await wallbox_entry.start_reconfigure_flow(hass)

    assert _prefilled(result) == {**HOST_INPUT, **EMPTY_SECTIONS}
    assert _expanded(result) == set()


async def test_options_flow_offers_polling_and_control(hass, wallbox_entry) -> None:
    """Leave connection settings to reconfigure and prefill the current options."""
    result = await hass.config_entries.options.async_init(wallbox_entry.entry_id)

    assert result["type"] == "form"
    assert _prefilled(result) == OPTIONS


async def test_options_flow_defaults_for_an_entry_without_options(
    hass, enable_custom_integrations
) -> None:
    """Prefill the default interval and no control for an entry without options."""
    entry = MockConfigEntry(domain=DOMAIN, data=CONNECTION, options={})
    entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)

    assert _prefilled(result) == {"scan_interval": 15, "allow_control": False}


async def test_options_flow_keeps_cleared_fields(hass, wallbox_entry) -> None:
    """Keep the current options for fields submitted empty."""
    result = await hass.config_entries.options.async_init(wallbox_entry.entry_id)

    result = await hass.config_entries.options.async_configure(result["flow_id"], {})

    assert result["type"] == "create_entry"
    assert wallbox_entry.options == OPTIONS


async def test_options_flow_updates_options(hass, wallbox_entry) -> None:
    """Store the new options without touching the connection data."""
    result = await hass.config_entries.options.async_init(wallbox_entry.entry_id)

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"scan_interval": 30.0, "allow_control": False}
    )

    assert result["type"] == "create_entry"
    assert wallbox_entry.options == {"scan_interval": 30, "allow_control": False}
    assert wallbox_entry.data == CONNECTION


@pytest.fixture
def mapping_version() -> int:
    """Report a register map with the target power."""
    return 3


@pytest.fixture
def loaded_entry(hass, wallbox_entry, mapping_version) -> MockConfigEntry:
    """Return the entry of a Wallbox that has been set up."""
    identity = Mock(supports_target_power=mapping_version >= 3)
    wallbox_entry.runtime_data = Mock(device=Mock(identity=identity))
    wallbox_entry.mock_state(hass, ConfigEntryState.LOADED)
    return wallbox_entry


async def test_options_flow_shows_the_control_method(hass, loaded_entry) -> None:
    """Offer the method below the control permission while control is allowed."""
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    assert list(_prefilled(result).items()) == [
        ("scan_interval", 20),
        ("allow_control", True),
        ("control_method", "current_and_phases"),
    ]

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"control_method": "target_power"}
    )

    assert result["type"] == "create_entry"
    assert loaded_entry.options == {**OPTIONS, "control_method": "target_power"}


async def test_options_flow_asks_for_the_method_once_control_is_allowed(
    hass, loaded_entry
) -> None:
    """Ask in a second step and suggest the method chosen before."""
    hass.config_entries.async_update_entry(
        loaded_entry, options={"allow_control": False, "control_method": "target_power"}
    )
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    assert _prefilled(result) == {"scan_interval": 15, "allow_control": False}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"allow_control": True}
    )
    assert result["step_id"] == "control_method"
    assert _prefilled(result) == {"control_method": "target_power"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})

    assert result["type"] == "create_entry"
    assert loaded_entry.options == {
        "scan_interval": 15,
        "allow_control": True,
        "control_method": "target_power",
    }


@pytest.mark.parametrize("mapping_version", [2])
async def test_options_flow_hides_the_method_without_target_power(
    hass, loaded_entry
) -> None:
    """Offer no choice for a register map that only has current and phases."""
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)

    assert _prefilled(result) == OPTIONS


@pytest.mark.parametrize(
    ("version", "allow_control", "asks"),
    [(3, True, True), (3, False, False), (2, True, False)],
)
async def test_user_flow_asks_for_the_control_method(
    hass, enable_custom_integrations, wallbox_unit, version, allow_control, asks
) -> None:
    """Ask only if control is allowed and the Wallbox offers both methods."""
    wallbox_unit.holding[MAPPING_VERSION_ADDRESS] = [version]
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {**HOST_INPUT, "allow_control": allow_control, **NO_SECTIONS},
    )
    options = {"scan_interval": 15, "allow_control": allow_control}
    if asks:
        assert result["step_id"] == "control_method"
        assert _prefilled(result) == {"control_method": "current_and_phases"}
        options["control_method"] = "target_power"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"control_method": "target_power"}
        )

    assert result["type"] == "create_entry"
    assert result["data"] == CONNECTION
    assert result["options"] == options


def _report_wrong_mapping(unit: MockModbusUnit) -> None:
    unit.holding[MAPPING_VERSION_ADDRESS] = [SUPPORTED_MAPPING_VERSIONS[-1] + 1]


def _report_no_serial(unit: MockModbusUnit) -> None:
    unit.holding[SERIAL_ADDRESS] = [0] * SERIAL_REGISTER_COUNT


def _fail_requests(unit: MockModbusUnit) -> None:
    unit.fail_requests(ModbusError("connection refused"))


def _fail_to_connect(unit: MockModbusUnit) -> None:
    unit.fail_requests(HomeAssistantError("connection failed"))


def _repair(unit: MockModbusUnit, serial: str) -> None:
    unit.fail_requests(None)
    unit.holding[MAPPING_VERSION_ADDRESS] = [SUPPORTED_MAPPING_VERSIONS[-1]]
    unit.holding[SERIAL_ADDRESS] = encode_string(serial, length=SERIAL_REGISTER_COUNT)


DEVICE_FAILURES = pytest.mark.parametrize(
    ("break_device", "expected_error"),
    [
        (_report_wrong_mapping, "unsupported_device"),
        (_report_no_serial, "unsupported_device"),
        (_fail_requests, "cannot_connect"),
        (_fail_to_connect, "cannot_connect"),
    ],
)


async def test_user_flow_reads_the_device_identity(
    hass, enable_custom_integrations, wallbox_unit, serial
) -> None:
    """Use the serial as unique ID and the reported device type as title."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**HOST_INPUT, **NO_SECTIONS}
    )

    assert result["type"] == "create_entry"
    assert result["title"] == "KWB-AC11"
    assert result["result"].unique_id == serial


async def test_user_flow_falls_back_to_the_default_title(
    hass, enable_custom_integrations, wallbox_unit
) -> None:
    """Name the entry generically when the device reports no type."""
    del wallbox_unit.holding[DEVICE_TYPE_ADDRESS]
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**HOST_INPUT, **NO_SECTIONS}
    )

    assert result["type"] == "create_entry"
    assert result["title"] == DEVICE_NAME


@DEVICE_FAILURES
async def test_user_flow_recovers_after_device_error(
    hass,
    enable_custom_integrations,
    wallbox_unit,
    serial,
    break_device: Callable[[MockModbusUnit], None],
    expected_error: str,
) -> None:
    """Show the error, then create the entry once the device answers correctly."""
    break_device(wallbox_unit)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**HOST_INPUT, **NO_SECTIONS}
    )
    assert result["type"] == "form"
    assert result["errors"] == {"base": expected_error}

    _repair(wallbox_unit, serial)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**HOST_INPUT, **NO_SECTIONS}
    )

    assert result["type"] == "create_entry"
    assert result["result"].unique_id == serial


@DEVICE_FAILURES
async def test_reconfigure_recovers_after_device_error(
    hass,
    enable_custom_integrations,
    wallbox_unit,
    serial,
    break_device: Callable[[MockModbusUnit], None],
    expected_error: str,
) -> None:
    """Show the error, then update the entry once the device answers correctly."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=serial,
        data={**CONNECTION, "host": "old-wallbox.local"},
        options=OPTIONS,
        title="Kathrein",
    )
    entry.add_to_hass(hass)
    break_device(wallbox_unit)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**HOST_INPUT, **NO_SECTIONS}
    )
    assert result["type"] == "form"
    assert result["errors"] == {"base": expected_error}

    _repair(wallbox_unit, serial)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**HOST_INPUT, **NO_SECTIONS}
    )

    assert result["type"] == "abort"
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == CONNECTION
    assert entry.title == "Kathrein"


DISCOVERED_IP = "192.0.2.20"


def _dhcp_info(serial: str) -> DhcpServiceInfo:
    return DhcpServiceInfo(
        ip=DISCOVERED_IP, hostname=f"kwb{serial.lower()}", macaddress="00d055000001"
    )


async def test_dhcp_discovery_creates_entry_after_confirmation(
    hass, enable_custom_integrations, wallbox_hosts, mock_modbus_unit, serial
) -> None:
    """Read the discovered address and keep control off by default."""
    wallbox_hosts[DISCOVERED_IP] = _serve_wallbox(mock_modbus_unit)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=_dhcp_info(serial)
    )
    assert result["type"] == "form"
    assert result["step_id"] == "dhcp_confirm"
    assert result["description_placeholders"] == {"host": DISCOVERED_IP}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**NO_SECTIONS}
    )

    assert result["type"] == "create_entry"
    assert result["result"].unique_id == serial
    assert result["data"] == {"host": DISCOVERED_IP, "port": 502, "unit_id": 0}
    assert result["options"] == {"scan_interval": 15, "allow_control": False}


@pytest.mark.parametrize(
    ("stored_host_unit", "discovered_ip_unit", "expected_host"),
    [
        (_unreachable_wallbox, None, DISCOVERED_IP),
        (None, None, "wallbox.local"),
        (_unreachable_wallbox, _unreachable_wallbox, "wallbox.local"),
        (_unreachable_wallbox, _other_wallbox, "wallbox.local"),
    ],
    ids=["moved", "stored-host-answers", "no-answer-at-ip", "other-wallbox-at-ip"],
)
async def test_dhcp_discovery_updates_address_only_after_a_move(
    hass,
    wallbox_entry,
    wallbox_hosts,
    mock_modbus_unit,
    serial,
    stored_host_unit: Callable[[], MockModbusUnit] | None,
    discovered_ip_unit: Callable[[], MockModbusUnit] | None,
    expected_host: str,
) -> None:
    """Keep a working host such as a Modbus proxy and follow only a moved Wallbox."""
    wallbox = _serve_wallbox(mock_modbus_unit)
    wallbox_hosts["wallbox.local"] = stored_host_unit() if stored_host_unit else wallbox
    wallbox_hosts[DISCOVERED_IP] = (
        discovered_ip_unit() if discovered_ip_unit else wallbox
    )

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=_dhcp_info(serial)
    )

    assert result["type"] == "abort"
    assert result["reason"] == "already_configured"
    assert wallbox_entry.data == {**CONNECTION, "host": expected_host}


async def test_dhcp_confirmation_reports_validation_errors(
    hass, enable_custom_integrations, wallbox_hosts, serial
) -> None:
    """Keep the confirmation form open when the Wallbox cannot be read."""
    wallbox_hosts[DISCOVERED_IP] = _unreachable_wallbox()
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=_dhcp_info(serial)
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**NO_SECTIONS}
    )

    assert result["type"] == "form"
    assert result["errors"] == {"base": "cannot_connect"}


async def test_user_flow_adds_a_discovered_wallbox_at_another_host(
    hass, enable_custom_integrations, wallbox_unit, serial
) -> None:
    """Let manual setup, such as through a proxy, take over an open discovery."""
    await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=_dhcp_info(serial)
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**HOST_INPUT, **NO_SECTIONS}
    )

    assert result["type"] == "create_entry"
    [entry] = hass.config_entries.async_entries(DOMAIN)
    assert entry.data == CONNECTION
    assert hass.config_entries.flow.async_progress_by_handler(DOMAIN) == []


async def _async_ignore_discovery(hass, serial: str):
    """Discover the Wallbox and ignore it, as the "Ignore" button does."""
    await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=_dhcp_info(serial)
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_IGNORE},
        data={"unique_id": serial, "title": "Wallbox"},
    )
    return result["result"]


async def test_dhcp_discovery_leaves_an_ignored_wallbox_alone(
    hass, enable_custom_integrations, wallbox_unit, serial
) -> None:
    """Abort without reading or changing an ignored entry."""
    entry = await _async_ignore_discovery(hass, serial)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=_dhcp_info(serial)
    )

    assert result["type"] == "abort"
    assert result["reason"] == "already_configured"
    assert hass.config_entries.async_entries(DOMAIN) == [entry]
    assert entry.source == SOURCE_IGNORE
    assert entry.data == {}
    assert hass.config_entries.flow.async_progress_by_handler(DOMAIN) == []


async def test_user_flow_adds_an_ignored_wallbox(
    hass, enable_custom_integrations, wallbox_unit, serial
) -> None:
    """Let manual setup replace the ignored entry."""
    await _async_ignore_discovery(hass, serial)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**HOST_INPUT, **NO_SECTIONS}
    )

    assert result["type"] == "create_entry"
    [entry] = hass.config_entries.async_entries(DOMAIN)
    assert entry.source == SOURCE_USER
    assert entry.data == CONNECTION


async def test_dhcp_discovery_follows_a_moved_disabled_wallbox(
    hass, enable_custom_integrations, wallbox_hosts, mock_modbus_unit, serial
) -> None:
    """Update the address of a disabled entry without enabling it."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=serial,
        data=CONNECTION,
        disabled_by=ConfigEntryDisabler.USER,
    )
    entry.add_to_hass(hass)

    wallbox_hosts["wallbox.local"] = _unreachable_wallbox()
    wallbox_hosts[DISCOVERED_IP] = _serve_wallbox(mock_modbus_unit)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=_dhcp_info(serial)
    )

    assert result["reason"] == "already_configured"
    assert entry.data == {**CONNECTION, "host": DISCOVERED_IP}
    assert entry.disabled_by is ConfigEntryDisabler.USER


@pytest.fixture
def proxy_entry(hass, enable_custom_integrations, serial) -> MockConfigEntry:
    """Add a Wallbox entry that uses a Modbus proxy."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=serial,
        data={**CONNECTION, **PROXY, "meter_detected": True},
        options=OPTIONS,
    )
    entry.add_to_hass(hass)
    return entry


async def test_user_flow_reads_the_wallbox_only_through_the_proxy(
    hass, enable_custom_integrations, wallbox_hosts, mock_modbus_unit, serial
) -> None:
    """Store host and proxy side by side without connecting to the host."""
    wallbox_hosts[PROXY["proxy_host"]] = _serve_wallbox(mock_modbus_unit)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**HOST_INPUT, **NO_SECTIONS, "proxy": PROXY}
    )

    assert result["type"] == "create_entry"
    assert result["result"].unique_id == serial
    assert result["data"] == {**CONNECTION, **PROXY}


async def test_user_flow_uses_the_unit_id_of_the_proxy(
    hass, enable_custom_integrations, wallbox_hosts, unit_ids, mock_modbus_unit
) -> None:
    """Store whole numbers for a proxy that expects another unit ID."""
    wallbox_hosts[PROXY["proxy_host"]] = _serve_wallbox(mock_modbus_unit)
    unit_ids[PROXY["proxy_host"]] = 5
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            **HOST_INPUT,
            **NO_SECTIONS,
            "proxy": {**PROXY, "proxy_port": 1502.0, "unit_id": 5.0},
        },
    )

    assert result["type"] == "create_entry"
    assert result["data"] == {**CONNECTION, **PROXY, "unit_id": 5}


@pytest.mark.parametrize("source", ["user", "dhcp", "reconfigure"])
async def test_forms_keep_the_input_after_an_error(
    hass, wallbox_entry, wallbox_hosts, source
) -> None:
    """Show the entered values again, so a retry does not skip the proxy."""
    wallbox_hosts[PROXY["proxy_host"]] = _unreachable_wallbox()
    user_input = {
        "host": "new-wallbox.local",
        "scan_interval": 30,
        "allow_control": True,
        "proxy": {**PROXY, "unit_id": 0},
        "web_interface": {"password": "typed"},
    }
    if source == "dhcp":
        del user_input["host"]
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_DHCP}, data=_dhcp_info(OTHER_SERIAL)
        )
    elif source == "reconfigure":
        del user_input["scan_interval"], user_input["allow_control"]
        result = await wallbox_entry.start_reconfigure_flow(hass)
    else:
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input
    )

    assert result["errors"] == {"base": "cannot_connect"}
    assert _prefilled(result) == user_input
    assert _expanded(result) == {"proxy", "web_interface"}


async def test_dhcp_confirmation_accepts_a_proxy(
    hass, enable_custom_integrations, wallbox_hosts, mock_modbus_unit, serial
) -> None:
    """Keep the discovered address as host when a proxy is entered."""
    wallbox_hosts[PROXY["proxy_host"]] = _serve_wallbox(mock_modbus_unit)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=_dhcp_info(serial)
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**NO_SECTIONS, "proxy": PROXY}
    )

    assert result["type"] == "create_entry"
    assert result["data"] == {**CONNECTION, **PROXY, "host": DISCOVERED_IP}


@pytest.mark.parametrize(
    ("proxy", "address"),
    [
        ({}, "wallbox.local:502 (direct, unit ID 0)"),
        (PROXY, "proxy.local:1502 (Modbus proxy, unit ID 0)"),
    ],
    ids=["direct", "proxy"],
)
async def test_failed_setup_logs_the_address_in_use(
    hass, enable_custom_integrations, wallbox_hosts, caplog, proxy, address
) -> None:
    """Name the address and the root cause, as a Modbus error may not contain them."""
    error = ModbusError("could not connect")
    error.__cause__ = ConnectionRefusedError("refused")
    unit = wallbox_hosts[address.split(":")[0]] = _unreachable_wallbox()
    unit.fail_requests(error)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**HOST_INPUT, **NO_SECTIONS, "proxy": proxy}
    )

    assert result["errors"] == {"base": "cannot_connect"}
    expected = f"at {address}: could not connect [ConnectionRefusedError('refused')]"
    assert expected in caplog.text


@pytest.mark.parametrize(
    ("break_device", "expected_log"),
    [
        (
            _report_wrong_mapping,
            f"mapping version {SUPPORTED_MAPPING_VERSIONS[-1] + 1}, "
            "model 'KWB-AC11', serial number present",
        ),
        (
            _report_no_serial,
            f"mapping version {SUPPORTED_MAPPING_VERSIONS[-1]}, "
            "model 'KWB-AC11', serial number missing",
        ),
    ],
)
async def test_unsupported_device_is_logged_without_its_serial(
    hass,
    enable_custom_integrations,
    wallbox_unit,
    serial,
    caplog,
    break_device,
    expected_log,
) -> None:
    """Log what the device reports, but never the serial number itself."""
    break_device(wallbox_unit)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    await hass.config_entries.flow.async_configure(
        result["flow_id"], {**HOST_INPUT, **NO_SECTIONS}
    )

    address = "wallbox.local:502 (direct, unit ID 0)"
    assert f"Unsupported device at {address}: {expected_log}" in caplog.text
    assert serial not in caplog.text


@pytest.mark.parametrize("missing", ["proxy_host", "proxy_port"])
async def test_flow_rejects_an_incomplete_proxy(
    hass, wallbox_entry, wallbox_unit, missing: str
) -> None:
    """Ask for host and port instead of ignoring a half-entered proxy."""
    # An emptied text field may arrive as an empty string.
    proxy = {**PROXY, "proxy_host": ""} if missing == "proxy_host" else dict(PROXY)
    if missing == "proxy_port":
        del proxy["proxy_port"]
    result = await wallbox_entry.start_reconfigure_flow(hass)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**HOST_INPUT, **NO_SECTIONS, "proxy": proxy}
    )

    assert result["type"] == "form"
    assert result["errors"] == {"base": "incomplete_proxy"}
    assert wallbox_entry.data == CONNECTION


async def test_reconfigure_shows_a_proxy_host_as_proxy(
    hass, enable_custom_integrations, wallbox_hosts, unit_ids, mock_modbus_unit, serial
) -> None:
    """Keep the address of an entry with the proxy as host while the host changes."""
    unit_ids[PROXY["proxy_host"]] = 5
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=serial,
        data={"host": PROXY["proxy_host"], "port": 1502, "unit_id": 5},
    )
    entry.add_to_hass(hass)
    wallbox_hosts[PROXY["proxy_host"]] = _serve_wallbox(mock_modbus_unit)
    result = await entry.start_reconfigure_flow(hass)
    prefilled = _prefilled(result)
    assert prefilled["host"] == PROXY["proxy_host"]
    assert prefilled["proxy"] == {**PROXY, "unit_id": 5}
    assert _expanded(result) == {"proxy"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {**HOST_INPUT, **NO_SECTIONS, "proxy": prefilled["proxy"]},
    )

    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {**CONNECTION, **PROXY, "unit_id": 5}


async def test_reconfigure_shows_and_keeps_another_unit_id(
    hass, wallbox_entry, wallbox_unit, unit_ids
) -> None:
    """Keep the unit ID of an entry whose host may be a proxy on the default port."""
    unit_ids["wallbox.local"] = 5
    data = {**CONNECTION, "unit_id": 5}
    hass.config_entries.async_update_entry(wallbox_entry, data=data)
    result = await wallbox_entry.start_reconfigure_flow(hass)
    proxy = _prefilled(result)["proxy"]
    assert proxy == {"proxy_host": None, "proxy_port": None, "unit_id": 5}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**HOST_INPUT, **NO_SECTIONS, "proxy": {"unit_id": 5}}
    )

    assert result["reason"] == "reconfigure_successful"
    assert wallbox_entry.data == data


async def test_reconfigure_prefills_and_removes_the_proxy(
    hass, proxy_entry, wallbox_unit
) -> None:
    """Connect directly once the proxy address is cleared, keeping other data."""
    hass.config_entries.async_update_entry(
        proxy_entry, data={**proxy_entry.data, "port": 449}
    )
    result = await proxy_entry.start_reconfigure_flow(hass)
    assert _prefilled(result) == {
        **HOST_INPUT,
        **EMPTY_SECTIONS,
        "proxy": {**PROXY, "unit_id": 0},
    }
    assert _expanded(result) == {"proxy"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**HOST_INPUT, **NO_SECTIONS, "proxy": {"unit_id": 0}}
    )

    assert result["reason"] == "reconfigure_successful"
    assert proxy_entry.data == {**CONNECTION, "meter_detected": True}


@pytest.mark.parametrize("proxy_unit", [_other_wallbox, _unreachable_wallbox])
@pytest.mark.parametrize(
    ("moved", "expected_host"), [(True, DISCOVERED_IP), (False, "wallbox.local")]
)
async def test_dhcp_discovery_follows_the_wallbox_behind_a_proxy(
    hass,
    proxy_entry,
    wallbox_hosts,
    mock_modbus_unit,
    serial,
    proxy_unit: Callable[[], MockModbusUnit],
    moved: bool,
    expected_host: str,
) -> None:
    """Check the Wallbox directly, whatever the proxy answers, and keep the proxy."""
    wallbox = _serve_wallbox(mock_modbus_unit)
    wallbox_hosts[PROXY["proxy_host"]] = proxy_unit()
    wallbox_hosts["wallbox.local"] = _unreachable_wallbox() if moved else wallbox
    wallbox_hosts[DISCOVERED_IP] = wallbox

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=_dhcp_info(serial)
    )

    assert result["reason"] == "already_configured"
    assert proxy_entry.data == {
        **CONNECTION,
        **PROXY,
        "meter_detected": True,
        "host": expected_host,
    }


# The password needs escaping in a URL, where the Wallbox expects it.
CREDENTIALS = {"password": "p&ss +%ä"}
NEW_CREDENTIALS = {"password": "new-password"}
ACCEPTED = '{"login": {"token": "secret-token"}}'
REJECTED = '{"login": {"status": "parameter", "token": ""}}'
LOCKED = '{"login": {"status": "locked", "token": ""}}'


def _serve_login(aioclient_mock, credentials: dict, text: str = ACCEPTED, **kwargs):
    """Answer a login with exactly these credentials as text/html, like the Wallbox."""
    aioclient_mock.get(
        "https://wallbox.local/wallbox/login.php",
        params={
            "action": "login",
            "account": "operator",
            "pass": credentials["password"],
        },
        text=text,
        headers={"Content-Type": "text/html; charset=UTF-8"},
        **kwargs,
    )


@pytest.fixture
def web_entry(hass, enable_custom_integrations, serial) -> MockConfigEntry:
    """Add a Wallbox entry with stored web interface credentials."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=serial,
        data={**CONNECTION, **CREDENTIALS},
        options=OPTIONS,
    )
    entry.add_to_hass(hass)
    return entry


async def _async_reconfigure(hass, entry, user_input: dict) -> dict:
    result = await entry.start_reconfigure_flow(hass)
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {**HOST_INPUT, **NO_SECTIONS, **user_input}
    )


async def test_user_flow_tests_and_stores_the_credentials(
    hass, enable_custom_integrations, wallbox_unit, aioclient_mock
) -> None:
    """Sign in once and store the credentials, but not the token."""
    _serve_login(aioclient_mock, CREDENTIALS)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**HOST_INPUT, **NO_SECTIONS, "web_interface": CREDENTIALS}
    )

    assert result["type"] == "create_entry"
    assert result["data"] == {**CONNECTION, **CREDENTIALS}
    assert aioclient_mock.call_count == 1


@pytest.mark.parametrize(
    ("answer", "expected_error", "reason"),
    [
        ({"text": REJECTED}, "invalid_auth", "password rejected"),
        ({"text": LOCKED}, "web_login_locked", "login locked"),
        ({"text": "<html></html>"}, "web_cannot_connect", "unexpected answer"),
        ({"text": "[]"}, "web_cannot_connect", "unexpected answer"),
        (
            {"text": '{"login": {"token": null}}'},
            "web_cannot_connect",
            "unexpected answer",
        ),
        ({"status": HTTPStatus.NOT_FOUND}, "web_cannot_connect", "HTTP status 404"),
        ({"exc": TimeoutError()}, "web_cannot_connect", "TimeoutError"),
        (
            {"exc": ClientError("https://wallbox.local/?pass=p%26ss secret-token")},
            "web_cannot_connect",
            "ClientError",
        ),
    ],
)
async def test_flow_reports_a_failed_login_without_secrets(
    hass,
    wallbox_entry,
    wallbox_unit,
    aioclient_mock,
    caplog,
    answer,
    expected_error,
    reason,
) -> None:
    """Show the matching error, change nothing and keep secrets out of the log."""
    _serve_login(aioclient_mock, CREDENTIALS, **answer)

    result = await _async_reconfigure(
        hass, wallbox_entry, {"web_interface": CREDENTIALS}
    )

    assert result["type"] == "form"
    assert result["errors"] == {"base": expected_error}
    assert wallbox_entry.data == CONNECTION
    assert aioclient_mock.call_count == 1
    assert f"web interface at wallbox.local: {reason}\n" in caplog.text
    for secret in (CREDENTIALS["password"], "p%26ss", "secret-token"):
        assert secret not in caplog.text


async def test_reconfigure_does_not_send_the_password_to_another_wallbox(
    hass, proxy_entry, wallbox_hosts, mock_modbus_unit, aioclient_mock
) -> None:
    """Refuse credentials if host and proxy lead to different Wallboxes."""
    wallbox_hosts[PROXY["proxy_host"]] = _serve_wallbox(mock_modbus_unit)
    wallbox_hosts["wallbox.local"] = _other_wallbox()

    result = await _async_reconfigure(
        hass, proxy_entry, {"proxy": PROXY, "web_interface": CREDENTIALS}
    )

    assert result["errors"] == {"base": "web_other_wallbox"}
    assert aioclient_mock.call_count == 0


async def test_reconfigure_accepts_a_host_without_a_second_modbus_connection(
    hass, proxy_entry, wallbox_hosts, mock_modbus_unit, aioclient_mock
) -> None:
    """Sign in although the Wallbox answers Modbus only through the proxy."""
    wallbox_hosts[PROXY["proxy_host"]] = _serve_wallbox(mock_modbus_unit)
    wallbox_hosts["wallbox.local"] = _unreachable_wallbox()
    _serve_login(aioclient_mock, CREDENTIALS)

    result = await _async_reconfigure(
        hass, proxy_entry, {"proxy": PROXY, "web_interface": CREDENTIALS}
    )

    assert result["reason"] == "reconfigure_successful"
    assert proxy_entry.data.items() >= CREDENTIALS.items()


async def test_reconfigure_never_shows_and_keeps_the_password(
    hass, web_entry, wallbox_unit, aioclient_mock
) -> None:
    """Keep an empty password without another login if the host stays the same."""
    result = await web_entry.start_reconfigure_flow(hass)
    assert _prefilled(result)["web_interface"] == {
        "password": None,
        "remove_password": None,
    }

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**HOST_INPUT, **NO_SECTIONS}
    )

    assert result["reason"] == "reconfigure_successful"
    assert web_entry.data == {**CONNECTION, **CREDENTIALS}
    assert aioclient_mock.call_count == 0


async def test_reconfigure_removes_the_password(
    hass, web_entry, wallbox_unit, aioclient_mock
) -> None:
    """Delete the password on request."""
    result = await _async_reconfigure(
        hass, web_entry, {"web_interface": {"remove_password": True}}
    )

    assert result["reason"] == "reconfigure_successful"
    assert web_entry.data == CONNECTION
    assert aioclient_mock.call_count == 0


async def test_reauth_replaces_rejected_credentials(
    hass, web_entry, wallbox_unit, aioclient_mock
) -> None:
    """Ask again after a rejected login and store the accepted credentials."""
    _serve_login(aioclient_mock, CREDENTIALS, REJECTED)
    _serve_login(aioclient_mock, NEW_CREDENTIALS)
    result = await web_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    assert _prefilled(result) == {"password": None}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], CREDENTIALS
    )
    assert result["errors"] == {"base": "invalid_auth"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], NEW_CREDENTIALS
    )
    assert result["reason"] == "reauth_successful"
    assert web_entry.data == {**CONNECTION, **NEW_CREDENTIALS}


def _form_text_keys(schema) -> Iterator[str]:
    """Yield the text keys the frontend looks up for the fields and sections."""
    for name, field in schema.schema.items():
        if isinstance(field, section):
            yield f"sections.{name}.name"
            yield f"sections.{name}.description"
            for key in _form_text_keys(field.schema):
                yield f"sections.{name}.{key}"
        else:
            yield f"data.{name}"
            yield f"data_description.{name}"


async def test_home_assistant_delivers_the_texts_of_every_form(
    hass, web_entry, serial
) -> None:
    """Serve a name and a description for each field and section on every form."""
    flows = hass.config_entries.flow
    forms = {
        "config": [
            await flows.async_init(
                DOMAIN, context={"source": SOURCE_DHCP}, data=_dhcp_info(OTHER_SERIAL)
            ),
            await flows.async_init(DOMAIN, context={"source": SOURCE_USER}),
            await web_entry.start_reconfigure_flow(hass),
            await web_entry.start_reauth_flow(hass),
        ],
        "options": [await hass.config_entries.options.async_init(web_entry.entry_id)],
    }

    for category, results in forms.items():
        texts = await async_get_translations(hass, "de", category, [DOMAIN])
        for form in results:
            prefix = f"component.{DOMAIN}.{category}.step.{form['step_id']}"
            keys = [f"{prefix}.{key}" for key in _form_text_keys(form["data_schema"])]
            assert keys
            assert [key for key in keys if not texts.get(key)] == []
