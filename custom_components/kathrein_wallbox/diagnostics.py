"""Diagnostics for the Kathrein Wallbox integration."""

import re
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from modbus_connection import ModbusConnectionError, ModbusError, ModbusTimeoutError

from .const import (
    CONF_METER_DETECTED,
    CONF_PROXY_HOST,
    get_allow_control,
    get_control_method,
    get_scan_interval,
)
from .coordinator import KathreinConfigEntry, KathreinCoordinator
from .model import (
    COMPONENT_EMS_CONTROL,
    COMPONENT_EVSE,
    COMPONENT_IDENTITY,
    COMPONENT_METER,
    COMPONENT_SESSION_ENERGY,
    SERIAL_ADDRESS,
    SERIAL_REGISTER_COUNT,
)

# Components whose raw registers are safe to share; the charging session is private.
RAW_COMPONENTS = (
    COMPONENT_IDENTITY,
    COMPONENT_EVSE,
    COMPONENT_EMS_CONTROL,
    COMPONENT_METER,
    COMPONENT_SESSION_ENERGY,
)
BLOCK_OK = "ok"
BLOCK_NOT_READ = "not read"
REDACTED = "**REDACTED**"
# IPv4 addresses and anything shaped like an IPv6 address.
IP_ADDRESS_PATTERN = re.compile(
    r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.]*\d)"
    r"|(?<![\w:])(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4}(?:%\w+)?",
    re.IGNORECASE,
)

type Registers = dict[str, dict[int, int | bool]]


def _redact_text(entry: KathreinConfigEntry, text: str) -> str:
    """Remove the configured hosts, the serial number and IP addresses from a text."""
    hosts = [entry.data.get(CONF_HOST), entry.data.get(CONF_PROXY_HOST)]
    secrets = [secret for secret in (*hosts, entry.unique_id) if secret]
    # Longest first, as one host name can be part of the other.
    for secret in sorted(secrets, key=len, reverse=True):
        text = re.sub(re.escape(secret), REDACTED, text, flags=re.IGNORECASE)
    return IP_ADDRESS_PATTERN.sub(REDACTED, text)


def _describe_error(entry: KathreinConfigEntry, err: BaseException) -> str:
    """Return the type and redacted message of an error."""
    return f"{type(err).__name__}: {_redact_text(entry, str(err))}"


async def _async_read_blocks(
    entry: KathreinConfigEntry, coordinator: KathreinCoordinator
) -> tuple[Registers, dict[str, str]]:
    """Read each block on its own, so one failure does not hide the others.

    Device.async_read_raw() would drop every block as soon as one of them fails.
    """
    registers: Registers = {}
    blocks = dict.fromkeys(RAW_COMPONENTS, BLOCK_NOT_READ)
    for name in RAW_COMPONENTS:
        try:
            raw = await getattr(coordinator.device, name).async_read_raw(notify=False)
        except ModbusError as err:
            blocks[name] = _describe_error(entry, err)
            # A dead link would only make every further block wait for a timeout.
            if isinstance(err, ModbusConnectionError) or (
                isinstance(err, ModbusTimeoutError) and BLOCK_OK not in blocks.values()
            ):
                break
            continue
        blocks[name] = BLOCK_OK
        for register_type, values in raw.items():
            registers.setdefault(register_type, {}).update(values)

    holding = registers.get("holding", {})
    for address in range(SERIAL_ADDRESS, SERIAL_ADDRESS + SERIAL_REGISTER_COUNT):
        holding.pop(address, None)
    return registers, blocks


async def _async_coordinator_diagnostics(
    entry: KathreinConfigEntry, coordinator: KathreinCoordinator
) -> dict[str, Any]:
    """Return what a loaded entry knows and what the Wallbox answers right now."""
    registers, blocks = await _async_read_blocks(entry, coordinator)
    report = coordinator.data
    error = coordinator.last_exception
    return {
        "model": coordinator.device.identity.device_type,
        "mapping_version": coordinator.device.identity.mapping_version,
        "meter_detected": coordinator.meter_detected,
        "meter_available": COMPONENT_METER in report.updated,
        "session_energy_available": COMPONENT_SESSION_ENERGY in report.updated,
        "last_update_success": coordinator.last_update_success,
        # Kept by Home Assistant after a recovery; see last_update_success.
        "last_error": error and _describe_error(entry, error.__cause__ or error),
        "last_successful_poll": {
            "updated": sorted(report.updated),
            "failed": {
                name: _describe_error(entry, err) for name, err in report.failed.items()
            },
        },
        "register_blocks": blocks,
        "registers": registers,
    }


def _unloaded_diagnostics(
    hass: HomeAssistant, entry: KathreinConfigEntry
) -> dict[str, Any]:
    """Return what is stored about an entry that is not set up."""
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    return {
        "model": next((device.model for device in devices), None),
        "meter_detected": entry.data.get(CONF_METER_DETECTED),
        "last_error": entry.reason and _redact_text(entry, entry.reason),
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant,
    entry: KathreinConfigEntry,
) -> dict[str, Any]:
    """Return settings, errors and raw registers without private data."""
    diagnostics: dict[str, Any] = {
        "entry_state": entry.state.value,
        "scan_interval_seconds": get_scan_interval(entry).total_seconds(),
        "allow_control": get_allow_control(entry),
        "control_method": get_control_method(entry),
    }
    # runtime_data only exists while the entry is loaded.
    if entry.state is not ConfigEntryState.LOADED:
        return diagnostics | _unloaded_diagnostics(hass, entry)
    coordinator = entry.runtime_data
    return diagnostics | await _async_coordinator_diagnostics(entry, coordinator)
