"""Tests for config-entry setup and unload."""

from contextlib import asynccontextmanager
from datetime import timedelta
from unittest.mock import patch

from conftest import HOST, RecordingMockModbusUnit
from homeassistant.config_entries import SOURCE_DHCP, ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_SCAN_INTERVAL, STATE_UNAVAILABLE
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from homeassistant.util import dt as dt_util
from modbus_connection import ModbusTcpParams
from modbus_connection.encode import encode_string
from modbus_connection.mock import MockModbusConnection
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.kathrein_wallbox import CONFIG_SCHEMA, config_flow
from custom_components.kathrein_wallbox.const import (
    CONF_PROXY_HOST,
    CONF_PROXY_PORT,
    DOMAIN,
    EXPECTED_MAPPING_VERSION,
)
from custom_components.kathrein_wallbox.model import (
    MAPPING_VERSION_ADDRESS,
    SERIAL_ADDRESS,
    SERIAL_REGISTER_COUNT,
)

CHARGING_STATE_ADDRESS = 0x0060
NEW_HOST = "192.0.2.20"
# One entity of each platform.
PLATFORM_ENTITIES = (
    ("sensor", "charging_state"),
    ("binary_sensor", "ems_control"),
    ("number", "ems_charging_current"),
    ("select", "ems_relay_matrix"),
)


def test_config_schema_accepts_empty_config() -> None:
    """Declare the integration as config-entry-only to Hassfest."""
    assert CONFIG_SCHEMA({}) == {}


async def test_setup_entry_initializes_coordinator_before_platforms(
    hass, entry, mock_modbus_unit, setup_integration, state_of
) -> None:
    """Show the first refresh on every platform and keep the selected interval."""
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_SCAN_INTERVAL: 20}
    )
    mock_modbus_unit.holding[CHARGING_STATE_ADDRESS] = 4

    await setup_integration()

    assert entry.state is ConfigEntryState.LOADED
    assert state_of("sensor", "charging_state") == "charging_active"
    for platform, key in PLATFORM_ENTITIES:
        assert state_of(platform, key) != STATE_UNAVAILABLE

    mock_modbus_unit.holding[CHARGING_STATE_ADDRESS] = 1
    start = dt_util.utcnow()
    async_fire_time_changed(hass, start + timedelta(seconds=15))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state_of("sensor", "charging_state") == "charging_active"

    async_fire_time_changed(hass, start + timedelta(seconds=20))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert state_of("sensor", "charging_state") == "ev_connected"


async def test_unload_entry_unloads_all_platforms(
    hass, entry, setup_integration, state_of
) -> None:
    """Unload every platform together with the config entry."""
    await setup_integration()

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.NOT_LOADED
    for platform, key in PLATFORM_ENTITIES:
        assert state_of(platform, key) == STATE_UNAVAILABLE


async def test_swapped_address_is_refused_until_discovery_finds_the_wallbox(
    hass, entry, mock_modbus_unit, monkeypatch, serial
) -> None:
    """Leave a foreign Wallbox alone and follow the own one to its new address."""
    # Both addresses answer with a supported Wallbox, but they have been swapped.
    other_unit = RecordingMockModbusUnit(MockModbusConnection(), 1)
    other_unit.holding[SERIAL_ADDRESS] = encode_string(
        "G0R7654321", length=SERIAL_REGISTER_COUNT
    )
    for unit in (mock_modbus_unit, other_unit):
        unit.holding[MAPPING_VERSION_ADDRESS] = [EXPECTED_MAPPING_VERSION]
    units = {HOST: other_unit, NEW_HOST: mock_modbus_unit}

    @asynccontextmanager
    async def temporary_unit(hass, params, unit_id):
        yield units[params.host]

    monkeypatch.setattr(
        "custom_components.kathrein_wallbox.async_get_unit",
        lambda hass, entry, params, unit_id: units[params.host],
    )
    monkeypatch.setattr(config_flow, "async_get_temporary_unit", temporary_unit)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.error_reason_translation_key == "wrong_wallbox"
    assert not er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert not dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_DHCP},
        data=DhcpServiceInfo(
            ip=NEW_HOST,
            hostname=f"kwb{serial.lower()}",
            macaddress="00d055000001",
        ),
    )
    await hass.async_block_till_done()

    assert result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == NEW_HOST
    assert entry.state is ConfigEntryState.LOADED
    assert er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert other_unit.writes == []


async def test_setup_connects_to_the_wallbox_or_its_proxy(
    hass, entry, mock_modbus_unit, setup_integration
) -> None:
    """Use the host for Modbus unless a proxy is configured."""
    with patch(
        "custom_components.kathrein_wallbox.async_get_unit",
        return_value=mock_modbus_unit,
    ) as get_unit:
        await setup_integration()
        assert get_unit.call_args.args[2] == ModbusTcpParams(host=HOST, port=502)

        hass.config_entries.async_update_entry(
            entry,
            data={
                **entry.data,
                CONF_PROXY_HOST: "proxy.local",
                CONF_PROXY_PORT: 1502,
            },
        )
        await hass.config_entries.async_reload(entry.entry_id)

    assert get_unit.call_args.args[2] == ModbusTcpParams(host="proxy.local", port=1502)
    [device] = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert device.configuration_url == f"http://{HOST}"
