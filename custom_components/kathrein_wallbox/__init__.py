"""Kathrein Wallbox integration setup."""

from typing import Any

from homeassistant.components.modbus import async_get_unit
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HassJob, HomeAssistant, callback
from homeassistant.helpers import config_validation as cv, issue_registry as ir
from homeassistant.helpers.typing import ConfigType
from modbus_connection import ModbusTcpParams

from .const import (
    CONF_UNIT_ID,
    DOMAIN,
    EXPECTED_MAPPING_VERSION,
    ISSUES_URL,
    PLATFORMS,
)
from .coordinator import KathreinConfigEntry, KathreinCoordinator
from .model import WallboxIdentity
from .services import async_setup_services

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

ISSUE_INVALID_PHASE_ROTATION = "invalid_phase_rotation"
ISSUE_UNSUPPORTED_MAPPING_VERSION = "unsupported_mapping_version"

# Drop with minimum HA 2026.11: a linked repair issue follows its config entry.
CAN_LINK_ISSUES = hasattr(ir.IssueRegistry, "async_clear_config_entry")


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the Kathrein Wallbox integration."""
    async_setup_services(hass)
    return True


def _issue_entry_link(entry_id: str) -> dict[str, Any]:
    """Return the arguments that link a repair issue to its config entry."""
    return {"config_entry_id": entry_id} if CAN_LINK_ISSUES else {}


def _phase_rotation_issue_id(entry: KathreinConfigEntry) -> str:
    """Return the repair issue ID for the phase rotation of one Wallbox."""
    return f"{ISSUE_INVALID_PHASE_ROTATION}_{entry.entry_id}"


@callback
def _async_check_phase_rotation(
    hass: HomeAssistant, entry: KathreinConfigEntry, identity: WallboxIdentity
) -> None:
    """Raise a repair issue while the Wallbox reports an invalid phase rotation."""
    issue_id = _phase_rotation_issue_id(entry)
    line_mapping = identity.invalid_phase_rotation
    if line_mapping is None:
        ir.async_delete_issue(hass, DOMAIN, issue_id)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        **_issue_entry_link(entry.entry_id),
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_INVALID_PHASE_ROTATION,
        translation_placeholders={
            "title": entry.title,
            "line_mapping": line_mapping.name.replace("_", "-"),
        },
    )


def _mapping_version_issue_id(entry: KathreinConfigEntry) -> str:
    """Return the repair issue ID for the mapping version of one Wallbox."""
    return f"{ISSUE_UNSUPPORTED_MAPPING_VERSION}_{entry.entry_id}"


@callback
def _async_check_mapping_version(
    hass: HomeAssistant, entry: KathreinConfigEntry, identity: WallboxIdentity
) -> None:
    """Raise a repair issue while the Wallbox reports an unsupported mapping."""
    issue_id = _mapping_version_issue_id(entry)
    version = identity.mapping_version
    # No register map has version 0, so it says nothing about the firmware.
    if not version:
        return
    if version == EXPECTED_MAPPING_VERSION:
        ir.async_delete_issue(hass, DOMAIN, issue_id)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        **_issue_entry_link(entry.entry_id),
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_UNSUPPORTED_MAPPING_VERSION,
        translation_placeholders={
            "title": entry.title,
            "mapping_version": str(version),
            "supported_version": str(EXPECTED_MAPPING_VERSION),
            "issues_url": ISSUES_URL,
        },
    )


async def async_setup_entry(hass: HomeAssistant, entry: KathreinConfigEntry) -> bool:
    """Set up a Wallbox config entry."""
    params = ModbusTcpParams(
        host=entry.data[CONF_HOST],
        port=int(entry.data[CONF_PORT]),
    )
    unit = async_get_unit(hass, entry, params, int(entry.data[CONF_UNIT_ID]))
    coordinator = KathreinCoordinator(hass, entry, unit)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    # A running phase switch restores the setpoint before Home Assistant stops.
    entry.async_on_unload(
        hass.async_add_shutdown_job(HassJob(coordinator.async_wait_for_phase_switch))
    )
    _async_check_phase_rotation(hass, entry, coordinator.device.identity)

    @callback
    def _async_on_poll() -> None:
        _async_check_mapping_version(hass, entry, coordinator.device.identity)

    _async_on_poll()
    entry.async_on_unload(coordinator.async_add_listener(_async_on_poll))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: KathreinConfigEntry) -> bool:
    """Unload platforms for a Wallbox config entry."""
    # The connection closes on unload, so let a phase switch finish first.
    await entry.runtime_data.async_wait_for_phase_switch()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: KathreinConfigEntry) -> None:
    """Remove the repair issues of a deleted Wallbox."""
    # Only needed before Home Assistant 2026.11, see AGENTS.md.
    ir.async_delete_issue(hass, DOMAIN, _phase_rotation_issue_id(entry))
    ir.async_delete_issue(hass, DOMAIN, _mapping_version_issue_id(entry))
