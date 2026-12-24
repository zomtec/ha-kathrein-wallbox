"""Button platform for restarting the Kathrein Wallbox."""

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.components.button.const import ButtonDeviceClass
from homeassistant.const import CONF_PASSWORD, EntityCategory, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import KathreinConfigEntry, KathreinCoordinator
from .entity import KathreinWallboxEntity, async_setup_optional_entity

PARALLEL_UPDATES = 1

RESTART_DESCRIPTION = ButtonEntityDescription(
    key="restart",
    device_class=ButtonDeviceClass.RESTART,
    entity_category=EntityCategory.CONFIG,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KathreinConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the restart button if a web interface password is stored."""
    async_setup_optional_entity(
        hass,
        entry.runtime_data,
        async_add_entities,
        Platform.BUTTON,
        RESTART_DESCRIPTION.key,
        KathreinRestartButton,
        allowed=CONF_PASSWORD in entry.data,
    )


class KathreinRestartButton(KathreinWallboxEntity, ButtonEntity):
    """Restart the Wallbox through its web interface."""

    def __init__(self, coordinator: KathreinCoordinator) -> None:
        super().__init__(coordinator, RESTART_DESCRIPTION.key)
        self.entity_description = RESTART_DESCRIPTION

    @property
    def available(self) -> bool:
        """Stay available without Modbus, as a restart can bring it back."""
        return True

    async def async_press(self) -> None:
        """Restart the Wallbox."""
        await self.coordinator.async_restart_wallbox()
