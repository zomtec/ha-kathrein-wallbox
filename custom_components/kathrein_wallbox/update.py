"""Update platform for the firmware of the Kathrein Wallbox."""

import re
from datetime import datetime, timedelta
from html import unescape
from typing import Any

from awesomeversion import AwesomeVersion, AwesomeVersionCompareException
from homeassistant.components.update import (
    UpdateDeviceClass,
    UpdateEntity,
    UpdateEntityFeature,
)
from homeassistant.const import CONF_PASSWORD, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import (
    KathreinConfigEntry,
    KathreinCoordinator,
    KathreinFirmwareCoordinator,
    not_offered_error,
)
from .entity import (
    async_setup_optional_entity,
    wallbox_device_info,
    wallbox_unique_id,
)

# With a limit, a second install call would wait and then start the update again.
PARALLEL_UPDATES = 0

FIRMWARE_KEY = "firmware"

PROGRESS_INTERVAL = timedelta(seconds=2)
# Only the expected version completes an update, however long the restart takes.
MAX_UNCONFIRMED_PERCENTAGE = 99

LINE_BREAK = re.compile(r"<br\s*/?>", re.IGNORECASE)
HTML_TAG = re.compile(r"</?[a-z!][^<>]*>", re.IGNORECASE)
VERSION_HEADING = re.compile(r"Version\s+(\d+(?:\.\d+)+)\b")
MARKDOWN_PUNCTUATION = re.compile(r"([!-/:-@\[-`{-~])")
BULLET = "- "


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KathreinConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the firmware entity if a web interface password is stored."""
    async_setup_optional_entity(
        hass,
        entry.runtime_data,
        async_add_entities,
        Platform.UPDATE,
        FIRMWARE_KEY,
        KathreinFirmwareEntity,
        allowed=CONF_PASSWORD in entry.data,
    )


def _is_newer(version: str, installed_version: str) -> bool:
    """Return whether a version is newer; one that cannot be compared is not."""
    try:
        return AwesomeVersion(version) > installed_version
    except AwesomeVersionCompareException:
        return False


def _to_markdown(line: str) -> str:
    """Return a line as Markdown that shows its text literally, without links."""
    bullet = BULLET if line.startswith(BULLET) else ""
    return bullet + MARKDOWN_PUNCTUATION.sub(r"\\\1", line.removeprefix(bullet))


def format_changes(changes: str, installed_version: str) -> str | None:
    """Return the changes since the installed version, or its own if it is the latest.

    The text comes from the Wallbox and is not trusted, so no HTML is kept.
    """
    text = unescape(HTML_TAG.sub("", LINE_BREAK.sub("\n", changes)))
    # Version and Markdown lines of each section, newest version first.
    sections: list[tuple[str | None, list[str]]] = []
    for line in filter(None, map(str.strip, text.splitlines())):
        heading = VERSION_HEADING.match(line)
        if heading:
            sections.append((heading[1], [f"## {_to_markdown(line)}\n"]))
            continue
        if not sections:
            sections.append((None, []))
        sections[-1][1].append(_to_markdown(line))
    versions = {version for version, _ in sections if version}
    shown = (
        {version for version in versions if _is_newer(version, installed_version)}
        or versions & {installed_version}
        or versions
    )
    return (
        "\n\n".join(
            "\n".join(lines)
            for version, lines in sections
            if version is None or version in shown
        )
        or None
    )


class KathreinFirmwareEntity(
    CoordinatorEntity[KathreinFirmwareCoordinator], UpdateEntity
):
    """Show the installed and the latest firmware version and install the latest."""

    _attr_has_entity_name = True
    _attr_device_class = UpdateDeviceClass.FIRMWARE
    _attr_supported_features = (
        UpdateEntityFeature.INSTALL
        | UpdateEntityFeature.PROGRESS
        | UpdateEntityFeature.RELEASE_NOTES
    )

    def __init__(self, wallbox: KathreinCoordinator) -> None:
        super().__init__(KathreinFirmwareCoordinator(wallbox.hass, wallbox))
        self._attr_unique_id = wallbox_unique_id(wallbox.serial, FIRMWARE_KEY)
        self._attr_device_info = wallbox_device_info(wallbox)

    async def async_added_to_hass(self) -> None:
        """Start the first check without making the setup wait for it."""
        await super().async_added_to_hass()
        self.coordinator.config_entry.async_create_background_task(
            self.hass, self.coordinator.async_refresh(), "Firmware check"
        )

    @property
    def available(self) -> bool:
        """Report unavailable until the first check and after a failed one."""
        return super().available and self.coordinator.data is not None

    @property
    def installed_version(self) -> str | None:
        """Return the version running on the Wallbox."""
        return self.coordinator.data.installed_version if self.available else None

    @property
    def latest_version(self) -> str | None:
        """Return the latest version the Wallbox has found."""
        return self.coordinator.data.latest_version if self.available else None

    @property
    def update_percentage(self) -> int | None:
        """Return the progress of the restart; none is known for the steps before."""
        progress = self.coordinator.install_restart_progress
        if progress is None:
            return None
        return min(int(progress * 100), MAX_UNCONFIRMED_PERCENTAGE)

    @callback
    def _async_show_progress(self, _now: datetime) -> None:
        """Update the percentage between two answers of the Wallbox."""
        self.async_write_ha_state()

    def version_is_newer(self, latest_version: str, installed_version: str) -> bool:
        """Offer no version that Home Assistant cannot compare."""
        return _is_newer(latest_version, installed_version)

    async def async_release_notes(self) -> str | None:
        """Return the changes that come with the latest version."""
        firmware = self.coordinator.data
        return format_changes(firmware.changes, firmware.installed_version)

    async def async_install(
        self, version: str | None, backup: bool, **kwargs: Any
    ) -> None:
        """Install the latest version and show the progress of the restart."""
        firmware = self.coordinator.data
        if not _is_newer(firmware.latest_version, firmware.installed_version):
            raise not_offered_error(firmware.latest_version)
        self._attr_in_progress = True
        self.async_write_ha_state()
        stop_progress = async_track_time_interval(
            self.hass, self._async_show_progress, PROGRESS_INTERVAL
        )
        try:
            await self.coordinator.async_install()
        finally:
            stop_progress()
