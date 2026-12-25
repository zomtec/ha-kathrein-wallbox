"""Number platform for the Kathrein Wallbox EMS setpoints."""

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import Platform, UnitOfElectricCurrent, UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import KathreinConfigEntry, KathreinCoordinator
from .entity import KathreinWallboxEntity, async_setup_optional_entity
from .model import (
    EMS_CHARGING_PAUSED_A,
    EMS_CURRENT_STEP_A,
    EMS_MAX_CHARGING_CURRENT_A,
    EMS_MAX_TARGET_POWER_W,
    EMS_MIN_CHARGING_CURRENT_A,
    EMS_TARGET_POWER_PAUSED_W,
    MAX_CURRENT_11_KW_A,
    MAX_TARGET_POWER_11_KW_W,
    WallboxTargetPowerControl,
    round_down_current,
)

PARALLEL_UPDATES = 1

CHARGING_CURRENT_DESCRIPTION = NumberEntityDescription(
    key="ems_charging_current",
    translation_key="ems_charging_current",
    device_class=NumberDeviceClass.CURRENT,
    native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
    native_min_value=EMS_CHARGING_PAUSED_A,
    native_max_value=EMS_MAX_CHARGING_CURRENT_A,
    native_step=EMS_CURRENT_STEP_A,
    mode=NumberMode.BOX,
)

TARGET_POWER_DESCRIPTION = NumberEntityDescription(
    key="ems_target_power",
    translation_key="ems_target_power",
    device_class=NumberDeviceClass.POWER,
    native_unit_of_measurement=UnitOfPower.WATT,
    native_min_value=EMS_TARGET_POWER_PAUSED_W,
    native_max_value=EMS_MAX_TARGET_POWER_W,
    native_step=1,
    mode=NumberMode.BOX,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: KathreinConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the EMS charging current and target power controls."""
    coordinator = entry.runtime_data
    async_setup_optional_entity(
        hass,
        coordinator,
        async_add_entities,
        Platform.NUMBER,
        CHARGING_CURRENT_DESCRIPTION.key,
        KathreinChargingCurrentNumber,
        allowed=coordinator.controls_current,
    )
    async_setup_optional_entity(
        hass,
        coordinator,
        async_add_entities,
        Platform.NUMBER,
        TARGET_POWER_DESCRIPTION.key,
        KathreinTargetPowerNumber,
        allowed=coordinator.controls_target_power,
    )


class KathreinChargingCurrentNumber(KathreinWallboxEntity, NumberEntity):
    """Set the EMS charging current in the steps of the Wallbox; 0 A pauses."""

    def __init__(self, coordinator: KathreinCoordinator) -> None:
        super().__init__(coordinator, CHARGING_CURRENT_DESCRIPTION.key)
        self.entity_description = CHARGING_CURRENT_DESCRIPTION

    @property
    def native_max_value(self) -> float:
        """Limit the setpoint to the power class of the Wallbox."""
        if self.coordinator.device.identity.is_11_kw:
            return MAX_CURRENT_11_KW_A
        return super().native_max_value

    @property
    def native_value(self) -> float | None:
        """Return the current setpoint, or None for a cancel or unknown value."""
        current = self.coordinator.device.ems_control.charging_current
        if current is None or not _is_valid_setpoint(current):
            return None
        return current

    async def async_set_native_value(self, value: float) -> None:
        """Enable EMS control and write a validated setpoint; 0 A pauses charging."""
        self.coordinator.validate_ems_current(value)
        await self.coordinator.async_write_ems(
            "charging_current", round_down_current(value), enable_ems=True
        )


class KathreinTargetPowerNumber(KathreinWallboxEntity, NumberEntity):
    """Set the EMS target power; the Wallbox derives current and phases from it."""

    def __init__(self, coordinator: KathreinCoordinator) -> None:
        super().__init__(coordinator, TARGET_POWER_DESCRIPTION.key)
        self.entity_description = TARGET_POWER_DESCRIPTION

    @property
    def native_max_value(self) -> float:
        """Limit the target power to the power class of the Wallbox."""
        if self.coordinator.device.identity.is_11_kw:
            return MAX_TARGET_POWER_11_KW_W
        return super().native_max_value

    @property
    def native_value(self) -> int | None:
        """Return the target power, also if current and phases were set instead."""
        ems = self.coordinator.device.ems_control
        if not isinstance(ems, WallboxTargetPowerControl):
            return None
        return ems.effective_target_power

    async def async_set_native_value(self, value: float) -> None:
        """Write a validated target power; 0 W pauses charging."""
        self.coordinator.validate_target_power(value)
        await self.coordinator.async_set_target_power(int(value))


def _is_valid_setpoint(current: float) -> bool:
    """Return whether the register accepts the setpoint (0 or 6 ... 32 A)."""
    return (
        current == EMS_CHARGING_PAUSED_A
        or EMS_MIN_CHARGING_CURRENT_A <= current <= EMS_MAX_CHARGING_CURRENT_A
    )
