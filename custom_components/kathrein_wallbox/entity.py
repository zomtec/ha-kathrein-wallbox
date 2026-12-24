"""Common entity base for Kathrein Wallbox platforms."""

from collections.abc import Callable

from homeassistant.const import CONF_HOST, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from yarl import URL

from .const import DEVICE_NAME, DOMAIN, MANUFACTURER
from .coordinator import KathreinCoordinator

type CoordinatorGetter[T] = Callable[[KathreinCoordinator], T]


def wallbox_unique_id(serial: str, key: str) -> str:
    """Build the unique ID of a Wallbox entity from the serial number and key."""
    return f"{serial}_{key}"


def wallbox_device_info(coordinator: KathreinCoordinator) -> DeviceInfo:
    """Describe the Wallbox all entities belong to."""
    return DeviceInfo(
        identifiers={(DOMAIN, coordinator.serial)},
        manufacturer=MANUFACTURER,
        model=coordinator.device.identity.device_type,
        model_id=coordinator.device.identity.device_number,
        serial_number=coordinator.serial,
        name=DEVICE_NAME,
        # A Modbus proxy does not serve the web interface, only the Wallbox does.
        configuration_url=str(
            URL.build(scheme="http", host=coordinator.config_entry.data[CONF_HOST])
        ),
    )


class KathreinWallboxEntity(CoordinatorEntity[KathreinCoordinator]):
    """Represent an entity backed by the shared Wallbox coordinator."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: KathreinCoordinator,
        key: str,
        component: str | None = None,
    ) -> None:
        super().__init__(coordinator)
        # The optional component this entity reads; essential ones fail the poll.
        self._component = component
        self._attr_unique_id = wallbox_unique_id(coordinator.serial, key)
        self._attr_device_info = wallbox_device_info(coordinator)

    @property
    def available(self) -> bool:
        """Report unavailable while the optional component did not answer the poll."""
        return super().available and (
            self._component is None or self._component in self.coordinator.data.updated
        )


@callback
def async_setup_optional_entity(
    hass: HomeAssistant,
    coordinator: KathreinCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
    platform: Platform,
    key: str,
    create_entity: CoordinatorGetter[Entity],
    *,
    allowed: bool,
) -> None:
    """Add an entity while the settings allow it, otherwise remove its entry."""
    if allowed:
        async_add_entities([create_entity(coordinator)])
        return
    registry = er.async_get(hass)
    unique_id = wallbox_unique_id(coordinator.serial, key)
    if entity_id := registry.async_get_entity_id(platform, DOMAIN, unique_id):
        registry.async_remove(entity_id)
