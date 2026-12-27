"""Polling coordinator for Kathrein Wallbox register data."""

import asyncio
import logging
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timedelta

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers import update_coordinator
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)
from homeassistant.util import dt as dt_util
from modbus_connection import (
    GatewayPathUnavailableError,
    GatewayTargetError,
    ModbusConnectionError,
    ModbusError,
    ModbusTimeoutError,
    ModbusUnit,
)
from modbus_connection.model import UpdateReport

from .const import (
    CONF_METER_DETECTED,
    CONF_UPDATE_REQUEST,
    CONTROL_METHOD_POWER,
    DEVICE_NAME,
    DOMAIN,
    get_allow_control,
    get_control_method,
    get_scan_interval,
)
from .model import (
    COMPONENT_CHARGING_SESSION,
    COMPONENT_EMS_CONTROL,
    COMPONENT_EVSE,
    COMPONENT_IDENTITY,
    COMPONENT_METER,
    COMPONENT_SESSION_ENERGY,
    EMS_CHARGING_PAUSED_A,
    EMS_CONTROL_DISABLED,
    EMS_CONTROL_ENABLED,
    EMS_MAX_CHARGING_CURRENT_A,
    EMS_MAX_SINGLE_PHASE_POWER_W,
    EMS_MAX_TARGET_POWER_W,
    EMS_MIN_CHARGING_CURRENT_A,
    EMS_MIN_TARGET_POWER_W,
    EMS_MIN_THREE_PHASE_POWER_W,
    EMS_TARGET_POWER_PAUSED_W,
    MAX_CURRENT_11_KW_A,
    MAX_SINGLE_PHASE_POWER_11_KW_W,
    MAX_TARGET_POWER_11_KW_W,
    NOMINAL_VOLTAGE_V,
    ChargingState,
    WallboxDevice,
    WallboxTargetPowerControl,
    describe_connection,
    describe_error,
    finite,
)
from .web import (
    UPDATE_START_MAX_S,
    FirmwareInfo,
    WebError,
    WebLoginLocked,
    WebLoginRejected,
    WebOtherWallbox,
    WebTokenRejected,
    async_is_in_mesh,
    async_read_firmware,
    async_restart,
    async_search_firmware,
    async_sign_in,
    async_start_update,
)

_LOGGER = logging.getLogger(__name__)

# Rewrite the setpoint twice per timeout period so one missed write is tolerated.
KEEP_ALIVE_WRITES_PER_TIMEOUT = 2
# Never rewrite the setpoint more often than this, whatever the EMS timeout.
KEEP_ALIVE_MIN_INTERVAL = timedelta(seconds=5)
# A phase switch pauses charging first, so the relays switch without load.
PHASE_SWITCH_MAX_WAIT_S = 5.0
PHASE_SWITCH_CHECK_INTERVAL_S = 0.5
# The load is gone once every phase current is below this.
PHASE_SWITCH_IDLE_CURRENT_A = 1.0
# A failed restore would leave charging paused, so it is tried again for a while.
RESTORE_RETRY_INTERVAL_S = 1.0
RESTORE_RETRY_WINDOW_S = 10.0
# The Wallbox reports released current and power only a while after the restore.
PHASE_SWITCH_SETTLE_S = 8.0

# Every check signs in to the web interface, so check rarely.
FIRMWARE_CHECK_INTERVAL = timedelta(days=1)
FIRMWARE_CHECK_RETRY_S = 3600.0
# The Wallbox searches in the background, so its result is read a while later.
FIRMWARE_SEARCH_S = 300.0
# How long the Wallbox may take from the answer to the new version running.
INSTALL_MAX_WAIT_S = 900.0
INSTALL_CHECK_INTERVAL_S = 10.0
# The web interface expects the restart, which ends an update, to take this long.
INSTALL_RESTART_S = 120.0
# The Wallbox may still report the old version for a while after the restart.
INSTALL_VERSION_SETTLE_S = 60.0
# After this time an update whose result is unknown no longer blocks anything.
INSTALL_MAX_RUN_S = UPDATE_START_MAX_S + INSTALL_MAX_WAIT_S
# How often to check the version if a reload or restart interrupted the wait for it.
INTERRUPTED_INSTALL_CHECK_INTERVAL = timedelta(minutes=5)
# The web interface still answers for a while after a restart was requested.
RESTART_MAX_S = 180.0

# Drop with minimum HA 2026.12: logged at info instead of error level.
UPDATE_FAILED_UNREACHABLE: type[UpdateFailed] = getattr(
    update_coordinator, "UpdateFailedUnreachable", UpdateFailed
)
# Errors that mean no answer from the Wallbox, directly or through a gateway.
UNREACHABLE_ERRORS = (
    ModbusConnectionError,
    ModbusTimeoutError,
    GatewayPathUnavailableError,
    GatewayTargetError,
)

# Translation keys of restart errors with a known cause.
RESTART_ERROR_KEYS: dict[type[WebError], str] = {
    WebLoginLocked: "restart_login_locked",
    WebLoginRejected: "restart_login_rejected",
    WebOtherWallbox: "restart_other_wallbox",
}
# Translation keys of errors with a known cause before an update has started.
INSTALL_ERROR_KEYS: dict[type[WebError], str] = {
    WebLoginLocked: "install_login_locked",
    WebLoginRejected: "web_login_rejected",
    WebOtherWallbox: "install_other_wallbox",
}

ESSENTIAL_COMPONENTS = (COMPONENT_EVSE, COMPONENT_EMS_CONTROL)
# Subjects of the log lines when an optional component is lost or back.
OPTIONAL_COMPONENT_SUBJECTS = {
    COMPONENT_CHARGING_SESSION: "Charging session registers are",
    COMPONENT_IDENTITY: "Identity registers are",
    COMPONENT_METER: "Energy meter registers are",
    COMPONENT_SESSION_ENERGY: "Session energy register is",
}


def not_offered_error(version: str) -> ServiceValidationError:
    """Return the error for a version the Wallbox does not offer as an update."""
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key="install_not_offered",
        translation_placeholders={"version": version},
    )


class KathreinCoordinator(DataUpdateCoordinator[UpdateReport]):
    """Poll the Wallbox components at a fixed interval."""

    config_entry: KathreinConfigEntry
    # Set by _async_setup, which refuses a Wallbox without a serial number.
    serial: str

    def __init__(
        self,
        hass: HomeAssistant,
        entry: KathreinConfigEntry,
        unit: ModbusUnit,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DEVICE_NAME,
            update_interval=get_scan_interval(entry),
        )
        self.device = WallboxDevice(unit)
        # A detected meter is final; otherwise check again once per setup.
        self.meter_detected: bool | None = (
            True if entry.data.get(CONF_METER_DETECTED) else None
        )
        self._lost_components: set[str] = set()
        # A firmware update restarts the Wallbox, so re-read identity after a failure.
        self._identity_outdated = False
        self.control_allowed = get_allow_control(entry)
        self._keep_alive_interval: timedelta | None = None
        self._cancel_keep_alive: CALLBACK_TYPE | None = None
        self._keep_alive_failed = False
        # The charging current last written or read, for the keep-alive. None after a
        # target power until the current the Wallbox derives from it is read.
        self._setpoint: float | None = None
        # Held by EMS reads and writes, so no read overtakes a newer write.
        self._ems_lock = asyncio.Lock()
        # Set until a poll starts reading, so failed writes share one read-back.
        self._read_back_pending = False
        # Held for a whole phase switch, so switches run one after the other.
        self._phase_switch_lock = asyncio.Lock()
        # While a switch pauses charging: the setpoint to write once it is done.
        self._held_setpoint: float | None = None
        self._cancel_settle_read: CALLBACK_TYPE | None = None
        # Held from sign-in to the last request, as a new login may end the old one.
        self.web_lock = asyncio.Lock()
        # Set while an install call runs; see also is_updating.
        self.installing = False
        # Loop time until which a requested restart may still be running.
        self.restarting_until = 0.0

    def _update_failed(
        self, err: ModbusError, *, answered: bool = False
    ) -> UpdateFailed:
        """Wrap a Modbus error as a translated coordinator update failure."""
        failure = UpdateFailed
        if isinstance(err, UNREACHABLE_ERRORS) and not answered:
            failure = UPDATE_FAILED_UNREACHABLE
        connection = describe_connection(self.config_entry.data)
        return failure(
            translation_domain=DOMAIN,
            translation_key="update_failed",
            translation_placeholders={"error": f"{connection}: {describe_error(err)}"},
        )

    async def _async_setup(self) -> None:
        """Read the device identity and check its serial before the first poll."""
        try:
            await self.device.async_ensure_setup()
        except ModbusError as err:
            raise self._update_failed(err) from err

        if not self.device.identity.serial:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="missing_serial_number",
            )
        # The address may now belong to another Wallbox, e.g. after a DHCP change.
        if self.device.identity.serial != self.config_entry.unique_id:
            # UpdateFailed retries, so discovery can store the new address.
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="wrong_wallbox",
            )
        self.serial = self.device.identity.serial

    async def _async_update_data(self) -> UpdateReport:
        """Poll the essential components and isolate the optional ones."""
        async with self._ems_lock:
            self._read_back_pending = False
            report = await self._async_poll(ESSENTIAL_COMPONENTS)
            if COMPONENT_EMS_CONTROL in report.updated:
                self._setpoint = self.device.ems_control.charging_current
        if report.failed:
            self._identity_outdated = True
            error = next(iter(report.failed.values()))
            # A Wallbox that answered another block is not unreachable.
            raise self._update_failed(error, answered=bool(report.updated))

        self._async_schedule_keep_alive()

        optional = [COMPONENT_CHARGING_SESSION]
        if self._identity_outdated:
            optional.insert(0, COMPONENT_IDENTITY)
        if self.meter_detected is not False:
            optional.append(COMPONENT_METER)
        await self._async_poll(optional, report)
        if COMPONENT_IDENTITY in report.updated:
            self._identity_outdated = False
        self._async_settle_meter(report)
        if COMPONENT_METER in report.updated:
            await self._async_poll([COMPONENT_SESSION_ENERGY], report)

        self._async_log_optional_components(report)
        return report

    async def _async_poll(
        self, names: Iterable[str], report: UpdateReport | None = None
    ) -> UpdateReport:
        """Poll components, failing the update when the connection is lost."""
        try:
            return await self.device.async_poll(names, report)
        except ModbusError as err:
            self._identity_outdated = True
            raise self._update_failed(err) from err

    @callback
    def _async_settle_meter(self, report: UpdateReport) -> None:
        """Check a new meter once and drop the readings of an undetected one."""
        if self.meter_detected is None and COMPONENT_METER in report.updated:
            self._async_store_meter_detected(self.device.meter.has_plausible_reference)
        if not self.meter_detected:
            # A read without a detected meter only settles detection.
            report.updated.discard(COMPONENT_METER)

    @callback
    def _async_log_optional_components(self, report: UpdateReport) -> None:
        """Log once when an optional component stops answering and when it is back."""
        previous = self.data.updated if self.data else set()
        for name, err in report.failed.items():
            if name in previous:
                _LOGGER.warning(
                    "%s no longer available: %s", OPTIONAL_COMPONENT_SUBJECTS[name], err
                )
                self._lost_components.add(name)
        for name in self._lost_components & report.updated:
            _LOGGER.info("%s available again", OPTIONAL_COMPONENT_SUBJECTS[name])
            self._lost_components.discard(name)

    @callback
    def _async_store_meter_detected(self, detected: bool) -> None:
        """Persist the result of this setup's meter check in the config entry."""
        self.meter_detected = detected
        self.hass.config_entries.async_update_entry(
            self.config_entry,
            data={**self.config_entry.data, CONF_METER_DETECTED: detected},
        )

    async def async_write_ems(
        self, field: str, value: float, *, enable_ems: bool = False
    ) -> None:
        """Write an allowed EMS field, optionally enabling EMS control first."""
        self.validate_control_allowed()
        if field == "relay_matrix":
            # The restart could hit the pause and leave charging paused.
            self.validate_not_updating()
            # A task of its own: a cancelled caller must not leave charging paused.
            await asyncio.shield(
                self.config_entry.async_create_task(
                    self.hass,
                    self._async_switch_phases(int(value), enable_ems=enable_ems),
                    "EMS phase switch",
                )
            )
            return
        writes: list[tuple[str, float]] = [(field, value)]
        if enable_ems:
            # Setpoints only take effect while EMS control is enabled.
            writes.insert(0, ("control_register", EMS_CONTROL_ENABLED))
        await self._async_write_ems_fields(writes)

    async def async_set_ems_control(self, enabled: bool) -> None:
        """Switch EMS control, even while control by Home Assistant is not allowed."""
        value = EMS_CONTROL_ENABLED if enabled else EMS_CONTROL_DISABLED
        await self._async_write_ems_fields([("control_register", value)])

    async def _async_write_ems_fields(self, writes: list[tuple[str, float]]) -> None:
        """Write EMS fields in order, report device failures and refresh."""
        async with self._report_write_errors(), self._ems_lock:
            for field, value in writes:
                if field == "charging_current" and self._held_setpoint is not None:
                    self._held_setpoint = value
                    # Only a pause goes out now; a current waits for the relays.
                    if value != EMS_CHARGING_PAUSED_A:
                        continue
                if field == "charging_current":
                    await self._async_drop_waiting_target_power(value)
                elif value == EMS_CONTROL_DISABLED and field == "control_register":
                    await self._async_drop_waiting_target_power()
                await self.device.ems_control.write(field, value)
                if field == "charging_current":
                    self._setpoint = value
        # A debounced refresh would delay the read-back of a quick second write.
        await self.async_refresh()

    async def async_set_target_power(self, power: int) -> None:
        """Write the EMS target power, which also enables EMS control."""
        self.validate_control_allowed()
        async with self._report_write_errors(), self._ems_lock:
            await self.device.ems_control.write("target_power", power)
            # A derived current is unknown until read, so the keep-alive writes no
            # old one.
            self._setpoint = (
                EMS_CHARGING_PAUSED_A if power == EMS_TARGET_POWER_PAUSED_W else None
            )
        await self.async_refresh()

    async def _async_drop_waiting_target_power(
        self, current: float | None = None
    ) -> None:
        """Replace a target power the Wallbox would still apply later on.

        A three-phase power can wait for up to a minute and would then overwrite
        whatever was written since. A single-phase power for the same current
        replaces it without interrupting charging.
        """
        ems = self.device.ems_control
        if not isinstance(ems, WallboxTargetPowerControl):
            return
        # Read now, as the Wallbox may have switched since the last poll.
        await ems.async_update()
        if not ems.waits_for_three_phases:
            return
        if current is None:
            current = ems.charging_current
        power = EMS_TARGET_POWER_PAUSED_W
        if (
            current is not None
            and EMS_MIN_CHARGING_CURRENT_A <= current <= EMS_MAX_CHARGING_CURRENT_A
        ):
            power = min(
                round(current * NOMINAL_VOLTAGE_V), EMS_MAX_SINGLE_PHASE_POWER_W
            )
        await ems.write("target_power", power)

    @asynccontextmanager
    async def _report_write_errors(self) -> AsyncIterator[None]:
        """Report a device failure while writing and read the Wallbox back."""
        try:
            yield
        except ModbusError as err:
            # Writes may have taken effect; read back without delaying the error.
            if not self._read_back_pending:
                self._read_back_pending = True
                self.config_entry.async_create_background_task(
                    self.hass, self.async_refresh(), "EMS read-back after failed write"
                )
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="write_failed",
                translation_placeholders={"error": str(err)},
            ) from err

    async def _async_switch_phases(self, phases: int, *, enable_ems: bool) -> None:
        """Write the phases, pausing a set charging current while the relays switch."""
        ems = self.device.ems_control
        async with self._phase_switch_lock:
            async with self._report_write_errors():
                # The setpoint to restore; None while charging needs no pause.
                setpoint: float | None = None
                try:
                    async with self._ems_lock:
                        # Read now, as another energy manager may have written.
                        await ems.async_update()
                        current = ems.charging_current
                        needs_pause = ems.relay_matrix != phases and (
                            current is not None
                            # Excludes 0 A (paused) and the cancel value 0xFFFF.
                            and EMS_CHARGING_PAUSED_A
                            < current
                            <= EMS_MAX_CHARGING_CURRENT_A
                        )
                        if enable_ems:
                            await ems.write("control_register", EMS_CONTROL_ENABLED)
                        if needs_pause:
                            # A read left from the last switch would see this pause.
                            self._async_cancel_settle_read()
                            setpoint = self._held_setpoint = current
                            await self._async_pause_for_switch()
                            self._setpoint = EMS_CHARGING_PAUSED_A
                        else:
                            await self._async_drop_waiting_target_power()
                    if setpoint is not None:
                        # Without the EMS lock, so new setpoints get through.
                        await self._async_wait_for_current_to_stop()
                    async with self._ems_lock:
                        await ems.write("relay_matrix", phases)
                finally:
                    if setpoint is not None:
                        await self._async_restore_setpoint(setpoint)
                        # Also after a failed phase write, unless a pause was set.
                        if self._setpoint != EMS_CHARGING_PAUSED_A:
                            self._async_schedule_settle_read()
            await self.async_refresh()

    async def _async_pause_for_switch(self) -> None:
        """Pause charging, together with a three-phase target power if there is one."""
        ems = self.device.ems_control
        if isinstance(ems, WallboxTargetPowerControl) and ems.is_three_phase_power:
            # It no longer applies and could undo the switch later on.
            await ems.write("target_power", EMS_TARGET_POWER_PAUSED_W)
        else:
            await ems.write("charging_current", EMS_CHARGING_PAUSED_A)

    @callback
    def _async_schedule_settle_read(self) -> None:
        """Read once more soon, so no 0 from the pause stays until the next poll."""
        if not self._shutdown_requested:
            self._cancel_settle_read = async_call_later(
                self.hass, PHASE_SWITCH_SETTLE_S, self._async_settle_read
            )

    @callback
    def _async_cancel_settle_read(self) -> None:
        """Drop the pending read after a phase switch, if any."""
        if self._cancel_settle_read is not None:
            self._cancel_settle_read()
            self._cancel_settle_read = None

    async def _async_settle_read(self, _now: datetime) -> None:
        """Read the values the Wallbox updated after a phase switch."""
        self._cancel_settle_read = None
        await self.async_refresh()

    async def _async_wait_for_current_to_stop(self) -> None:
        """Return once the meter shows no load, or after the maximum wait."""
        with suppress(TimeoutError):
            async with asyncio.timeout(PHASE_SWITCH_MAX_WAIT_S):
                while not (  # noqa: ASYNC110 - polls the Wallbox, no event exists
                    self.meter_detected and await self._async_is_current_stopped()
                ):
                    await asyncio.sleep(PHASE_SWITCH_CHECK_INTERVAL_S)

    async def _async_is_current_stopped(self) -> bool:
        """Read the meter and return whether no phase carries a load."""
        meter = self.device.meter
        try:
            await meter.async_update()
        except ModbusError:
            return False
        currents = (meter.current_l1, meter.current_l2, meter.current_l3)
        # A meter dropout reads zeros, which says nothing about the load.
        return meter.has_plausible_reference and all(
            (current := finite(value)) is not None
            and abs(current) < PHASE_SWITCH_IDLE_CURRENT_A
            for value in currents
        )

    async def _async_restore_setpoint(self, previous: float) -> None:
        """End the pause of a phase switch, trying again if the Wallbox fails."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + RESTORE_RETRY_WINDOW_S
        retried = False
        try:
            while True:
                try:
                    await self._async_write_held_setpoint(previous)
                    return
                except ModbusError:
                    # One request can outlast the window, so always try twice.
                    if retried and loop.time() >= deadline:
                        raise
                retried = True
                await asyncio.sleep(RESTORE_RETRY_INTERVAL_S)
        finally:
            self._held_setpoint = None

    async def _async_write_held_setpoint(self, previous: float) -> None:
        """Write the held setpoint unless a newer one is already in place."""
        ems = self.device.ems_control
        async with self._ems_lock:
            setpoint = self._held_setpoint
            # A pause from Home Assistant has been written already.
            if setpoint is not None and setpoint != EMS_CHARGING_PAUSED_A:
                await ems.async_update()
                current = ems.charging_current
                # Another energy manager's setpoint beats the one from before.
                if setpoint == previous and current != EMS_CHARGING_PAUSED_A:
                    self._setpoint = current
                else:
                    await ems.write("charging_current", setpoint)
                    self._setpoint = setpoint
            # Cleared under the lock, so no later write gets held and lost.
            self._held_setpoint = None

    async def async_wait_for_phase_switch(self) -> None:
        """Wait until no phase switch is running."""
        async with self._phase_switch_lock:
            pass

    async def async_restart_wallbox(self) -> None:
        """Restart the Wallbox through its web interface."""
        self.validate_not_updating()
        data = self.config_entry.data
        # A restart during a phase switch would leave charging paused. Wait for the
        # web interface first, so a slow one does not hold up a phase switch.
        async with self.web_lock, self._phase_switch_lock:
            try:
                token = await async_sign_in(self.hass, data, self.serial)
                # Set first, as a failed request may have arrived nevertheless.
                self.restarting_until = self.hass.loop.time() + RESTART_MAX_S
                await async_restart(self.hass, data[CONF_HOST], token)
            except WebError as err:
                if isinstance(err, WebLoginRejected):
                    self.config_entry.async_start_reauth(self.hass)
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key=RESTART_ERROR_KEYS.get(type(err), "restart_failed"),
                ) from err

    @property
    def is_updating(self) -> bool:
        """Return whether a firmware update runs, or may still run after a reload."""
        request = self.config_entry.data.get(CONF_UPDATE_REQUEST)
        return self.installing or (
            request is not None
            and abs(dt_util.utcnow().timestamp() - request["time"]) < INSTALL_MAX_RUN_S
        )

    @callback
    def async_store_update_request(self, version: str) -> None:
        """Remember an update request until its result is known."""
        request = {"version": version, "time": dt_util.utcnow().timestamp()}
        self.hass.config_entries.async_update_entry(
            self.config_entry,
            data={**self.config_entry.data, CONF_UPDATE_REQUEST: request},
        )

    @callback
    def async_clear_update_request(self) -> None:
        """Forget the update request, as its result is known or no longer expected."""
        data = dict(self.config_entry.data)
        data.pop(CONF_UPDATE_REQUEST, None)
        self.hass.config_entries.async_update_entry(self.config_entry, data=data)

    def validate_not_updating(self) -> None:
        """Reject what must not happen during a firmware update."""
        if self.is_updating:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="install_running"
            )

    def validate_control_allowed(self) -> None:
        """Reject writes unless the user allowed control by Home Assistant."""
        if not self.control_allowed:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="control_not_allowed",
            )

    @property
    def controls_target_power(self) -> bool:
        """Return whether Home Assistant sets the target power."""
        return (
            self.control_allowed
            # Fixed until the next setup, unlike the identity, so that the entities
            # and the actions always agree.
            and isinstance(self.device.ems_control, WallboxTargetPowerControl)
            and get_control_method(self.config_entry) == CONTROL_METHOD_POWER
        )

    @property
    def controls_current(self) -> bool:
        """Return whether Home Assistant sets the charging current and the phases."""
        return self.control_allowed and not self.controls_target_power

    def validate_current_control(self) -> None:
        """Reject a charging current or phases while the target power is set instead."""
        if self.controls_target_power:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="target_power_control",
            )

    def validate_target_power_control(self) -> None:
        """Reject a target power unless the Wallbox and the control method allow it."""
        self.validate_control_allowed()
        if not isinstance(self.device.ems_control, WallboxTargetPowerControl):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="target_power_not_supported",
            )
        if not self.controls_target_power:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="current_control",
            )

    @property
    def max_target_power(self) -> int:
        """Return the highest target power for the power class of the Wallbox."""
        if self.device.identity.is_11_kw:
            return MAX_TARGET_POWER_11_KW_W
        return EMS_MAX_TARGET_POWER_W

    def validate_ems_current(self, current: float) -> None:
        """Reject EMS currents the Wallbox cannot charge with."""
        # Negated, so that NaN is rejected as well.
        if current != EMS_CHARGING_PAUSED_A and not (
            current >= EMS_MIN_CHARGING_CURRENT_A
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="current_below_minimum",
                translation_placeholders={
                    "min_current": str(EMS_MIN_CHARGING_CURRENT_A)
                },
            )
        if self.device.identity.is_11_kw and current > MAX_CURRENT_11_KW_A:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="current_limit_11_kw",
                translation_placeholders={"max_current": str(MAX_CURRENT_11_KW_A)},
            )
        if current > EMS_MAX_CHARGING_CURRENT_A:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="current_above_maximum",
                translation_placeholders={
                    "max_current": str(EMS_MAX_CHARGING_CURRENT_A)
                },
            )

    def validate_target_power(self, power: float) -> None:
        """Reject target powers the Wallbox cannot charge with."""
        if not power.is_integer():
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="target_power_not_whole",
            )
        if power != EMS_TARGET_POWER_PAUSED_W and power < EMS_MIN_TARGET_POWER_W:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="target_power_below_minimum",
                translation_placeholders={"min_power": str(EMS_MIN_TARGET_POWER_W)},
            )
        if power > self.max_target_power:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="target_power_above_maximum",
                translation_placeholders={"max_power": str(self.max_target_power)},
            )
        if (
            self.device.identity.is_11_kw
            and MAX_SINGLE_PHASE_POWER_11_KW_W < power < EMS_MIN_THREE_PHASE_POWER_W
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="target_power_gap_11_kw",
                translation_placeholders={
                    "min_single_phase": str(EMS_MIN_TARGET_POWER_W),
                    "max_single_phase": str(MAX_SINGLE_PHASE_POWER_11_KW_W),
                    "min_three_phases": str(EMS_MIN_THREE_PHASE_POWER_W),
                    "max_three_phases": str(MAX_TARGET_POWER_11_KW_W),
                },
            )

    async def async_shutdown(self) -> None:
        """Stop the timers together with polling."""
        await super().async_shutdown()
        self._async_cancel_keep_alive()
        self._async_cancel_settle_read()

    @callback
    def _async_schedule_keep_alive(self) -> None:
        """Run the keep-alive timer at a pace matching the current EMS timeout."""
        timeout_period = self.device.ems_control.timeout_period
        interval = None
        # A read-back can finish after unload, which must not restart the timer.
        if self.control_allowed and timeout_period and not self._shutdown_requested:
            interval = max(
                KEEP_ALIVE_MIN_INTERVAL,
                timedelta(seconds=timeout_period / KEEP_ALIVE_WRITES_PER_TIMEOUT),
            )
        if interval == self._keep_alive_interval:
            return
        self._async_cancel_keep_alive()
        if interval is None:
            return
        self._keep_alive_interval = interval
        self._cancel_keep_alive = async_track_time_interval(
            self.hass, self._async_keep_alive, interval, name="EMS keep-alive"
        )

    @callback
    def _async_cancel_keep_alive(self) -> None:
        """Stop the keep-alive timer if it runs."""
        if self._cancel_keep_alive is not None:
            self._cancel_keep_alive()
            self._cancel_keep_alive = None
        self._keep_alive_interval = None

    async def _async_keep_alive(self, _now: datetime) -> None:
        """Rewrite the charging current setpoint to reset the EMS timeout.

        It also holds the current of a target power. The target power itself is
        never rewritten, as it can be older than the current.
        """
        ems = self.device.ems_control
        async with self._ems_lock:
            # The entry may have been unloaded while waiting for the lock.
            if self._shutdown_requested or self._setpoint is None:
                return
            try:
                # The pause of a phase switch must stay, whatever is read.
                if self._held_setpoint is None:
                    await self._async_read_setpoint()
                if (
                    self._shutdown_requested
                    or not ems.is_enabled
                    or self._setpoint is None
                ):
                    return
                await ems.write("charging_current", self._setpoint)
            except ModbusError as err:
                if not self._keep_alive_failed:
                    _LOGGER.warning("EMS keep-alive write failed: %s", err)
                self._keep_alive_failed = True
                return
        if self._keep_alive_failed:
            _LOGGER.info("EMS keep-alive write succeeded again")
        self._keep_alive_failed = False

    async def _async_read_setpoint(self) -> None:
        """Read the setpoint, as another energy manager may have written it."""
        ems = self.device.ems_control
        try:
            await ems.async_update()
        except UNREACHABLE_ERRORS:
            raise
        except ModbusError:
            # The last known setpoint still keeps the Wallbox from falling back.
            return
        self._setpoint = ems.charging_current


class KathreinFirmwareCoordinator(DataUpdateCoordinator[FirmwareInfo]):
    """Check the firmware versions through the web interface, apart from Modbus."""

    config_entry: KathreinConfigEntry

    def __init__(self, hass: HomeAssistant, wallbox: KathreinCoordinator) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=wallbox.config_entry,
            name=f"{DEVICE_NAME} firmware",
            update_interval=FIRMWARE_CHECK_INTERVAL,
        )
        self.wallbox = wallbox
        # Not set for the check that only reads the result of the search before.
        self._search_due = True
        self._cancel_search_result_read: CALLBACK_TYPE | None = None
        # Loop time since which the Wallbox has not answered during an update.
        self._install_silent_since: float | None = None

    @property
    def install_restart_progress(self) -> float | None:
        """Return the elapsed share of the expected restart that ends an update."""
        if self._install_silent_since is None:
            return None
        return (self.hass.loop.time() - self._install_silent_since) / INSTALL_RESTART_S

    async def _async_update_data(self) -> FirmwareInfo:
        """Read the versions and let the Wallbox search for a new one."""
        search_due, self._search_due = self._search_due, True
        entry = self.config_entry
        host = entry.data[CONF_HOST]
        try:
            # Do not try a rejected password again while the user is asked for it.
            if any(entry.async_get_active_flows(self.hass, {SOURCE_REAUTH})):
                raise WebLoginRejected
            async with self.wallbox.web_lock:
                token = await async_sign_in(self.hass, entry.data, self.wallbox.serial)
                firmware = await async_read_firmware(self.hass, host, token)
                self._async_settle_update_request(firmware)
                if search_due and not self.wallbox.is_updating:
                    with suppress(WebError):
                        await async_search_firmware(self.hass, host, token)
                    self._async_schedule_search_result_read()
        except WebLoginRejected as err:
            # Starts reauthentication and stops further checks until a reload.
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="web_login_rejected"
            ) from err
        except WebError as err:
            if isinstance(err, WebLoginLocked):
                # More logins could prolong a lock.
                retry_after = FIRMWARE_CHECK_INTERVAL.total_seconds()
            elif self.wallbox.is_updating:
                retry_after = INTERRUPTED_INSTALL_CHECK_INTERVAL.total_seconds()
            else:
                retry_after = FIRMWARE_CHECK_RETRY_S
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="firmware_check_failed",
                retry_after=retry_after,
            ) from err
        self.update_interval = (
            INTERRUPTED_INSTALL_CHECK_INTERVAL
            if self.wallbox.is_updating
            else FIRMWARE_CHECK_INTERVAL
        )
        return firmware

    @callback
    def _async_schedule_search_result_read(self) -> None:
        """Read the versions again once the Wallbox had time to search."""
        self._async_cancel_search_result_read()
        if not self._shutdown_requested:
            self._cancel_search_result_read = async_call_later(
                self.hass, FIRMWARE_SEARCH_S, self._async_read_search_result
            )

    @callback
    def _async_cancel_search_result_read(self) -> None:
        """Drop the pending read after a search, if any."""
        if self._cancel_search_result_read is not None:
            self._cancel_search_result_read()
            self._cancel_search_result_read = None

    async def _async_read_search_result(self, _now: datetime) -> None:
        """Read the versions without another search."""
        self._cancel_search_result_read = None
        self._search_due = False
        await self.async_refresh()

    async def async_shutdown(self) -> None:
        """Stop the pending read together with the checks."""
        await super().async_shutdown()
        self._async_cancel_search_result_read()

    @callback
    def _async_settle_update_request(self, firmware: FirmwareInfo) -> None:
        """Forget an update request once the Wallbox runs its version."""
        request = self.config_entry.data.get(CONF_UPDATE_REQUEST)
        if request and request["version"] == firmware.installed_version:
            self.wallbox.async_clear_update_request()

    async def async_install(self) -> None:
        """Install the latest version and return once the Wallbox runs it."""
        self.wallbox.validate_not_updating()
        # A check may find another version while this waits for the locks.
        shown = self.data
        self.wallbox.installing = True
        try:
            await self.wallbox.async_wait_for_phase_switch()
            async with self.wallbox.web_lock:
                token = await self._async_start_update(shown)
                await self._async_wait_for_version(shown.latest_version, token)
        except asyncio.CancelledError:
            if self.wallbox.is_updating:
                # Nobody waits for the version any more, so check for it soon.
                self.update_interval = INTERRUPTED_INSTALL_CHECK_INTERVAL
                self.async_set_updated_data(shown)
            raise
        finally:
            self.wallbox.installing = False
            self._install_silent_since = None

    async def _async_start_update(self, shown: FirmwareInfo) -> str:
        """Start the update if nothing speaks against it and return the token."""
        entry = self.config_entry
        host = entry.data[CONF_HOST]
        if self.hass.loop.time() < self.wallbox.restarting_until:
            # The restart could interrupt the update.
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="install_restarting"
            )
        try:
            token = await async_sign_in(self.hass, entry.data, self.wallbox.serial)
            firmware = await async_read_firmware(self.hass, host, token)
            if firmware != shown:
                # The user agreed to a different update than the Wallbox would install.
                self.async_set_updated_data(firmware)
                raise not_offered_error(shown.latest_version)
            if await async_is_in_mesh(self.hass, host, token):
                # Unclear which Wallbox of a mesh the request would update.
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="install_mesh"
                )
            await self._async_validate_not_charging()
            self.wallbox.async_store_update_request(shown.latest_version)
            try:
                await async_start_update(self.hass, host, token)
            except WebError:
                self.wallbox.async_clear_update_request()
                raise
        except WebError as err:
            if isinstance(err, WebLoginRejected):
                entry.async_start_reauth(self.hass)
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key=INSTALL_ERROR_KEYS.get(type(err), "install_failed"),
            ) from err
        return token

    async def _async_validate_not_charging(self) -> None:
        """Reject an update unless the Wallbox reports right now that it is idle."""
        await self.wallbox.async_refresh()
        state = self.wallbox.device.evse.charging_state
        if not self.wallbox.last_update_success or state in (
            None,
            ChargingState.CHARGING_ACTIVE,
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="install_charging"
            )

    async def _async_wait_for_version(self, version: str, token: str) -> None:
        """Wait until the Wallbox runs the version, whose restart ends the token."""
        entry = self.config_entry
        valid_token: str | None = token
        # Loop time after which an old version means that the update failed.
        settled_at: float | None = None
        try:
            async with asyncio.timeout(INSTALL_MAX_WAIT_S):
                # After a reload, the new coordinator checks the version instead.
                while not self._shutdown_requested:
                    try:
                        if valid_token is None:
                            valid_token = await async_sign_in(
                                self.hass, entry.data, self.wallbox.serial
                            )
                        firmware = await async_read_firmware(
                            self.hass, entry.data[CONF_HOST], valid_token
                        )
                        if firmware.installed_version == version:
                            self.wallbox.async_clear_update_request()
                            self.async_set_updated_data(firmware)
                            return
                        if settled_at is None:
                            # The token still works, so there was no restart.
                            self._install_silent_since = None
                        elif self.hass.loop.time() >= settled_at:
                            self._async_reject_version(firmware, version)
                    except WebTokenRejected:
                        valid_token = None
                        # Another login can end the token too, but without silence.
                        if (
                            settled_at is None
                            and self._install_silent_since is not None
                        ):
                            settled_at = (
                                self.hass.loop.time() + INSTALL_VERSION_SETTLE_S
                            )
                    except WebLoginLocked, WebLoginRejected:
                        # More logins would not help and could prolong a lock.
                        raise
                    except WebError:
                        _LOGGER.debug("The Wallbox does not answer during the update")
                        if self._install_silent_since is None:
                            self._install_silent_since = self.hass.loop.time()
                    await asyncio.sleep(INSTALL_CHECK_INTERVAL_S)
                raise WebError
        except (TimeoutError, WebError) as err:
            if isinstance(err, TimeoutError):
                self.wallbox.async_clear_update_request()
            if isinstance(err, WebLoginRejected):
                entry.async_start_reauth(self.hass)
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="install_not_confirmed",
                translation_placeholders={"version": version},
            ) from err

    @callback
    def _async_reject_version(self, firmware: FirmwareInfo, version: str) -> None:
        """Report an update after which the Wallbox runs a different version."""
        self.wallbox.async_clear_update_request()
        self.async_set_updated_data(firmware)
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="install_wrong_version",
            translation_placeholders={
                "version": version,
                "installed_version": firmware.installed_version,
            },
        )


type KathreinConfigEntry = ConfigEntry[KathreinCoordinator]
