"""Constants for the Kathrein Wallbox integration."""

from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_SCAN_INTERVAL, Platform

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
# Result of the meter check; a detected meter is never reported missing again.
CONF_METER_DETECTED = "meter_detected"
# Off by default so Home Assistant does not fight an existing energy manager.
DEFAULT_ALLOW_CONTROL = False
# Register mapping version this integration supports.
EXPECTED_MAPPING_VERSION = 0x0002
ISSUES_URL = "https://github.com/zomtec/ha-kathrein-wallbox/issues"

PLATFORMS = (
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.NUMBER,
    Platform.SELECT,
)

CONF_UNIT_ID = "unit_id"


def get_scan_interval(entry: ConfigEntry) -> timedelta:
    """Return the polling interval from the entry options or the default."""
    if CONF_SCAN_INTERVAL not in entry.options:
        return DEFAULT_SCAN_INTERVAL
    return timedelta(seconds=entry.options[CONF_SCAN_INTERVAL])


def get_allow_control(entry: ConfigEntry) -> bool:
    """Return whether the user allows Home Assistant to write to the Wallbox."""
    return bool(entry.options.get(CONF_ALLOW_CONTROL, DEFAULT_ALLOW_CONTROL))
