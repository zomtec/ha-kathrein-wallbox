"""Tests for pausing the charging current while the phases switch."""

import asyncio
from datetime import timedelta

import pytest
from homeassistant.components.number import (
    ATTR_VALUE,
    DOMAIN as NUMBER_DOMAIN,
    SERVICE_SET_VALUE,
)
from homeassistant.components.select import (
    ATTR_OPTION,
    DOMAIN as SELECT_DOMAIN,
    SERVICE_SELECT_OPTION,
)
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util
from modbus_connection import ModbusError
from modbus_connection.encode import encode_float32
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.kathrein_wallbox import coordinator as coordinator_module
from custom_components.kathrein_wallbox.const import DOMAIN

EMS_CONTROL = 0x00A0
RELAY_MATRIX = 0x00A1
CHARGING_CURRENT = 0x00A2
TIMEOUT_PERIOD = 0x00A3
GRANTED_POWER = 0x0066
VOLTAGE_L1 = 0x0030
CURRENT_ADDRESSES = (0x0036, 0x0038, 0x003A)

ENABLE_EMS = (EMS_CONTROL, [0x8000])
PAUSE = (CHARGING_CURRENT, [0])
TO_PHASE_1 = (RELAY_MATRIX, [1])
TO_THREE_PHASES = (RELAY_MATRIX, [7])
SETPOINT = 13000
RESTORE = (CHARGING_CURRENT, [SETPOINT])
FULL_SWITCH = [ENABLE_EMS, PAUSE, TO_PHASE_1, RESTORE]


@pytest.fixture(autouse=True)
def short_wait(monkeypatch: pytest.MonkeyPatch) -> float:
    """Shorten the waits of a phase switch and return the maximum wait."""
    monkeypatch.setattr(coordinator_module, "PHASE_SWITCH_MAX_WAIT_S", 0.05)
    monkeypatch.setattr(coordinator_module, "PHASE_SWITCH_CHECK_INTERVAL_S", 0.001)
    monkeypatch.setattr(coordinator_module, "RESTORE_RETRY_INTERVAL_S", 0.01)
    monkeypatch.setattr(coordinator_module, "RESTORE_RETRY_WINDOW_S", 0.05)
    return 0.05


@pytest.fixture
def charging(mock_modbus_unit) -> None:
    """Report EMS control on, three phases and a charging current setpoint."""
    mock_modbus_unit.holding[EMS_CONTROL] = 0x8000
    mock_modbus_unit.holding[RELAY_MATRIX] = 7
    mock_modbus_unit.holding[CHARGING_CURRENT] = SETPOINT


@pytest.fixture
def held_wait(monkeypatch: pytest.MonkeyPatch) -> tuple[asyncio.Event, asyncio.Event]:
    """Hold the wait of a phase switch: return its started and release events."""
    started, release = asyncio.Event(), asyncio.Event()

    async def _async_wait(self) -> None:
        started.set()
        await release.wait()

    monkeypatch.setattr(
        coordinator_module.KathreinCoordinator,
        "_async_wait_for_current_to_stop",
        _async_wait,
    )
    return started, release


def _set_meter(unit, *, voltage: float, current: float) -> None:
    unit.holding[VOLTAGE_L1] = encode_float32(voltage)
    for address in CURRENT_ADDRESSES:
        unit.holding[address] = encode_float32(current)


async def _async_select(hass, entity_id_of, option: str = "phase_1") -> None:
    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {
            ATTR_ENTITY_ID: entity_id_of(SELECT_DOMAIN, "ems_relay_matrix"),
            ATTR_OPTION: option,
        },
        blocking=True,
    )


async def _async_action(hass, entry, value: str = "phase_1") -> None:
    device = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)[0]
    await hass.services.async_call(
        DOMAIN,
        "set_relay_matrix",
        {"device_id": device.id, "value": value},
        blocking=True,
    )


async def _async_set_current(hass, entity_id_of, value: float) -> None:
    await hass.services.async_call(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        {
            ATTR_ENTITY_ID: entity_id_of(NUMBER_DOMAIN, "ems_charging_current"),
            ATTR_VALUE: value,
        },
        blocking=True,
    )


@pytest.mark.parametrize("source", ["select", "action"])
async def test_switch_pauses_and_restores_the_setpoint(
    hass,
    entry,
    mock_modbus_unit,
    charging,
    setup_integration,
    entity_id_of,
    state_of,
    source,
) -> None:
    """Pause, switch the phases and restore, from the select and the action."""
    await setup_integration()

    if source == "select":
        await _async_select(hass, entity_id_of)
    else:
        await _async_action(hass, entry)

    assert mock_modbus_unit.writes == FULL_SWITCH
    assert state_of(NUMBER_DOMAIN, "ems_charging_current") == "13.0"
    assert state_of(SELECT_DOMAIN, "ems_relay_matrix") == "phase_1"


@pytest.mark.parametrize(
    ("setpoint", "option", "phases"),
    [
        (0, "phase_1", TO_PHASE_1),
        (0xFFFF, "phase_1", TO_PHASE_1),
        (SETPOINT, "three_phases", TO_THREE_PHASES),
    ],
    ids=["paused", "cancelled", "same_phases"],
)
async def test_switch_without_load_writes_only_the_phases(
    hass,
    mock_modbus_unit,
    charging,
    setup_integration,
    entity_id_of,
    setpoint,
    option,
    phases,
) -> None:
    """Write no setpoint while paused or cancelled, or if the phases stay."""
    mock_modbus_unit.holding[CHARGING_CURRENT] = setpoint
    await setup_integration()

    await _async_select(hass, entity_id_of, option)

    assert mock_modbus_unit.writes == [ENABLE_EMS, phases]


async def test_switch_restores_the_setpoint_as_read(
    hass, mock_modbus_unit, charging, setup_integration, entity_id_of
) -> None:
    """Restore a setpoint written by another energy manager since the last poll."""
    await setup_integration()
    mock_modbus_unit.holding[CHARGING_CURRENT] = 6543

    await _async_select(hass, entity_id_of)

    assert mock_modbus_unit.writes[-1] == (CHARGING_CURRENT, [6543])


async def test_switch_with_ems_control_off_ends_like_a_plain_phase_write(
    hass, mock_modbus_unit, charging, setup_integration, entity_id_of
) -> None:
    """Enable EMS control as before and keep the stored setpoint."""
    mock_modbus_unit.holding[EMS_CONTROL] = 0
    await setup_integration()

    await _async_select(hass, entity_id_of)

    assert mock_modbus_unit.writes == FULL_SWITCH


async def test_switch_continues_once_the_meter_shows_no_current(
    hass, monkeypatch, mock_modbus_unit, charging, setup_integration, entity_id_of
) -> None:
    """Switch as soon as every phase current is below 1 A."""
    monkeypatch.setattr(coordinator_module, "PHASE_SWITCH_MAX_WAIT_S", 60)
    _set_meter(mock_modbus_unit, voltage=230.0, current=13.0)
    await setup_integration()
    switch = hass.async_create_task(_async_select(hass, entity_id_of))
    await asyncio.sleep(0.02)
    mock_modbus_unit.holding[CURRENT_ADDRESSES[0]] = encode_float32(0.9)
    await asyncio.sleep(0.02)
    assert mock_modbus_unit.writes == [ENABLE_EMS, PAUSE]

    _set_meter(mock_modbus_unit, voltage=230.0, current=0.9)
    async with asyncio.timeout(5):
        await switch

    assert mock_modbus_unit.writes == FULL_SWITCH


@pytest.mark.parametrize("meter", ["absent", "still_loaded", "dropout", "unreadable"])
async def test_switch_waits_the_full_time_without_proof_of_no_load(
    hass,
    mock_modbus_unit,
    charging,
    setup_integration,
    entity_id_of,
    short_wait,
    meter,
) -> None:
    """Switch after the maximum wait if the meter cannot show that the load is gone."""
    if meter != "absent":
        _set_meter(mock_modbus_unit, voltage=230.0, current=13.0)
    await setup_integration()
    if meter == "dropout":
        _set_meter(mock_modbus_unit, voltage=0.0, current=0.0)
    if meter == "unreadable":
        mock_modbus_unit.fail_read(VOLTAGE_L1, ModbusError("no answer"))
    started = hass.loop.time()

    await _async_select(hass, entity_id_of)

    assert hass.loop.time() - started >= short_wait
    assert mock_modbus_unit.writes == FULL_SWITCH


@pytest.mark.parametrize("failing", [RELAY_MATRIX, CHARGING_CURRENT])
async def test_failed_switch_reports_the_error(
    hass,
    mock_modbus_unit,
    charging,
    setup_integration,
    entity_id_of,
    state_of,
    failing,
) -> None:
    """Report a failed pause or phase write and leave the setpoint in place."""
    await setup_integration()
    if failing == RELAY_MATRIX:
        mock_modbus_unit.fail_write(RELAY_MATRIX, ModbusError("rejected"))
    else:
        mock_modbus_unit.fail_write(CHARGING_CURRENT, ModbusError("rejected"))

    with pytest.raises(HomeAssistantError) as error:
        await _async_select(hass, entity_id_of)

    assert error.value.translation_key == "write_failed"
    assert mock_modbus_unit.holding[CHARGING_CURRENT] == SETPOINT
    assert state_of(SELECT_DOMAIN, "ems_relay_matrix") == "three_phases"


@pytest.mark.parametrize(
    ("values", "during_wait", "after_switch"),
    [
        ([8], [ENABLE_EMS], [TO_PHASE_1, (CHARGING_CURRENT, [7980])]),
        ([0], [ENABLE_EMS, PAUSE], [TO_PHASE_1]),
        ([8, 0], [ENABLE_EMS, ENABLE_EMS, PAUSE], [TO_PHASE_1]),
        (
            [0, 8],
            [ENABLE_EMS, PAUSE, ENABLE_EMS],
            [TO_PHASE_1, (CHARGING_CURRENT, [7980])],
        ),
    ],
    ids=["current", "pause", "current_then_pause", "pause_then_current"],
)
async def test_setpoint_from_home_assistant_during_the_wait(
    hass,
    mock_modbus_unit,
    charging,
    held_wait,
    setup_integration,
    entity_id_of,
    values,
    during_wait,
    after_switch,
) -> None:
    """Apply the last setpoint: a pause at once, a current after the phases."""
    started, release = held_wait
    await setup_integration()
    switch = hass.async_create_task(_async_select(hass, entity_id_of))
    await started.wait()
    mock_modbus_unit.writes.clear()

    for value in values:
        await _async_set_current(hass, entity_id_of, value)
    assert mock_modbus_unit.writes == during_wait
    release.set()
    await switch

    assert mock_modbus_unit.writes == [*during_wait, *after_switch]


async def test_failed_switch_still_applies_a_new_setpoint(
    hass,
    mock_modbus_unit,
    charging,
    held_wait,
    setup_integration,
    entity_id_of,
) -> None:
    """Write a current set during the wait even if the phase write fails."""
    started, release = held_wait
    await setup_integration()
    mock_modbus_unit.fail_write(RELAY_MATRIX, ModbusError("rejected"))
    switch = hass.async_create_task(_async_select(hass, entity_id_of))
    await started.wait()

    await _async_set_current(hass, entity_id_of, 8)
    release.set()
    with pytest.raises(HomeAssistantError):
        await switch

    assert mock_modbus_unit.holding[CHARGING_CURRENT] == 7980


@pytest.mark.parametrize("operation", ["read", "write"])
async def test_restore_recovers_from_a_short_failure(
    hass,
    mock_modbus_unit,
    charging,
    held_wait,
    setup_integration,
    entity_id_of,
    operation,
) -> None:
    """Try the restore again if the Wallbox fails for a moment."""
    started, release = held_wait
    await setup_integration()
    switch = hass.async_create_task(_async_select(hass, entity_id_of))
    await started.wait()
    fail = getattr(mock_modbus_unit, f"fail_{operation}")
    address = CHARGING_CURRENT if operation == "write" else EMS_CONTROL
    fail(address, ModbusError("no answer"))
    hass.loop.call_later(0.02, fail, address, None)

    release.set()
    await switch

    assert mock_modbus_unit.writes == FULL_SWITCH


async def test_restore_reports_a_lasting_failure(
    hass, mock_modbus_unit, charging, held_wait, setup_integration, entity_id_of
) -> None:
    """Give up after the retry window and report the error."""
    started, release = held_wait
    await setup_integration()
    switch = hass.async_create_task(_async_select(hass, entity_id_of))
    await started.wait()
    mock_modbus_unit.fail_write(CHARGING_CURRENT, ModbusError("rejected"))

    release.set()
    async with asyncio.timeout(5):
        with pytest.raises(HomeAssistantError) as error:
            await switch

    assert error.value.translation_key == "write_failed"
    assert mock_modbus_unit.writes == [ENABLE_EMS, PAUSE, TO_PHASE_1]


async def test_queued_switch_restores_a_setpoint_set_during_the_first(
    hass,
    entry,
    mock_modbus_unit,
    charging,
    held_wait,
    setup_integration,
    entity_id_of,
) -> None:
    """Carry a new current through a second switch waiting for the first."""
    started, release = held_wait
    await setup_integration()
    first = hass.async_create_task(_async_action(hass, entry, "phase_1"))
    await started.wait()
    second = hass.async_create_task(_async_action(hass, entry, "three_phases"))
    await asyncio.sleep(0)

    await _async_set_current(hass, entity_id_of, 8)
    release.set()
    await asyncio.gather(first, second)

    assert mock_modbus_unit.writes[-3:] == [
        PAUSE,
        TO_THREE_PHASES,
        (CHARGING_CURRENT, [7980]),
    ]


async def test_setpoint_from_elsewhere_during_the_wait_wins(
    hass, mock_modbus_unit, charging, held_wait, setup_integration, entity_id_of
) -> None:
    """Keep a setpoint another energy manager wrote to the Wallbox."""
    started, release = held_wait
    await setup_integration()
    switch = hass.async_create_task(_async_select(hass, entity_id_of))
    await started.wait()

    mock_modbus_unit.holding[CHARGING_CURRENT] = 9000
    release.set()
    await switch

    assert mock_modbus_unit.writes[-1] == TO_PHASE_1
    assert mock_modbus_unit.holding[CHARGING_CURRENT] == 9000


async def test_keep_alive_holds_the_pause_during_the_wait(
    hass,
    mock_modbus_unit,
    charging,
    held_wait,
    setup_integration,
    entity_id_of,
    entry,
) -> None:
    """Rewrite 0 A, not the old setpoint, while the switch waits."""
    started, release = held_wait
    mock_modbus_unit.holding[TIMEOUT_PERIOD] = 60
    await setup_integration()
    switch = hass.async_create_task(_async_select(hass, entity_id_of))
    await started.wait()

    await entry.runtime_data._async_keep_alive(None)

    assert mock_modbus_unit.writes == [ENABLE_EMS, PAUSE, PAUSE]
    release.set()
    await switch


async def test_second_switch_ends_with_the_original_setpoint(
    hass,
    entry,
    mock_modbus_unit,
    charging,
    held_wait,
    setup_integration,
) -> None:
    """Run two quick switches in turn: last phases, original setpoint."""
    started, release = held_wait
    await setup_integration()
    first = hass.async_create_task(_async_action(hass, entry, "phase_1"))
    await started.wait()
    second = hass.async_create_task(_async_action(hass, entry, "three_phases"))
    await asyncio.sleep(0)

    release.set()
    await asyncio.gather(first, second)

    assert mock_modbus_unit.writes == [
        *FULL_SWITCH,
        ENABLE_EMS,
        PAUSE,
        TO_THREE_PHASES,
        RESTORE,
    ]


async def test_cancelled_caller_does_not_leave_charging_paused(
    hass, mock_modbus_unit, charging, held_wait, setup_integration, entity_id_of
) -> None:
    """Finish the switch if the calling automation is stopped."""
    started, release = held_wait
    await setup_integration()
    switch = hass.async_create_task(_async_select(hass, entity_id_of))
    await started.wait()

    switch.cancel()
    release.set()
    await hass.async_block_till_done()

    assert mock_modbus_unit.writes == FULL_SWITCH


@pytest.mark.parametrize("ending", ["unload", "stop"])
async def test_unload_and_stop_wait_for_the_switch(
    hass,
    entry,
    mock_modbus_unit,
    charging,
    held_wait,
    setup_integration,
    entity_id_of,
    ending,
) -> None:
    """Restore the setpoint before the entry unloads or Home Assistant stops."""
    started, release = held_wait
    await setup_integration()
    switch = hass.async_create_task(_async_select(hass, entity_id_of))
    await started.wait()

    end = hass.async_create_task(
        hass.config_entries.async_unload(entry.entry_id)
        if ending == "unload"
        else hass.async_stop()
    )
    await asyncio.sleep(0.01)
    assert not end.done()

    release.set()
    async with asyncio.timeout(5):
        await end
    await switch

    assert mock_modbus_unit.writes == FULL_SWITCH


async def _async_pass_settle_time(hass) -> None:
    """Let the delay of the read after a switch pass, but not a polling interval."""
    delay = timedelta(seconds=coordinator_module.PHASE_SWITCH_SETTLE_S + 1)
    async_fire_time_changed(hass, dt_util.utcnow() + delay)
    await hass.async_block_till_done(wait_background_tasks=True)


@pytest.mark.parametrize(("setpoint", "expected"), [(SETPOINT, "9000"), (0, "0")])
async def test_switch_reads_again_only_after_a_pause(
    hass,
    mock_modbus_unit,
    charging,
    setup_integration,
    entity_id_of,
    state_of,
    setpoint,
    expected,
) -> None:
    """Pick up a released power the Wallbox reports late, without waiting a poll."""
    mock_modbus_unit.holding[CHARGING_CURRENT] = setpoint
    mock_modbus_unit.holding[GRANTED_POWER] = 0
    await setup_integration()
    await _async_select(hass, entity_id_of)

    mock_modbus_unit.holding[GRANTED_POWER] = 9000
    await _async_pass_settle_time(hass)

    assert state_of(SENSOR_DOMAIN, "granted_power") == expected


async def test_next_switch_drops_the_pending_read(
    hass,
    mock_modbus_unit,
    charging,
    held_wait,
    setup_integration,
    entity_id_of,
    state_of,
) -> None:
    """Do not read during the pause of the next switch."""
    started, release = held_wait
    mock_modbus_unit.holding[GRANTED_POWER] = 9000
    await setup_integration()
    release.set()
    await _async_select(hass, entity_id_of)
    started.clear()
    release.clear()
    switch = hass.async_create_task(_async_select(hass, entity_id_of, "three_phases"))
    await started.wait()

    mock_modbus_unit.holding[GRANTED_POWER] = 0
    delay = timedelta(seconds=coordinator_module.PHASE_SWITCH_SETTLE_S + 1)
    async_fire_time_changed(hass, dt_util.utcnow() + delay)
    for _ in range(10):
        await asyncio.sleep(0)

    state = state_of(SENSOR_DOMAIN, "granted_power")
    # Released before the assert, so a failure does not leave the switch hanging.
    release.set()
    await switch
    assert state == "9000"


@pytest.mark.parametrize(
    ("fail_phases", "pause", "expected"),
    [(True, False, "9000"), (False, True, "0")],
    ids=["phase_write_fails", "paused_during_the_wait"],
)
async def test_read_after_switch_follows_whether_charging_resumes(
    hass,
    mock_modbus_unit,
    charging,
    held_wait,
    setup_integration,
    entity_id_of,
    state_of,
    fail_phases,
    pause,
    expected,
) -> None:
    """Read again after a failed phase write, but not after a pause."""
    started, release = held_wait
    mock_modbus_unit.holding[GRANTED_POWER] = 0
    await setup_integration()
    if fail_phases:
        mock_modbus_unit.fail_write(RELAY_MATRIX, ModbusError("rejected"))
    switch = hass.async_create_task(_async_select(hass, entity_id_of))
    await started.wait()
    if pause:
        await _async_set_current(hass, entity_id_of, 0)
    release.set()
    if fail_phases:
        with pytest.raises(HomeAssistantError):
            await switch
    else:
        await switch
    await hass.async_block_till_done(wait_background_tasks=True)

    mock_modbus_unit.holding[GRANTED_POWER] = 9000
    await _async_pass_settle_time(hass)

    assert state_of(SENSOR_DOMAIN, "granted_power") == expected
