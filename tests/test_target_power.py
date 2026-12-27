"""Tests for the EMS target power of register mapping version 3."""

import asyncio
from datetime import timedelta

import pytest
from homeassistant.components.number import (
    ATTR_MAX,
    ATTR_MIN,
    ATTR_VALUE,
    DOMAIN as NUMBER_DOMAIN,
    SERVICE_SET_VALUE,
)
from homeassistant.components.select import (
    ATTR_OPTION,
    DOMAIN as SELECT_DOMAIN,
    SERVICE_SELECT_OPTION,
)
from homeassistant.const import ATTR_ENTITY_ID, STATE_UNKNOWN
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util
from modbus_connection import ModbusConnectionError, ModbusError
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.kathrein_wallbox import coordinator as coordinator_module
from custom_components.kathrein_wallbox.const import (
    CONF_CONTROL_METHOD,
    CONTROL_METHOD_CURRENT,
    CONTROL_METHOD_POWER,
    DOMAIN,
)

MAPPING_VERSION = 0x0000
DEVICE_INFO = 0x0019
EMS_CONTROL = 0x00A0
RELAY_MATRIX = 0x00A1
CHARGING_CURRENT = 0x00A2
TIMEOUT_PERIOD = 0x00A3
TARGET_POWER = 0x00A6
KEY = "ems_target_power"
ACTION = "set_target_power"
ENABLE_EMS = (EMS_CONTROL, [0x8000])


@pytest.fixture(autouse=True)
def short_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """Shorten the wait of a phase switch."""
    monkeypatch.setattr(coordinator_module, "PHASE_SWITCH_MAX_WAIT_S", 0.01)
    monkeypatch.setattr(coordinator_module, "PHASE_SWITCH_CHECK_INTERVAL_S", 0.001)


@pytest.fixture(autouse=True)
def wallbox(mock_modbus_unit):
    """Return an 11 kW Wallbox that supports the target power."""
    unit = mock_modbus_unit
    unit.holding[MAPPING_VERSION] = 3
    unit.holding[DEVICE_INFO] = 0x0001
    unit.holding[EMS_CONTROL] = 0x8000

    def _derive(event) -> None:
        """Set current and phases like the Wallbox, without a delay."""
        if event.address != TARGET_POWER:
            return
        power = event.values[0]
        phases = 3 if power >= 4140 else 1
        unit.holding[CHARGING_CURRENT] = power * 1000 // (230 * phases)
        if power:
            unit.holding[RELAY_MATRIX] = 7 if phases == 3 else 1

    unit.on_write(_derive)
    return unit


@pytest.fixture
def control_method() -> str:
    """Set the target power unless a test chooses current and phases."""
    return CONTROL_METHOD_POWER


@pytest.fixture(autouse=True)
def chosen_method(hass, entry, control_method) -> None:
    """Store the control method in the options."""
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_CONTROL_METHOD: control_method}
    )


control_by_current = pytest.mark.parametrize("control_method", [CONTROL_METHOD_CURRENT])


def _set(unit, *, power: int, current: int, phases: int) -> None:
    unit.holding[TARGET_POWER] = power
    unit.holding[CHARGING_CURRENT] = current
    unit.holding[RELAY_MATRIX] = phases


@pytest.fixture
def set_number(hass, entity_id_of):
    """Return a function that sets a number entity."""

    async def _async_set(value: float, key: str = KEY) -> None:
        await hass.services.async_call(
            NUMBER_DOMAIN,
            SERVICE_SET_VALUE,
            {ATTR_ENTITY_ID: entity_id_of(NUMBER_DOMAIN, key), ATTR_VALUE: value},
            blocking=True,
        )

    return _async_set


@pytest.fixture
def call_action(hass, entry):
    """Return a function that calls an action for the Wallbox."""

    async def _async_call(value: float | str, action: str = ACTION) -> None:
        [device] = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        await hass.services.async_call(
            DOMAIN, action, {"device_id": device.id, "value": value}, blocking=True
        )

    return _async_call


@pytest.fixture
def select_phases(hass, entity_id_of):
    """Return a function that selects the phases."""

    async def _async_select(option: str) -> None:
        await hass.services.async_call(
            SELECT_DOMAIN,
            SERVICE_SELECT_OPTION,
            {
                ATTR_ENTITY_ID: entity_id_of(SELECT_DOMAIN, "ems_relay_matrix"),
                ATTR_OPTION: option,
            },
            blocking=True,
        )

    return _async_select


@pytest.mark.parametrize("power", [0, 1380, 1381, 3680, 4140, 5001, 11040])
async def test_target_power_is_written_and_read_back(
    wallbox, setup_integration, set_number, state_of, power
) -> None:
    """Write only the target power and show it right away."""
    await setup_integration()

    await set_number(power)

    assert wallbox.writes == [(TARGET_POWER, [power])]
    assert state_of(NUMBER_DOMAIN, KEY) == str(power)


@pytest.mark.parametrize(
    ("device_info", "value", "translation_key"),
    [
        (1, 1, "target_power_below_minimum"),
        (1, 1379, "target_power_below_minimum"),
        (1, 2000.5, "target_power_not_whole"),
        (1, 3681, "target_power_gap_11_kw"),
        (1, 4139, "target_power_gap_11_kw"),
        (1, 11041, "out_of_range"),
        (2, 22081, "out_of_range"),
    ],
)
async def test_unsupported_target_power_is_rejected(
    wallbox, setup_integration, set_number, device_info, value, translation_key
) -> None:
    """Reject values the Wallbox cannot charge with instead of changing them."""
    wallbox.holding[DEVICE_INFO] = device_info
    await setup_integration()

    with pytest.raises(ServiceValidationError) as error:
        await set_number(value)

    assert error.value.translation_key == translation_key
    assert wallbox.writes == []


async def test_gap_error_names_both_ranges(setup_integration, set_number) -> None:
    """Tell the user every power an 11 kW Wallbox can charge with."""
    await setup_integration()

    with pytest.raises(ServiceValidationError) as error:
        await set_number(4000)

    assert error.value.translation_placeholders == {
        "min_single_phase": "1380",
        "max_single_phase": "3680",
        "min_three_phases": "4140",
        "max_three_phases": "11040",
    }


async def test_22_kw_wallbox_accepts_its_full_range(
    hass, wallbox, setup_integration, set_number, entity_id_of
) -> None:
    """Allow up to 32 A on three phases and 4139 W on one phase."""
    wallbox.holding[DEVICE_INFO] = 0x0002
    await setup_integration()
    attributes = hass.states.get(entity_id_of(NUMBER_DOMAIN, KEY)).attributes
    assert (attributes[ATTR_MIN], attributes[ATTR_MAX]) == (0, 22080)

    await set_number(4139)
    await set_number(22080)

    assert wallbox.writes == [(TARGET_POWER, [4139]), (TARGET_POWER, [22080])]


@pytest.mark.parametrize(
    ("power", "current", "phases", "expected"),
    [
        (0, 0, 7, "0"),
        (2300, 10000, 1, "2300"),
        (6900, 10000, 7, "6900"),
        # Shown as set, although the current is rounded to mA.
        (5000, 7246, 7, "5000"),
        (4140, 5999, 7, "4140"),
        # The Wallbox delays three phases and charges on one phase until then.
        (6900, 10000, 1, "6900"),
        # Current or phases were set instead.
        (6900, 0, 7, "0"),
        (6900, 13000, 7, "8970"),
        (6900, 13000, 1, "2990"),
        (2300, 10000, 7, "6900"),
        (0, 16000, 7, "11040"),
        (0, 32000, 1, "7360"),
        (6900, 0xFFFF, 7, STATE_UNKNOWN),
        (6900, 10000, 2, STATE_UNKNOWN),
    ],
)
async def test_target_power_follows_current_and_phases(
    wallbox, setup_integration, state_of, power, current, phases, expected
) -> None:
    """Show the power that applies, whichever setpoint was written last."""
    _set(wallbox, power=power, current=current, phases=phases)

    await setup_integration()

    assert state_of(NUMBER_DOMAIN, KEY) == expected


@control_by_current
@pytest.mark.parametrize(
    ("current", "replacement"), [(0, 0), (6, 1380), (7.2, 1656), (15.96, 3671)]
)
async def test_current_replaces_a_waiting_three_phase_power(
    wallbox, setup_integration, set_number, current, replacement
) -> None:
    """Keep a waiting target power from ending a pause or changing the current."""
    await setup_integration()
    _set(wallbox, power=11040, current=16000, phases=1)

    await set_number(current, "ems_charging_current")

    assert wallbox.writes == [
        ENABLE_EMS,
        (TARGET_POWER, [replacement]),
        (CHARGING_CURRENT, [round(current * 1000)]),
    ]


@control_by_current
async def test_current_leaves_an_applied_target_power_alone(
    wallbox, setup_integration, set_number, state_of
) -> None:
    """Write only the current if no switch to three phases is waiting."""
    _set(wallbox, power=6900, current=10000, phases=7)
    await setup_integration()

    await set_number(13, "ems_charging_current")

    assert wallbox.writes == [ENABLE_EMS, (CHARGING_CURRENT, [12960])]


async def test_turning_ems_off_replaces_a_waiting_three_phase_power(
    hass, entry, wallbox, setup_integration
) -> None:
    """Keep the Wallbox from applying the target power after EMS control is off."""
    _set(wallbox, power=6900, current=10000, phases=1)
    await setup_integration()
    device = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)[0]

    await hass.services.async_call(
        DOMAIN,
        "set_ems_control_enabled",
        {"device_id": device.id, "enabled": False},
        blocking=True,
    )

    assert wallbox.writes == [(TARGET_POWER, [2300]), (EMS_CONTROL, [0])]


@control_by_current
async def test_phase_switch_clears_a_three_phase_power(
    wallbox, setup_integration, select_phases, state_of
) -> None:
    """Pause through the target power, then keep the selected phase."""
    _set(wallbox, power=6900, current=10000, phases=7)
    await setup_integration()

    await select_phases("phase_1")

    assert wallbox.writes == [
        ENABLE_EMS,
        (TARGET_POWER, [0]),
        (RELAY_MATRIX, [1]),
        (CHARGING_CURRENT, [10000]),
    ]


@control_by_current
@pytest.mark.parametrize(("current", "replacement"), [(10000, 2300), (0xFFFF, 0)])
async def test_selecting_the_current_phase_cancels_a_waiting_switch(
    wallbox, setup_integration, select_phases, current, replacement
) -> None:
    """Stay on one phase without a pause if three phases were only waiting."""
    _set(wallbox, power=6900, current=current, phases=1)
    await setup_integration()

    await select_phases("phase_1")

    assert wallbox.writes == [
        ENABLE_EMS,
        (TARGET_POWER, [replacement]),
        (RELAY_MATRIX, [1]),
    ]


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


async def test_keep_alive_rewrites_the_derived_current(
    hass, wallbox, setup_integration, set_number
) -> None:
    """Reset the EMS timeout with the current the Wallbox derived."""
    wallbox.holding[TIMEOUT_PERIOD] = 60
    await setup_integration()
    await set_number(5000)

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    await hass.async_block_till_done()

    assert wallbox.writes == [(TARGET_POWER, [5000]), (CHARGING_CURRENT, [7246])]


async def test_keep_alive_waits_for_the_derived_current(
    hass, entry, wallbox, setup_integration, set_number
) -> None:
    """Never write the old current over a target power that was not read back."""
    _set(wallbox, power=0, current=16000, phases=7)
    wallbox.holding[TIMEOUT_PERIOD] = 60
    await setup_integration()
    wallbox.fail_read(CHARGING_CURRENT, ModbusError("busy"))
    await set_number(5000)

    await entry.runtime_data._async_keep_alive(dt_util.utcnow())

    assert wallbox.writes == [(TARGET_POWER, [5000])]


async def test_keep_alive_holds_a_pause_that_was_not_read_back(
    hass, entry, wallbox, setup_integration, set_number
) -> None:
    """Keep a pause alive, or the Wallbox would charge with its fallback current."""
    _set(wallbox, power=5000, current=7246, phases=7)
    wallbox.holding[TIMEOUT_PERIOD] = 60
    await setup_integration()
    wallbox.fail_read(CHARGING_CURRENT, ModbusError("busy"))
    await set_number(0)
    wallbox.fail_read(CHARGING_CURRENT, None)

    await entry.runtime_data._async_keep_alive(dt_util.utcnow())

    assert wallbox.writes == [(TARGET_POWER, [0]), (CHARGING_CURRENT, [0])]


async def test_keep_alive_during_target_power_write_keeps_the_power(
    hass, entry, monkeypatch, wallbox, setup_integration, set_number
) -> None:
    """Write no old current before the Wallbox derived the new one."""
    _set(wallbox, power=0, current=16000, phases=7)
    await setup_integration()
    coordinator = entry.runtime_data
    write = wallbox.write_register

    async def _write(address: int, value: int) -> None:
        await write(address, value)
        if address != TARGET_POWER:
            return
        # Not derived yet, while a keep-alive already waits for the lock.
        wallbox.holding[CHARGING_CURRENT] = 16000
        hass.async_create_task(coordinator._async_keep_alive(dt_util.utcnow()))
        await asyncio.sleep(0)

    monkeypatch.setattr(wallbox, "write_register", _write)
    await set_number(4830)
    await hass.async_block_till_done()

    assert (CHARGING_CURRENT, [16000]) not in wallbox.writes


@control_by_current
async def test_keep_alive_holds_the_pause_of_a_phase_switch(
    hass, entry, wallbox, setup_integration, select_phases, held_wait
) -> None:
    """Keep the pause even if the Wallbox still reports the old current."""
    started, release = held_wait
    _set(wallbox, power=6900, current=10000, phases=7)
    await setup_integration()
    switch = hass.async_create_task(select_phases("phase_1"))
    await started.wait()
    wallbox.writes.clear()

    wallbox.holding[CHARGING_CURRENT] = 10000
    await entry.runtime_data._async_keep_alive(dt_util.utcnow())

    during = list(wallbox.writes)
    release.set()
    await switch

    assert during == [(CHARGING_CURRENT, [0])]


async def test_keep_alive_keeps_the_setting_of_another_system(
    entry, wallbox, setup_integration
) -> None:
    """Hold what applies now, whether a power or a current was set since the poll."""
    _set(wallbox, power=6900, current=10000, phases=7)
    await setup_integration()

    _set(wallbox, power=6900, current=13000, phases=7)
    await entry.runtime_data._async_keep_alive(dt_util.utcnow())
    _set(wallbox, power=8280, current=12000, phases=7)
    await entry.runtime_data._async_keep_alive(dt_util.utcnow())

    assert wallbox.writes == [
        (CHARGING_CURRENT, [13000]),
        (CHARGING_CURRENT, [12000]),
    ]


async def test_keep_alive_leaves_a_waiting_three_phase_power_alone(
    entry, wallbox, setup_integration
) -> None:
    """Neither rewrite nor replace a target power that waits for three phases."""
    _set(wallbox, power=6900, current=10000, phases=1)
    await setup_integration()

    await entry.runtime_data._async_keep_alive(dt_util.utcnow())

    assert wallbox.writes == [(CHARGING_CURRENT, [10000])]
    assert wallbox.holding[TARGET_POWER] == 6900


async def test_failed_write_is_reported(wallbox, setup_integration, set_number) -> None:
    """Surface a failed register write as a Home Assistant error."""
    await setup_integration()
    wallbox.fail_write(TARGET_POWER, ModbusError("rejected"))

    with pytest.raises(HomeAssistantError) as error:
        await set_number(5000)

    assert error.value.translation_key == "write_failed"


def _entity_id(hass, serial) -> str | None:
    return er.async_get(hass).async_get_entity_id(
        NUMBER_DOMAIN, DOMAIN, f"{serial}_{KEY}"
    )


@pytest.mark.parametrize(("version", "allow_control"), [(2, True), (3, False)])
async def test_target_power_needs_version_3_and_control(
    hass, wallbox, setup_integration, serial, version
) -> None:
    """Create no entity for older register maps or without control allowed."""
    wallbox.holding[MAPPING_VERSION] = version

    await setup_integration()

    assert _entity_id(hass, serial) is None


async def test_version_2_never_touches_the_register(
    wallbox, setup_integration, set_number, select_phases
) -> None:
    """Neither read nor write the register while the map reserves it."""
    wallbox.holding[MAPPING_VERSION] = 2
    _set(wallbox, power=6900, current=10000, phases=1)
    wallbox.fail_read(TARGET_POWER, ModbusError("reserved"))
    await setup_integration()

    await set_number(8, "ems_charging_current")
    await select_phases("three_phases")

    assert TARGET_POWER not in [address for address, _ in wallbox.writes]


async def test_firmware_update_adds_and_removes_the_entity(
    hass, wallbox, setup_integration, poll, serial
) -> None:
    """Reload by itself once the Wallbox is back with another register map."""

    async def _async_change_version(version: int) -> None:
        wallbox.holding[MAPPING_VERSION] = version
        wallbox.fail_requests(ModbusConnectionError("down"))
        await poll()
        wallbox.fail_requests(None)
        await poll()

    wallbox.holding[MAPPING_VERSION] = 2
    await setup_integration()

    await _async_change_version(3)
    assert _entity_id(hass, serial) is not None

    await _async_change_version(2)
    assert _entity_id(hass, serial) is None


@pytest.mark.parametrize(
    ("version", "control_method", "expected"),
    [
        (3, CONTROL_METHOD_POWER, {KEY}),
        (3, CONTROL_METHOD_CURRENT, {"ems_charging_current", "ems_relay_matrix"}),
        # An older register map has no target power, whatever is stored.
        (2, CONTROL_METHOD_POWER, {"ems_charging_current", "ems_relay_matrix"}),
    ],
)
async def test_control_method_decides_the_controls(
    hass, entry, wallbox, setup_integration, serial, version, expected
) -> None:
    """Create only the controls of the chosen method."""
    wallbox.holding[MAPPING_VERSION] = version

    await setup_integration()

    entries = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    assert {
        entry.unique_id.removeprefix(f"{serial}_")
        for entry in entries
        if entry.domain in (NUMBER_DOMAIN, SELECT_DOMAIN)
    } == expected


@pytest.mark.parametrize(
    ("action", "value"),
    [("set_charging_current", 10), ("set_relay_matrix", "phase_1")],
)
async def test_target_power_control_rejects_current_and_phases(
    wallbox, setup_integration, call_action, action, value
) -> None:
    """Keep actions from overwriting the target power."""
    await setup_integration()

    with pytest.raises(ServiceValidationError) as error:
        await call_action(value, action)

    assert error.value.translation_key == "target_power_control"
    assert wallbox.writes == []


@pytest.mark.parametrize(
    ("device_info", "value", "power"),
    [
        (1, 0, 0),
        (1, "1380", 1380),
        (1, 3680, 3680),
        (1, 4140.0, 4140),
        (1, 11040, 11040),
        (2, 4139, 4139),
        (2, 22080, 22080),
    ],
)
async def test_action_writes_the_target_power(
    wallbox, setup_integration, call_action, state_of, device_info, value, power
) -> None:
    """Write only the target power and show it right away, like the entity."""
    wallbox.holding[DEVICE_INFO] = device_info
    await setup_integration()

    await call_action(value)

    assert wallbox.writes == [(TARGET_POWER, [power])]
    assert state_of(NUMBER_DOMAIN, KEY) == str(power)


@pytest.mark.parametrize(
    ("device_info", "value", "translation_key"),
    [
        (1, -1, "target_power_below_minimum"),
        (1, 1379, "target_power_below_minimum"),
        (1, 4500.5, "target_power_not_whole"),
        (1, "nan", "target_power_not_whole"),
        (1, "inf", "target_power_not_whole"),
        (1, 3681, "target_power_gap_11_kw"),
        (1, 4139, "target_power_gap_11_kw"),
        (1, 11041, "target_power_above_maximum"),
        (2, 22081, "target_power_above_maximum"),
    ],
)
async def test_action_rejects_unsupported_target_power(
    wallbox, setup_integration, call_action, device_info, value, translation_key
) -> None:
    """Reject values the Wallbox cannot charge with instead of changing them."""
    wallbox.holding[DEVICE_INFO] = device_info
    await setup_integration()

    with pytest.raises(ServiceValidationError) as error:
        await call_action(value)

    assert error.value.translation_key == translation_key
    assert wallbox.writes == []


@pytest.mark.parametrize(
    ("version", "allow_control", "control_method", "translation_key"),
    [
        (3, False, CONTROL_METHOD_POWER, "control_not_allowed"),
        (2, True, CONTROL_METHOD_POWER, "target_power_not_supported"),
        (2, True, CONTROL_METHOD_CURRENT, "target_power_not_supported"),
        (3, True, CONTROL_METHOD_CURRENT, "current_control"),
    ],
)
async def test_action_needs_target_power_control(
    wallbox, setup_integration, call_action, version, translation_key
) -> None:
    """Reject the action while the target power is not the way to control."""
    wallbox.holding[MAPPING_VERSION] = version
    await setup_integration()

    with pytest.raises(ServiceValidationError) as error:
        await call_action(6900)

    assert error.value.translation_key == translation_key
    assert wallbox.writes == []


async def test_failed_action_reads_the_wallbox_back(
    hass, wallbox, setup_integration, call_action, state_of
) -> None:
    """Report a failed write and show what the Wallbox holds."""
    await setup_integration()
    _set(wallbox, power=6900, current=10000, phases=7)
    wallbox.fail_write(TARGET_POWER, ModbusError("refused"))

    with pytest.raises(HomeAssistantError) as error:
        await call_action(5000)
    await hass.async_block_till_done(wait_background_tasks=True)

    assert error.value.translation_key == "write_failed"
    assert state_of(NUMBER_DOMAIN, KEY) == "6900"


async def test_unknown_mapping_version_keeps_current_and_phases_rejected(
    hass, entry, wallbox, setup_integration
) -> None:
    """Keep the control method while a starting Wallbox reports no version."""
    await setup_integration()
    coordinator = entry.runtime_data
    wallbox.holding[MAPPING_VERSION] = 0
    await coordinator.device.identity.async_update()

    assert coordinator.controls_target_power
    assert not coordinator.controls_current
