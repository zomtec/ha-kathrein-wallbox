"""Typed register models for the Kathrein Wallbox."""

import math
from collections.abc import Mapping
from enum import IntEnum, IntFlag
from typing import Any

from homeassistant.components.modbus import async_get_temporary_unit
from homeassistant.core import HomeAssistant
from modbus_connection import ModbusUnit
from modbus_connection.model import (
    Component,
    Device,
    enum,
    flags,
    float32,
    gauge,
    integer,
    string,
    uint32,
)

from .const import CONF_PROXY_HOST, CONF_UNIT_ID, get_modbus_params

# Readings outside these ranges are rejected as implausible.
MAINS_VOLTAGE_RANGE_V = (80, 300)
MAINS_FREQUENCY_RANGE_HZ = (45, 65)

# Currents are reported and written in mA; their fields scale them to A.
AMPERES_PER_MILLIAMPERE = 0.001
MAX_CURRENT_11_KW_A = 16
# EMS current setpoints accept 0 A (pause) or 6 ... 32 A.
EMS_CHARGING_PAUSED_A = 0
EMS_MIN_CHARGING_CURRENT_A = 6
EMS_MAX_CHARGING_CURRENT_A = 32
# The Wallbox sets the CP duty cycle in 0.1 % steps and cuts off the rest.
EMS_CURRENT_STEP_MA = 60
EMS_CURRENT_STEP_A = EMS_CURRENT_STEP_MA * AMPERES_PER_MILLIAMPERE
# The Wallbox derives current and phases from a target power (0 W pauses): up to
# 4139 W it charges on one phase, above on three.
NOMINAL_VOLTAGE_V = 230
EMS_TARGET_POWER_PAUSED_W = 0
EMS_MIN_TARGET_POWER_W = EMS_MIN_CHARGING_CURRENT_A * NOMINAL_VOLTAGE_V
EMS_MIN_THREE_PHASE_POWER_W = 3 * EMS_MIN_TARGET_POWER_W
EMS_MAX_SINGLE_PHASE_POWER_W = EMS_MIN_THREE_PHASE_POWER_W - 1
EMS_MAX_TARGET_POWER_W = 3 * EMS_MAX_CHARGING_CURRENT_A * NOMINAL_VOLTAGE_V
MAX_TARGET_POWER_11_KW_W = 3 * MAX_CURRENT_11_KW_A * NOMINAL_VOLTAGE_V
MAX_SINGLE_PHASE_POWER_11_KW_W = MAX_CURRENT_11_KW_A * NOMINAL_VOLTAGE_V
# Tolerates how the Wallbox rounds the current it derives from a target power.
TARGET_POWER_CURRENT_TOLERANCE_A = 0.05
# EMS timeout periods offered by the services; 0 disables the timeout.
EMS_TIMEOUT_PERIODS_S = (0, 30, 60, 120, 180, 300, 600)

# Bit 15 of the EMS control register switches EMS control on.
EMS_CONTROL_ENABLED = 0x8000
EMS_CONTROL_DISABLED = 0x0000

# Modbus holding register addresses (see modbus_register/Modbus-Server.md).
MAPPING_VERSION_ADDRESS = 0x0000
DEVICE_NUMBER_ADDRESS = 0x0001
DEVICE_TYPE_ADDRESS = 0x0009
SERIAL_ADDRESS = 0x0011
DEVICE_INFO_ADDRESS = 0x0019
LINE_MAPPING_ADDRESS = 0x001A
# Each identity string spans 8 registers (16 characters).
IDENTITY_STRING_REGISTER_COUNT = 8
SERIAL_REGISTER_COUNT = IDENTITY_STRING_REGISTER_COUNT

VOLTAGE_L1_ADDRESS = 0x0030
VOLTAGE_L2_ADDRESS = 0x0032
VOLTAGE_L3_ADDRESS = 0x0034
CURRENT_L1_ADDRESS = 0x0036
CURRENT_L2_ADDRESS = 0x0038
CURRENT_L3_ADDRESS = 0x003A
ACTIVE_POWER_L1_ADDRESS = 0x003C
ACTIVE_POWER_L2_ADDRESS = 0x003E
ACTIVE_POWER_L3_ADDRESS = 0x0040
TOTAL_ACTIVE_POWER_ADDRESS = 0x0054
TOTAL_ENERGY_ADDRESS = 0x005C
FREQUENCY_ADDRESS = 0x005E

CHARGING_STATE_ADDRESS = 0x0060
ERROR_STATES_ADDRESS = 0x0061
PP_STATE_ADDRESS = 0x0062
CP_STATE_ADDRESS = 0x0063
RELAY_STATE_ADDRESS = 0x0064
GRANTED_CURRENT_ADDRESS = 0x0065
GRANTED_POWER_ADDRESS = 0x0066
CHARGING_DURATION_ADDRESS = 0x0067
CHARGING_ENERGY_ADDRESS = 0x0069
CHARGING_TAG_INFO_ADDRESS = 0x0070
CHARGING_SESSION_ID_ADDRESS = 0x0088
# Tag info spans 24 registers (48 characters), the session GUID 18 (36 characters).
CHARGING_TAG_INFO_REGISTER_COUNT = 24
CHARGING_SESSION_ID_REGISTER_COUNT = 18

EMS_CONTROL_REGISTER_ADDRESS = 0x00A0
EMS_RELAY_MATRIX_ADDRESS = 0x00A1
EMS_CHARGING_CURRENT_ADDRESS = 0x00A2
EMS_TIMEOUT_PERIOD_ADDRESS = 0x00A3
EMS_TIMEOUT_FALLBACK_RELAY_MATRIX_ADDRESS = 0x00A4
EMS_TIMEOUT_FALLBACK_CURRENT_ADDRESS = 0x00A5
# Reserved before mapping version 3.
EMS_TARGET_POWER_ADDRESS = 0x00A6
TARGET_POWER_MAPPING_VERSION = 0x0003

# Device info register: bits 0-1 hold the power class, bit 4 is set for a plug.
DEVICE_INFO_POWER_CLASS_MASK = 0x0003
DEVICE_INFO_POWER_CLASS_11_KW = 0x0001
DEVICE_INFO_DETACHABLE_CABLE = 0x0010


class ChargingState(IntEnum):
    """EVSE charging state values."""

    IDLE = 0
    EV_CONNECTED = 1
    AUTHENTICATION_WAITING = 2
    AUTHENTICATION_CONFIRMED = 3
    CHARGING_ACTIVE = 4
    CHARGING_PAUSED = 5
    CHARGING_COMPLETED = 6
    RFID_PAIRING = 7
    ERROR = 0xFFFF


class PPState(IntEnum):
    """Proximity pilot values."""

    CABLE_NOT_CONNECTED_OR_FIXED = 0
    AMP_13 = 13
    AMP_20 = 20
    AMP_32 = 32
    AMP_63 = 63
    ERROR = 0xFFFF


class CPState(IntEnum):
    """Control pilot values."""

    A = 0
    B = 1
    C = 2
    D = 3
    E = 4
    F = 5


class RelayMatrix(IntEnum):
    """Phase selection bitmask of the EMS relay matrix."""

    PHASE_1 = 0x0001
    PHASE_2 = 0x0002
    PHASE_3 = 0x0004
    THREE_PHASES = 0x0007


class LineMapping(IntEnum):
    """Order in which the supply lines are wired to the Wallbox terminals."""

    L1_L2_L3 = 0
    L1_L3_L2 = 1
    L2_L3_L1 = 2
    L2_L1_L3 = 3
    L3_L1_L2 = 4
    L3_L2_L1 = 5


# The register manual marks these line mappings as invalid phase rotation.
INVALID_PHASE_ROTATIONS = frozenset(
    {LineMapping.L1_L3_L2, LineMapping.L2_L1_L3, LineMapping.L3_L2_L1}
)


class ErrorState(IntFlag):
    """Fault bits of the EVSE error register."""

    RELAY_WELDED = 0x0001
    RESIDUAL_DC_CURRENT = 0x0002
    SOCKET_LOCK_ERROR = 0x0004
    CHARGING_OVERCURRENT = 0x0008
    VENTILATION_UNAVAILABLE = 0x0010
    CP_SHORT_CIRCUIT = 0x0020
    CP_LOOP_BROKEN = 0x0040
    PP_SHORT_CIRCUIT = 0x0080
    INTERNAL_ERROR = 0x8000


class RelayState(IntFlag):
    """Phase relay bits of the EVSE relay state register."""

    RELAY_L1 = 0x0001
    RELAY_L2 = 0x0002
    RELAY_L3 = 0x0004


# Number of phases behind a selectable relay matrix setpoint.
PHASE_COUNTS: dict[int, int] = {RelayMatrix.PHASE_1: 1, RelayMatrix.THREE_PHASES: 3}
# Selectable relay matrix setpoints; the manual reserves phases 2 and 3 for future use.
EMS_RELAY_MATRIX_OPTIONS = {
    "phase_1": RelayMatrix.PHASE_1,
    "three_phases": RelayMatrix.THREE_PHASES,
}


def _terminated(text: str | None) -> str | None:
    """Cut a register string at its first 0x00 terminator; empty becomes None."""
    return (text or "").partition("\x00")[0] or None


class WallboxIdentity(Component):
    """The compact identity range read by the config flow and the coordinator."""

    mapping_version = integer(MAPPING_VERSION_ADDRESS, signed=False)
    device_number_text = string(DEVICE_NUMBER_ADDRESS, IDENTITY_STRING_REGISTER_COUNT)
    device_type_text = string(DEVICE_TYPE_ADDRESS, IDENTITY_STRING_REGISTER_COUNT)
    # Not cut at the terminator: it is the unique ID of existing config entries.
    serial = string(SERIAL_ADDRESS, SERIAL_REGISTER_COUNT)
    device_info = integer(DEVICE_INFO_ADDRESS, signed=False)
    line_mapping = integer(LINE_MAPPING_ADDRESS, signed=False)

    @property
    def device_number(self) -> str | None:
        """Return the article number of the Wallbox."""
        return _terminated(self.device_number_text)

    @property
    def device_type(self) -> str | None:
        """Return the model name of the Wallbox."""
        return _terminated(self.device_type_text)

    @property
    def supports_target_power(self) -> bool:
        """Return whether the register map has the EMS target power."""
        return (
            self.mapping_version is not None
            and self.mapping_version >= TARGET_POWER_MAPPING_VERSION
        )

    @property
    def is_11_kw(self) -> bool:
        """Return whether the device info register identifies an 11 kW model."""
        return (
            self.device_info is not None
            and self.device_info & DEVICE_INFO_POWER_CLASS_MASK
            == DEVICE_INFO_POWER_CLASS_11_KW
        )

    @property
    def invalid_phase_rotation(self) -> LineMapping | None:
        """Return the line mapping if it is an invalid phase rotation."""
        line_mapping = self.line_mapping
        if line_mapping is None or line_mapping not in INVALID_PHASE_ROTATIONS:
            return None
        return LineMapping(line_mapping)

    @property
    def cable_is_fixed(self) -> bool | None:
        """Return whether the device info register identifies a fixed cable."""
        if self.device_info is None:
            return None
        return not bool(self.device_info & DEVICE_INFO_DETACHABLE_CABLE)


def finite(value: float | None) -> float | None:
    """Drop NaN and infinite readings."""
    if value is None or not math.isfinite(value):
        return None
    return value


def within(value: float | None, bounds: tuple[int, int]) -> float | None:
    """Drop readings that are not finite or outside the inclusive bounds."""
    value = finite(value)
    if value is None or not bounds[0] <= value <= bounds[1]:
        return None
    return value


class WallboxMeter(Component):
    """Optional energy-meter registers."""

    voltage_l1 = float32(VOLTAGE_L1_ADDRESS, unit="V")
    voltage_l2 = float32(VOLTAGE_L2_ADDRESS, unit="V")
    voltage_l3 = float32(VOLTAGE_L3_ADDRESS, unit="V")
    current_l1 = float32(CURRENT_L1_ADDRESS, unit="A")
    current_l2 = float32(CURRENT_L2_ADDRESS, unit="A")
    current_l3 = float32(CURRENT_L3_ADDRESS, unit="A")
    active_power_l1 = float32(ACTIVE_POWER_L1_ADDRESS, unit="W")
    active_power_l2 = float32(ACTIVE_POWER_L2_ADDRESS, unit="W")
    active_power_l3 = float32(ACTIVE_POWER_L3_ADDRESS, unit="W")

    total_active_power = float32(TOTAL_ACTIVE_POWER_ADDRESS, unit="W")
    total_energy = float32(TOTAL_ENERGY_ADDRESS, unit="Wh")
    frequency = float32(FREQUENCY_ADDRESS, unit="Hz")

    @property
    def has_plausible_reference(self) -> bool:
        """Require at least one plausible mains voltage or frequency reading."""
        voltages = (self.voltage_l1, self.voltage_l2, self.voltage_l3)
        return (
            any(within(value, MAINS_VOLTAGE_RANGE_V) is not None for value in voltages)
            or within(self.frequency, MAINS_FREQUENCY_RANGE_HZ) is not None
        )


class WallboxSessionEnergy(Component):
    """Meter-derived energy counter for the current or last charging session."""

    charging_energy = uint32(CHARGING_ENERGY_ADDRESS, unit="Wh")


class WallboxEVSE(Component):
    """Charging and EVSE registers, independent of the optional meter."""

    charging_state = enum(CHARGING_STATE_ADDRESS, ChargingState)
    error_states = flags(ERROR_STATES_ADDRESS, ErrorState)
    pp_state = enum(PP_STATE_ADDRESS, PPState)
    cp_state = enum(CP_STATE_ADDRESS, CPState)
    relay_state = flags(RELAY_STATE_ADDRESS, RelayState)
    granted_current = gauge(
        GRANTED_CURRENT_ADDRESS, AMPERES_PER_MILLIAMPERE, signed=False, unit="A"
    )
    granted_power = integer(GRANTED_POWER_ADDRESS, signed=False, unit="W")
    charging_duration = uint32(CHARGING_DURATION_ADDRESS, unit="s")


class WallboxChargingSession(Component):
    """Tag and GUID of the current or last charging session."""

    tag_info = string(CHARGING_TAG_INFO_ADDRESS, CHARGING_TAG_INFO_REGISTER_COUNT)
    session_id = string(CHARGING_SESSION_ID_ADDRESS, CHARGING_SESSION_ID_REGISTER_COUNT)

    @property
    def charging_tag(self) -> str | None:
        """Return the authorizing tag, or "VOID" when charging needs no authentication."""
        return _terminated(self.tag_info)

    @property
    def charging_session_id(self) -> str | None:
        """Return the GUID of the current or last charging session."""
        return _terminated(self.session_id)


class WallboxEMSControl(Component):
    """EMS control registers for remote charge control."""

    control_register = integer(
        EMS_CONTROL_REGISTER_ADDRESS, signed=False, writable=True
    )
    relay_matrix = integer(EMS_RELAY_MATRIX_ADDRESS, signed=False, writable=True)
    charging_current = gauge(
        EMS_CHARGING_CURRENT_ADDRESS,
        AMPERES_PER_MILLIAMPERE,
        signed=False,
        writable=True,
        unit="A",
    )
    timeout_period = integer(
        EMS_TIMEOUT_PERIOD_ADDRESS, signed=False, writable=True, unit="s"
    )
    timeout_fallback_relay_matrix = enum(
        EMS_TIMEOUT_FALLBACK_RELAY_MATRIX_ADDRESS, RelayMatrix, writable=True
    )
    timeout_fallback_current = gauge(
        EMS_TIMEOUT_FALLBACK_CURRENT_ADDRESS,
        AMPERES_PER_MILLIAMPERE,
        signed=False,
        writable=True,
        unit="A",
    )

    @property
    def is_enabled(self) -> bool:
        """Return whether the control register has EMS control switched on."""
        return self.control_register is not None and bool(
            self.control_register & EMS_CONTROL_ENABLED
        )


def round_down_current(current: float) -> float:
    """Return the current the Wallbox releases for this one through the CP signal."""
    steps = round(current / AMPERES_PER_MILLIAMPERE) // EMS_CURRENT_STEP_MA
    return round(steps * EMS_CURRENT_STEP_A, 2)


class WallboxTargetPowerControl(WallboxEMSControl):
    """EMS control registers from mapping version 3 on, with the target power."""

    target_power = integer(
        EMS_TARGET_POWER_ADDRESS, signed=False, writable=True, unit="W"
    )

    @property
    def is_three_phase_power(self) -> bool:
        """Return whether the last target power asks for three phases."""
        return (
            self.target_power is not None
            and self.target_power >= EMS_MIN_THREE_PHASE_POWER_W
        )

    @property
    def waits_for_three_phases(self) -> bool:
        """Return whether the Wallbox may still delay a switch to three phases."""
        return self.is_three_phase_power and self.relay_matrix == RelayMatrix.PHASE_1

    @property
    def effective_target_power(self) -> int | None:
        """Return the target power, or the power that current and phases stand for."""
        current = self.charging_current
        if current == EMS_CHARGING_PAUSED_A:
            return EMS_TARGET_POWER_PAUSED_W
        if current is None:
            return None
        phases = PHASE_COUNTS.get(self.relay_matrix or 0)
        set_phases = 3 if self.is_three_phase_power else 1
        if (
            self.target_power is not None
            # A three-phase power may run on one phase for a while.
            and (phases == set_phases or self.waits_for_three_phases)
            and abs(current - self.target_power / NOMINAL_VOLTAGE_V / set_phases)
            <= TARGET_POWER_CURRENT_TOLERANCE_A
        ):
            return self.target_power
        # Also excludes the cancel value 0xFFFF.
        if phases is None or not (
            EMS_MIN_CHARGING_CURRENT_A <= current <= EMS_MAX_CHARGING_CURRENT_A
        ):
            return None
        return round(current * NOMINAL_VOLTAGE_V * phases)


# Component names are the WallboxDevice attributes the coordinator polls.
COMPONENT_IDENTITY = "identity"
COMPONENT_EVSE = "evse"
COMPONENT_EMS_CONTROL = "ems_control"
COMPONENT_CHARGING_SESSION = "charging_session"
COMPONENT_METER = "meter"
COMPONENT_SESSION_ENERGY = "session_energy"


class WallboxDevice(Device):
    """The Wallbox components, with the identity read before the first poll."""

    def __init__(self, unit: ModbusUnit) -> None:
        super().__init__(unit)
        self.identity = WallboxIdentity(unit)
        self.evse = WallboxEVSE(unit)
        # Replaced during setup if the register map has the target power.
        self.ems_control = WallboxEMSControl(unit)
        self._ems_unit = unit
        self.charging_session = WallboxChargingSession(unit)
        self.meter = WallboxMeter(unit)
        self.session_energy = WallboxSessionEnergy(unit)

    async def _async_setup(self) -> None:
        """Read the device identity once before the first poll."""
        await self.identity.async_update()
        if self.identity.supports_target_power:
            self.ems_control = WallboxTargetPowerControl(self._ems_unit)


def describe_connection(data: Mapping[str, Any]) -> str:
    """Return the Modbus address in use and how it reaches the Wallbox, for logs."""
    params = get_modbus_params(data)
    route = "Modbus proxy" if CONF_PROXY_HOST in data else "direct"
    return f"{params.host}:{params.port} ({route}, unit ID {data[CONF_UNIT_ID]})"


def describe_error(err: BaseException) -> str:
    """Return the message of an error with the network error that caused it, if any."""
    cause = err.__cause__
    while cause is not None and not isinstance(cause, OSError):
        cause = cause.__cause__
    return str(err) if cause is None else f"{err} [{cause!r}]"


async def async_read_identity(
    hass: HomeAssistant, data: Mapping[str, Any]
) -> WallboxIdentity:
    """Read the identity once, through the proxy if the connection data has one."""
    params = get_modbus_params(data)
    async with async_get_temporary_unit(hass, params, data[CONF_UNIT_ID]) as unit:
        identity = WallboxIdentity(unit)
        await identity.async_update()
    return identity
