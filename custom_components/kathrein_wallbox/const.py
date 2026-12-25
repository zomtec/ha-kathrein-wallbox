"""Constants for the Kathrein Wallbox integration."""

from collections.abc import Mapping
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_SCAN_INTERVAL, Platform
from modbus_connection import ModbusTcpParams

DOMAIN = "kathrein_wallbox"
MANUFACTURER = "KATHREIN Digital Systems GmbH"
DEVICE_NAME = "Kathrein Wallbox"
DEFAULT_PORT = 502
# The device ignores the unit ID; the manual recommends 0 (broadcast).
DEFAULT_UNIT_ID = 0
MIN_PORT = 1
MAX_PORT = 65535
MIN_UNIT_ID = 0
MAX_UNIT_ID = 255
DEFAULT_SCAN_INTERVAL = timedelta(seconds=15)
MIN_SCAN_INTERVAL_SECONDS = 5
MAX_SCAN_INTERVAL_SECONDS = 300
CONF_ALLOW_CONTROL = "allow_control"
# Setpoints Home Assistant writes; only asked for if the Wallbox offers both methods.
CONF_CONTROL_METHOD = "control_method"
CONTROL_METHOD_CURRENT = "current_and_phases"
CONTROL_METHOD_POWER = "target_power"
CONTROL_METHODS = (CONTROL_METHOD_CURRENT, CONTROL_METHOD_POWER)
# Result of the meter check; a detected meter is never reported missing again.
CONF_METER_DETECTED = "meter_detected"
# Version and time of an update request whose result is not known yet. Stored, so no
# second request is sent after a reload or a restart of Home Assistant.
CONF_UPDATE_REQUEST = "update_request"
# Off by default so Home Assistant does not fight an existing energy manager.
DEFAULT_ALLOW_CONTROL = False
# Register mapping versions this integration supports, oldest first.
SUPPORTED_MAPPING_VERSIONS = (0x0002, 0x0003)
ISSUES_URL = "https://github.com/zomtec/ha-kathrein-wallbox/issues"

PLATFORMS = (
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.UPDATE,
)

CONF_UNIT_ID = "unit_id"
# Optional Modbus proxy; the host always stays the address of the Wallbox.
CONF_PROXY_HOST = "proxy_host"
CONF_PROXY_PORT = "proxy_port"


def without_proxy(data: Mapping[str, Any]) -> dict[str, Any]:
    """Return the connection data that reaches the Wallbox directly."""
    return {
        key: value
        for key, value in data.items()
        if key not in (CONF_PROXY_HOST, CONF_PROXY_PORT)
    }


def get_modbus_params(data: Mapping[str, Any]) -> ModbusTcpParams:
    """Return the Modbus address: the proxy if there is one, else the Wallbox."""
    if CONF_PROXY_HOST in data:
        return ModbusTcpParams(
            host=data[CONF_PROXY_HOST], port=int(data[CONF_PROXY_PORT])
        )
    return ModbusTcpParams(host=data[CONF_HOST], port=int(data[CONF_PORT]))


def get_scan_interval(entry: ConfigEntry) -> timedelta:
    """Return the polling interval from the entry options or the default."""
    if CONF_SCAN_INTERVAL not in entry.options:
        return DEFAULT_SCAN_INTERVAL
    return timedelta(seconds=entry.options[CONF_SCAN_INTERVAL])


def get_allow_control(entry: ConfigEntry) -> bool:
    """Return whether the user allows Home Assistant to write to the Wallbox."""
    return bool(entry.options.get(CONF_ALLOW_CONTROL, DEFAULT_ALLOW_CONTROL))


def get_control_method(entry: ConfigEntry) -> str:
    """Return the chosen control method; a Wallbox may not support the target power."""
    return str(entry.options.get(CONF_CONTROL_METHOD, CONTROL_METHOD_CURRENT))
