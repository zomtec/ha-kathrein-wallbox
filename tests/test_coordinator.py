"""Tests for coordinator polling and optional register blocks."""

import asyncio
import logging
from datetime import timedelta

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from modbus_connection import (
    IllegalDataAddressError,
    ModbusConnectionError,
    ModbusError,
    ModbusTimeoutError,
)
from modbus_connection.encode import encode_float32, encode_uint32
from modbus_connection.mock import MockModbusUnit
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.kathrein_wallbox.const import (
    CONF_METER_DETECTED,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)
from custom_components.kathrein_wallbox.model import (
    SERIAL_ADDRESS,
    SERIAL_REGISTER_COUNT,
)

MAPPING_VERSION_ADDRESS = 0x0000
VOLTAGE_L1_ADDRESS = 0x0030
FREQUENCY_ADDRESS = 0x005E
CHARGING_STATE_ADDRESS = 0x0060
CHARGING_ENERGY_ADDRESS = 0x0069
CHARGING_TAG_INFO_ADDRESS = 0x0070
EMS_CONTROL_ADDRESS = 0x00A0
EMS_CHARGING_CURRENT_ADDRESS = 0x00A2
EMS_TIMEOUT_PERIOD_ADDRESS = 0x00A3


async def test_missing_meter_does_not_fail_wallbox_poll(
    mock_modbus_unit, setup_integration, state_of
) -> None:
    """Keep essential EVSE polling available when the optional meter is absent."""
    mock_modbus_unit.holding[CHARGING_STATE_ADDRESS] = 4
    mock_modbus_unit.fail_read(VOLTAGE_L1_ADDRESS, IllegalDataAddressError())

    await setup_integration()

    assert state_of("sensor", "charging_state") == "charging_active"


def _fail_identity(unit: MockModbusUnit) -> None:
    unit.fail_read(MAPPING_VERSION_ADDRESS, IllegalDataAddressError())


def _report_no_serial(unit: MockModbusUnit) -> None:
    unit.holding[SERIAL_ADDRESS] = [0] * SERIAL_REGISTER_COUNT


def _fail_evse(unit: MockModbusUnit) -> None:
    unit.fail_read(CHARGING_STATE_ADDRESS, IllegalDataAddressError())


@pytest.mark.parametrize(
    ("break_device", "translation_key"),
    [
        (_fail_identity, "update_failed"),
        (_report_no_serial, "missing_serial_number"),
        (_fail_evse, "update_failed"),
    ],
    ids=["identity", "serial", "evse"],
)
async def test_device_failure_retries_setup(
    hass, entry, mock_modbus_unit, break_device, translation_key
) -> None:
    """Retry the setup with a translated reason while the Wallbox cannot be read."""
    break_device(mock_modbus_unit)

    assert not await hass.config_entries.async_setup(entry.entry_id)

    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.error_reason_translation_domain == DOMAIN
    assert entry.error_reason_translation_key == translation_key


async def test_poll_does_not_read_identity_again(
    mock_modbus_unit, setup_integration, poll, state_of
) -> None:
    """Read the identity once during setup, not on every successful poll."""
    await setup_integration()
    mock_modbus_unit.fail_read(MAPPING_VERSION_ADDRESS, IllegalDataAddressError())
    mock_modbus_unit.holding[CHARGING_STATE_ADDRESS] = 4

    await poll()

    assert state_of("sensor", "charging_state") == "charging_active"


async def test_session_energy_failure_recovers_without_losing_meter(
    mock_modbus_unit, setup_integration, enable_entity, poll, state_of
) -> None:
    """Keep meter availability and recover session energy after a read failure."""
    enable_entity("sensor", "charging_energy")
    mock_modbus_unit.holding[VOLTAGE_L1_ADDRESS] = encode_float32(230.0)
    mock_modbus_unit.holding[FREQUENCY_ADDRESS] = encode_float32(50.0)
    mock_modbus_unit.fail_read(CHARGING_ENERGY_ADDRESS, IllegalDataAddressError())
    await setup_integration()

    assert state_of("sensor", "total_active_power") != STATE_UNAVAILABLE
    assert state_of("sensor", "charging_energy") == STATE_UNAVAILABLE

    mock_modbus_unit.fail_read(CHARGING_ENERGY_ADDRESS, None)
    mock_modbus_unit.holding[CHARGING_ENERGY_ADDRESS] = encode_uint32(1500)
    await poll()

    assert state_of("sensor", "total_active_power") != STATE_UNAVAILABLE
    assert state_of("sensor", "charging_energy") == "1500"


async def test_charging_session_failure_keeps_evse_data(
    mock_modbus_unit, setup_integration, enable_entity, poll, state_of
) -> None:
    """Keep EVSE data when the session tag registers fail, and recover later."""
    enable_entity("sensor", "charging_tag")
    mock_modbus_unit.holding[CHARGING_STATE_ADDRESS] = 4
    mock_modbus_unit.fail_read(CHARGING_TAG_INFO_ADDRESS, IllegalDataAddressError())
    await setup_integration()

    assert state_of("sensor", "charging_state") == "charging_active"
    assert state_of("sensor", "charging_tag") == STATE_UNAVAILABLE

    mock_modbus_unit.fail_read(CHARGING_TAG_INFO_ADDRESS, None)
    await poll()

    assert state_of("sensor", "charging_tag") != STATE_UNAVAILABLE


async def test_detected_meter_is_stored_and_never_reported_missing(
    entry, mock_modbus_unit, setup_integration, poll, state_of
) -> None:
    """Keep a detected meter detected when its readings later fail or vanish."""
    mock_modbus_unit.holding[VOLTAGE_L1_ADDRESS] = encode_float32(230.0)
    await setup_integration()

    assert entry.data[CONF_METER_DETECTED] is True
    assert state_of("binary_sensor", "meter_available") == STATE_ON
    assert state_of("sensor", "total_active_power") != STATE_UNAVAILABLE

    mock_modbus_unit.holding[VOLTAGE_L1_ADDRESS] = encode_float32(0.0)
    await poll()

    assert state_of("binary_sensor", "meter_available") == STATE_ON
    assert state_of("sensor", "total_active_power") != STATE_UNAVAILABLE

    mock_modbus_unit.fail_read(VOLTAGE_L1_ADDRESS, IllegalDataAddressError())
    await poll()

    assert entry.data[CONF_METER_DETECTED] is True
    assert state_of("binary_sensor", "meter_available") == STATE_ON
    assert state_of("sensor", "total_active_power") == STATE_UNAVAILABLE


async def test_missing_meter_is_stored_and_not_checked_again(
    entry, mock_modbus_unit, setup_integration, poll, state_of
) -> None:
    """Decide on a missing meter once and ignore later meter readings."""
    await setup_integration()

    assert entry.data[CONF_METER_DETECTED] is False

    mock_modbus_unit.holding[VOLTAGE_L1_ADDRESS] = encode_float32(230.0)
    await poll()

    assert entry.data[CONF_METER_DETECTED] is False
    assert state_of("binary_sensor", "meter_available") == STATE_OFF


async def test_meter_check_waits_for_a_successful_read(
    entry, mock_modbus_unit, setup_integration, poll, state_of
) -> None:
    """Leave the meter undecided while its registers cannot be read."""
    mock_modbus_unit.fail_read(VOLTAGE_L1_ADDRESS, IllegalDataAddressError())
    await setup_integration()

    assert state_of("binary_sensor", "meter_available") == STATE_UNKNOWN
    assert CONF_METER_DETECTED not in entry.data

    mock_modbus_unit.fail_read(VOLTAGE_L1_ADDRESS, None)
    mock_modbus_unit.holding[VOLTAGE_L1_ADDRESS] = encode_float32(230.0)
    await poll()

    assert entry.data[CONF_METER_DETECTED] is True
    assert state_of("binary_sensor", "meter_available") == STATE_ON


@pytest.mark.parametrize(
    ("voltage_before", "voltage_after", "detected"),
    [(230.0, 0.0, True), (0.0, 230.0, True), (0.0, 0.0, False)],
)
async def test_meter_check_after_reload(
    hass,
    entry,
    mock_modbus_unit,
    setup_integration,
    state_of,
    voltage_before,
    voltage_after,
    detected,
) -> None:
    """Keep a stored meter and check again once after a reload without one."""
    mock_modbus_unit.holding[VOLTAGE_L1_ADDRESS] = encode_float32(voltage_before)
    await setup_integration()
    mock_modbus_unit.holding[VOLTAGE_L1_ADDRESS] = encode_float32(voltage_after)

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.data[CONF_METER_DETECTED] is detected
    assert state_of("binary_sensor", "meter_available") == (
        STATE_ON if detected else STATE_OFF
    )


def _integration_logs(caplog) -> list[tuple[int, str]]:
    return [
        (level, message)
        for logger, level, message in caplog.record_tuples
        if logger.startswith(f"custom_components.{DOMAIN}")
    ]


@pytest.mark.parametrize(
    ("address", "subject"),
    [
        (CHARGING_TAG_INFO_ADDRESS, "Charging session registers are"),
        (VOLTAGE_L1_ADDRESS, "Energy meter registers are"),
        (CHARGING_ENERGY_ADDRESS, "Session energy register is"),
    ],
    ids=["charging_session", "meter", "session_energy"],
)
async def test_optional_block_logs_loss_and_return_once(
    mock_modbus_unit, setup_integration, poll, caplog, address, subject
) -> None:
    """Log a lost optional block once as a warning and its return once as info."""
    caplog.set_level(logging.INFO)
    mock_modbus_unit.holding[VOLTAGE_L1_ADDRESS] = encode_float32(230.0)
    await setup_integration()

    mock_modbus_unit.fail_read(address, ModbusError("connection reset"))
    for _ in range(2):
        await poll()
    mock_modbus_unit.fail_read(address, None)
    for _ in range(2):
        await poll()

    assert _integration_logs(caplog) == [
        (logging.WARNING, f"{subject} no longer available: connection reset"),
        (logging.INFO, f"{subject} available again"),
    ]


@pytest.mark.parametrize(
    ("address", "voltage"),
    [
        (CHARGING_TAG_INFO_ADDRESS, 230.0),
        (VOLTAGE_L1_ADDRESS, 230.0),
        (VOLTAGE_L1_ADDRESS, 0.0),
        (CHARGING_ENERGY_ADDRESS, 230.0),
    ],
    ids=["charging_session", "meter", "meter_not_detected", "session_energy"],
)
async def test_optional_block_first_read_is_not_logged(
    mock_modbus_unit, setup_integration, poll, caplog, address, voltage
) -> None:
    """Log nothing when a block or an undetected meter answers for the first time."""
    caplog.set_level(logging.INFO)
    mock_modbus_unit.holding[VOLTAGE_L1_ADDRESS] = encode_float32(voltage)
    mock_modbus_unit.fail_read(address, ModbusError("connection reset"))
    await setup_integration()

    mock_modbus_unit.fail_read(address, None)
    await poll()

    assert _integration_logs(caplog) == []


@pytest.mark.parametrize(
    "address",
    [CHARGING_TAG_INFO_ADDRESS, VOLTAGE_L1_ADDRESS, CHARGING_ENERGY_ADDRESS],
    ids=["charging_session", "meter", "session_energy"],
)
async def test_connection_loss_in_optional_block_fails_poll(
    mock_modbus_unit, setup_integration, poll, state_of, caplog, address
) -> None:
    """Fail the whole poll instead of blaming an optional block for a lost link."""
    caplog.set_level(logging.INFO)
    mock_modbus_unit.holding[VOLTAGE_L1_ADDRESS] = encode_float32(230.0)
    await setup_integration()

    mock_modbus_unit.fail_read(address, ModbusConnectionError("connection reset"))
    await poll()

    assert state_of("sensor", "charging_state") == STATE_UNAVAILABLE
    assert "no longer available" not in caplog.text


async def test_optional_block_timeout_keeps_wallbox_available(
    mock_modbus_unit, setup_integration, enable_entity, poll, state_of
) -> None:
    """Mark only the slow block unavailable once the Wallbox has answered."""
    enable_entity("sensor", "charging_tag")
    await setup_integration()

    mock_modbus_unit.fail_read(CHARGING_TAG_INFO_ADDRESS, ModbusTimeoutError())
    await poll()

    assert state_of("sensor", "charging_state") != STATE_UNAVAILABLE
    assert state_of("sensor", "charging_tag") == STATE_UNAVAILABLE


def _report_ems_setpoint(unit, timeout_s: int, control: int = 0x8000) -> None:
    """Report a 13 A EMS setpoint with the given timeout and control register."""
    unit.holding[EMS_CONTROL_ADDRESS] = control
    unit.holding[EMS_CHARGING_CURRENT_ADDRESS] = 13000
    unit.holding[EMS_TIMEOUT_PERIOD_ADDRESS] = timeout_s


def _setpoint_writes(unit) -> list[list[int]]:
    return [
        values
        for address, values in unit.writes
        if address == EMS_CHARGING_CURRENT_ADDRESS
    ]


async def _async_advance(hass, seconds: float) -> None:
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=seconds))
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize(
    ("timeout_s", "interval_s"), [(60, 30), (30, 15), (8, 5), (6, 5), (2, 5)]
)
async def test_keep_alive_rewrites_setpoint_within_timeout(
    hass, mock_modbus_unit, setup_integration, timeout_s, interval_s
) -> None:
    """Rewrite the setpoint at half the EMS timeout, but at most every 5 s."""
    _report_ems_setpoint(mock_modbus_unit, timeout_s)
    await setup_integration()
    start = dt_util.utcnow()

    async_fire_time_changed(hass, start + timedelta(seconds=interval_s - 1))
    await hass.async_block_till_done()
    assert _setpoint_writes(mock_modbus_unit) == []

    async_fire_time_changed(hass, start + timedelta(seconds=interval_s + 0.5))
    await hass.async_block_till_done()
    assert _setpoint_writes(mock_modbus_unit) == [[13000]]


@pytest.mark.parametrize("setpoint", [6001, 13500])
async def test_keep_alive_rewrites_setpoint_as_read(
    hass, mock_modbus_unit, setup_integration, setpoint
) -> None:
    """Rewrite exactly the setpoint register value, also between whole amperes."""
    _report_ems_setpoint(mock_modbus_unit, 60)
    mock_modbus_unit.holding[EMS_CHARGING_CURRENT_ADDRESS] = setpoint
    await setup_integration()

    await _async_advance(hass, 31)

    assert _setpoint_writes(mock_modbus_unit) == [[setpoint]]


async def test_keep_alive_stops_without_timeout(
    hass, mock_modbus_unit, setup_integration, poll
) -> None:
    """Write nothing once the Wallbox timeout is set to 0 s."""
    _report_ems_setpoint(mock_modbus_unit, 60)
    await setup_integration()
    mock_modbus_unit.holding[EMS_TIMEOUT_PERIOD_ADDRESS] = 0
    await poll()

    await _async_advance(hass, 31)

    assert _setpoint_writes(mock_modbus_unit) == []


async def test_keep_alive_skips_disabled_ems_control(
    hass, mock_modbus_unit, setup_integration
) -> None:
    """Write nothing while EMS control is off."""
    _report_ems_setpoint(mock_modbus_unit, 60, control=0)
    await setup_integration()

    await _async_advance(hass, 31)

    assert _setpoint_writes(mock_modbus_unit) == []


@pytest.mark.parametrize("allow_control", [False])
async def test_keep_alive_needs_control_allowed(
    hass, mock_modbus_unit, setup_integration
) -> None:
    """Write nothing while the user does not allow control by Home Assistant."""
    _report_ems_setpoint(mock_modbus_unit, 60)
    await setup_integration()

    await _async_advance(hass, 31)

    assert _setpoint_writes(mock_modbus_unit) == []


async def _async_set_current(hass, entity_id: str, amperes: int) -> None:
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": entity_id, "value": amperes},
        blocking=True,
    )


def _hold_next_ems_read(monkeypatch, unit) -> tuple[asyncio.Event, asyncio.Event]:
    """Delay the answer to the next EMS read; return "reading" and "release"."""
    reading, release = asyncio.Event(), asyncio.Event()
    read = unit.read_holding_registers

    async def _read(address: int, count: int) -> list[int]:
        values = await read(address, count)
        if address == EMS_CONTROL_ADDRESS and not reading.is_set():
            reading.set()
            await release.wait()
        return values

    monkeypatch.setattr(unit, "read_holding_registers", _read)
    return reading, release


@pytest.mark.parametrize("amperes", [0, 9])
async def test_keep_alive_rewrites_written_setpoint_after_failed_read_back(
    hass, mock_modbus_unit, setup_integration, entity_id_of, amperes
) -> None:
    """Keep the new setpoint, also a pause, when it cannot be read back."""
    _report_ems_setpoint(mock_modbus_unit, 60)
    await setup_integration()
    mock_modbus_unit.fail_read(EMS_CONTROL_ADDRESS, ModbusError("read rejected"))

    await _async_set_current(
        hass, entity_id_of("number", "ems_charging_current"), amperes
    )
    await _async_advance(hass, 31)

    assert _setpoint_writes(mock_modbus_unit) == [[amperes * 1000]] * 2


async def test_keep_alive_during_read_back_rewrites_written_setpoint(
    hass, monkeypatch, mock_modbus_unit, setup_integration, entity_id_of
) -> None:
    """Keep the new setpoint when the timer fires before it was read back."""
    _report_ems_setpoint(mock_modbus_unit, 60)
    await setup_integration()
    reading, release = _hold_next_ems_read(monkeypatch, mock_modbus_unit)

    write = hass.async_create_task(
        _async_set_current(hass, entity_id_of("number", "ems_charging_current"), 0)
    )
    await reading.wait()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    release.set()
    await write
    await hass.async_block_till_done(wait_background_tasks=True)

    assert _setpoint_writes(mock_modbus_unit) == [[0], [0]]


async def test_poll_running_during_write_does_not_restore_old_setpoint(
    hass, monkeypatch, mock_modbus_unit, setup_integration, entity_id_of
) -> None:
    """Ignore the old setpoint of a poll that started before the write."""
    _report_ems_setpoint(mock_modbus_unit, 60)
    await setup_integration()
    reading, release = _hold_next_ems_read(monkeypatch, mock_modbus_unit)
    async_fire_time_changed(hass, dt_util.utcnow() + DEFAULT_SCAN_INTERVAL)
    await reading.wait()

    write = hass.async_create_task(
        _async_set_current(hass, entity_id_of("number", "ems_charging_current"), 0)
    )
    for _ in range(10):
        await asyncio.sleep(0)
    # The held answer is already taken, so only the read-back fails.
    mock_modbus_unit.fail_read(EMS_CONTROL_ADDRESS, ModbusError("read rejected"))
    release.set()
    await write
    await _async_advance(hass, 31)

    assert _setpoint_writes(mock_modbus_unit)[-1] == [0]


async def test_keep_alive_ignores_failed_setpoint_write(
    hass, mock_modbus_unit, setup_integration, entity_id_of
) -> None:
    """Keep the old setpoint when the new one never reached the Wallbox."""
    _report_ems_setpoint(mock_modbus_unit, 60)
    await setup_integration()
    mock_modbus_unit.fail_write(
        EMS_CHARGING_CURRENT_ADDRESS, ModbusError("write rejected")
    )
    with pytest.raises(HomeAssistantError):
        await _async_set_current(
            hass, entity_id_of("number", "ems_charging_current"), 0
        )
    mock_modbus_unit.fail_write(EMS_CHARGING_CURRENT_ADDRESS, None)

    await _async_advance(hass, 31)

    assert _setpoint_writes(mock_modbus_unit) == [[13000]]


async def test_failed_setpoint_write_shows_enabled_ems_control(
    hass, mock_modbus_unit, setup_integration, entity_id_of, state_of
) -> None:
    """Show EMS control as on when only the setpoint write after it failed."""
    await setup_integration()
    mock_modbus_unit.fail_write(
        EMS_CHARGING_CURRENT_ADDRESS, ModbusError("write rejected")
    )

    with pytest.raises(HomeAssistantError):
        await _async_set_current(
            hass, entity_id_of("number", "ems_charging_current"), 8
        )
    await hass.async_block_till_done(wait_background_tasks=True)

    assert state_of("binary_sensor", "ems_control") == STATE_ON


async def test_failed_write_does_not_wait_for_the_read_back(
    hass, monkeypatch, mock_modbus_unit, setup_integration, entity_id_of
) -> None:
    """Report the write error at once, also when the Wallbox no longer answers."""
    await setup_integration()
    reading, release = _hold_next_ems_read(monkeypatch, mock_modbus_unit)
    mock_modbus_unit.fail_write(
        EMS_CONTROL_ADDRESS, ModbusTimeoutError("write timed out")
    )

    async with asyncio.timeout(1):
        with pytest.raises(HomeAssistantError) as raised:
            await _async_set_current(
                hass, entity_id_of("number", "ems_charging_current"), 8
            )
        await reading.wait()

    assert raised.value.translation_placeholders == {"error": "write timed out"}
    # The read-back fails too, which must not surface anywhere but in the states.
    mock_modbus_unit.fail_read(EMS_CONTROL_ADDRESS, ModbusError("read rejected"))
    release.set()
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_keep_alive_follows_setpoint_of_another_system(
    hass, mock_modbus_unit, setup_integration, entity_id_of, poll
) -> None:
    """Rewrite a setpoint written by another system once it has been read."""
    _report_ems_setpoint(mock_modbus_unit, 60)
    await setup_integration()
    await _async_set_current(hass, entity_id_of("number", "ems_charging_current"), 8)
    mock_modbus_unit.holding[EMS_CHARGING_CURRENT_ADDRESS] = 10000
    await poll()

    await _async_advance(hass, 31)

    assert _setpoint_writes(mock_modbus_unit)[-1] == [10000]


async def test_keep_alive_waiting_during_unload_writes_nothing(
    hass, monkeypatch, entry, mock_modbus_unit, setup_integration
) -> None:
    """Drop a keep-alive that waited for a poll while the entry was unloaded."""
    _report_ems_setpoint(mock_modbus_unit, 60)
    await setup_integration()
    reading, release = _hold_next_ems_read(monkeypatch, mock_modbus_unit)
    async_fire_time_changed(hass, dt_util.utcnow() + DEFAULT_SCAN_INTERVAL)
    await reading.wait()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))

    assert await hass.config_entries.async_unload(entry.entry_id)
    release.set()
    await hass.async_block_till_done(wait_background_tasks=True)

    assert _setpoint_writes(mock_modbus_unit) == []


async def test_unload_during_keep_alive_read_writes_nothing(
    hass, monkeypatch, entry, mock_modbus_unit, setup_integration
) -> None:
    """Drop a keep-alive that still read while the entry was unloaded."""
    _report_ems_setpoint(mock_modbus_unit, 60)
    await setup_integration()
    reading, release = _hold_next_ems_read(monkeypatch, mock_modbus_unit)
    keep_alive = hass.async_create_task(
        entry.runtime_data._async_keep_alive(dt_util.utcnow())
    )
    await reading.wait()

    assert await hass.config_entries.async_unload(entry.entry_id)
    release.set()
    await keep_alive

    assert _setpoint_writes(mock_modbus_unit) == []


async def test_keep_alive_does_not_write_to_an_unreachable_wallbox(
    entry, mock_modbus_unit, setup_integration, caplog
) -> None:
    """Wait for one timeout only, so that keep-alives do not pile up."""
    _report_ems_setpoint(mock_modbus_unit, 60)
    await setup_integration()
    mock_modbus_unit.fail_read(EMS_CONTROL_ADDRESS, ModbusTimeoutError("timeout"))

    await entry.runtime_data._async_keep_alive(dt_util.utcnow())

    assert _setpoint_writes(mock_modbus_unit) == []
    assert caplog.text.count("EMS keep-alive write failed") == 1


async def test_unload_during_read_back_does_not_restart_keep_alive(
    hass, monkeypatch, entry, mock_modbus_unit, setup_integration, entity_id_of
) -> None:
    """Leave no keep-alive timer behind when unloading overtakes a read-back."""
    # The test harness fails on any timer that is still scheduled at teardown.
    _report_ems_setpoint(mock_modbus_unit, 60)
    await setup_integration()
    reading, release = _hold_next_ems_read(monkeypatch, mock_modbus_unit)
    write = hass.async_create_task(
        _async_set_current(hass, entity_id_of("number", "ems_charging_current"), 0)
    )
    await reading.wait()

    assert await hass.config_entries.async_unload(entry.entry_id)
    release.set()
    await write
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_keep_alive_survives_write_failure(
    hass, mock_modbus_unit, setup_integration, caplog
) -> None:
    """Log a failed keep-alive write once and keep the timer running."""
    _report_ems_setpoint(mock_modbus_unit, 60)
    await setup_integration()
    mock_modbus_unit.fail_write(
        EMS_CHARGING_CURRENT_ADDRESS, ModbusError("write rejected")
    )

    for seconds in (31, 61):
        await _async_advance(hass, seconds)

    mock_modbus_unit.fail_write(EMS_CHARGING_CURRENT_ADDRESS, None)
    await _async_advance(hass, 91)

    assert caplog.text.count("EMS keep-alive write failed") == 1
    assert _setpoint_writes(mock_modbus_unit) == [[13000]]


async def test_outage_is_logged_once_with_the_address(
    hass, entry, mock_modbus_unit, setup_integration, poll, caplog
) -> None:
    """Name the address and the cause once per outage, not on every poll."""
    await setup_integration()
    caplog.clear()
    caplog.set_level(logging.INFO)
    mock_modbus_unit.fail_requests(ModbusConnectionError("down"))

    await poll()
    await poll()

    address = f"{entry.data['host']}:{entry.data['port']} (direct, unit ID "
    outages = [message for message in caplog.messages if address in message]
    assert len(outages) == 1
    assert "): down" in outages[0]
