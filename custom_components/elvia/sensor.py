"""Sensor file for Elvia."""

from typing import Any, cast

from datetime import datetime

from homeassistant.config_entries import ConfigEntry
from homeassistant.components.sensor import (
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.typing import StateType
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, LOGGER
from .coordinator import ElviaDataUpdateCoordinator

FIXED_PRICE_SENSORS: tuple[SensorEntityDescription, ...] = (
    SensorEntityDescription(
        key="fixed_price_hourly",
        name="Fixed price hourly",
        icon="mdi:cash",
        native_unit_of_measurement="NOK/h",
        state_class=SensorStateClass.MEASUREMENT,
    ),
    SensorEntityDescription(
        key="fixed_price_level_info",
        name="Fixed price level info",
    ),
    SensorEntityDescription(
        key="fixed_price_level",
        name="Fixed price monthly level",
        icon="mdi:cash",
        native_unit_of_measurement="NOK/month",
    ),
)

ENERGY_PRICE_SENSORS: tuple[SensorEntityDescription, ...] = (
    SensorEntityDescription(
        key="energy_price",
        name="Energy price",
        icon="mdi:cash",
        native_unit_of_measurement="NOK/kWh",
        state_class=SensorStateClass.MEASUREMENT,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Add sensor entities from a config_entry."""

    coordinator: ElviaDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]

    async_add_entities(
        ElviaCoordinatorSensor(coordinator, description, "elvia")
        for description in FIXED_PRICE_SENSORS
    )

    async_add_entities(
        ElviaEnergySensor(coordinator, description, "elvia")
        for description in ENERGY_PRICE_SENSORS
    )

    async_add_entities([
        ElviaMaxHourAverageSensor(coordinator, True),
        ElviaMaxHourAverageSensor(coordinator, False),
        ElviaMaxHourSensor(coordinator, True, 1),
        ElviaMaxHourSensor(coordinator, True, 2),
        ElviaMaxHourSensor(coordinator, True, 3),
        ElviaMaxHourSensor(coordinator, False, 1),
        ElviaMaxHourSensor(coordinator, False, 2),
        ElviaMaxHourSensor(coordinator, False, 3),
    ])


class ElviaSensor(CoordinatorEntity, SensorEntity):
    """Define a Elvia entity."""

    coordinator: ElviaDataUpdateCoordinator
    sensor_data: Any
    attribute: str

    def __init__(
        self,
        coordinator: ElviaDataUpdateCoordinator,
        description: SensorEntityDescription,
        key_prefix: str,
    ) -> None:
        """Initialize."""
        super().__init__(coordinator)
        self.coordinator = coordinator
        self.entity_description = description
        self.attribute = self.entity_description.key.replace(f"{key_prefix}_", "")
        self._attr_unique_id = f"{key_prefix}_{description.key}"
        self._attr_device_info = coordinator._attr_device_info
        self.update_from_data()

    @property
    def native_value(self) -> StateType:
        """Return the state."""
        return cast(StateType, self.sensor_data)

    def update_from_data(self) -> None:
        self.sensor_data = "unknown"

    @callback
    def _handle_coordinator_update(self) -> None:
        self.update_from_data()
        super()._handle_coordinator_update()


class ElviaCoordinatorSensor(ElviaSensor):
    """Define a ElviaTariffTypeSensor entity."""

    def update_from_data(self) -> None:
        self.sensor_data = self.coordinator.__getattribute__(self.attribute)

class ElviaEnergySensor(ElviaSensor):
    """Define a ElviaTariffTypeSensor entity."""

    def update_from_data(self) -> None:
        self.sensor_data = self.coordinator.__getattribute__(self.attribute)

    @property
    def extra_state_attributes(self):
        return {
            "daily_tariff": self.coordinator.tariff_prices
        }

class ElviaMaxHourBaseSensor(ElviaSensor):
    """Base for the max-hour sensors.

    In the first days of a month Elvia has not calculated any max hours yet,
    and its response has no entry for the current month. The sensor is then
    unavailable instead of failing, and recovers at the next hourly update.
    """

    month: str
    _uom: str | None = None

    def month_data(self) -> dict | None:
        """Return this sensor's month from the coordinator, or None if missing."""
        return (self.coordinator.mapped_maxhours or {}).get(self.month)

    @property
    def available(self) -> bool:
        return super().available and self.month_data() is not None

    def remember_uom(self, uom: str | None) -> None:
        if uom:
            self._uom = uom

    @property
    def native_unit_of_measurement(self) -> str | None:
        return self._uom


class ElviaMaxHourAverageSensor(ElviaMaxHourBaseSensor):
    """Define a ElviaMaxHourSensor entity."""

    def __init__(
        self,
        coordinator: ElviaDataUpdateCoordinator,
        current_month: bool,
    ) -> None:
        """Initialize."""

        self.month = "current_month" if current_month else "previous_month"
        month_str = "current month" if current_month else "previous month"
        description = SensorEntityDescription(
            key=f"average_max_hours{self.month}",
            name=f"Average max hours {month_str}",
            icon="mdi:chart-areaspline",
            state_class=SensorStateClass.MEASUREMENT,
        )
        super().__init__(coordinator, description, "elvia")

    def update_from_data(self) -> None:
        month = self.month_data()
        if month is None:
            self.sensor_data = None
            return
        self.remember_uom(month['uom'])
        self.sensor_data = month['average']

class ElviaMaxHourSensor(ElviaMaxHourBaseSensor):
    """Define a ElviaMaxHourSensor entity."""

    def __init__(
        self,
        coordinator: ElviaDataUpdateCoordinator,
        current_month: bool,
        sensor_index: int,
    ) -> None:
        """Initialize."""

        self.sensor_index = str(sensor_index)
        self.month = "current_month" if current_month else "previous_month"
        month_str = "current month" if current_month else "previous month"
        description = SensorEntityDescription(
            key=f"max_hour_{self.month}_{sensor_index}",
            name=f"Max hour {sensor_index} {month_str}",
            icon="mdi:lightning-bolt",
            state_class=SensorStateClass.MEASUREMENT,
        )
        super().__init__(coordinator, description, "elvia")

    def update_from_data(self) -> None:
        month = self.month_data()
        if month is None:
            self.sensor_data = None
            return
        self.remember_uom(month[self.sensor_index]['uom'])
        self.sensor_data = month[self.sensor_index]['value']

    @property
    def extra_state_attributes(self):
        month = self.month_data()
        if month is None:
            return None
        return {
            "startTime": month[self.sensor_index]['startTime'],
            "endTime": month[self.sensor_index]['endTime']
        }
