"""Elvia data coordinator."""

from typing import Any

from time import localtime
from datetime import timedelta, datetime

from aiohttp.client_exceptions import ClientConnectorError
from voluptuous.error import Error

from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import ElviaApiClient
from .const import DOMAIN, LOGGER
from .models import EnergyPrice, GridTariffCollection, HourPrice, PriceLevel, TariffType


class ElviaDataUpdateCoordinator(DataUpdateCoordinator):
    """Class to manage fetching from Elvia data API."""

    last_hour_fetched: int or None = None

    tariffType: TariffType or None = None

    energy_price: float or None = None
    fixed_price_hourly: float or None = None
    fixed_price_level_info: str or None = None
    fixed_price_level: int or None = None

    tariff_prices: Any or None = None

    maxhours: Any or None = None
    mapped_maxhours: Any or None = None
    meteringpoint: GridTariffCollection


    def __init__(
        self,
        hass: HomeAssistant,
        api: ElviaApiClient,
        tariffType: TariffType,
    ) -> None:
        """Initialize."""

        self.api = api
        self.device_info = tariffType

        self._attr_device_info = DeviceInfo(
            name=self.device_info.title,
            manufacturer=self.device_info.companyName,
            model=self.device_info.tariffKey,
            identifiers={(DOMAIN, self.api._metering_point_id)},
            configuration_url="https://www.elvia.no/logg-inn/",
        )

        super().__init__(
            hass,
            LOGGER,
            name=DOMAIN,
            update_interval=timedelta(minutes=1),
        )

    async def _async_update_data(self) -> GridTariffCollection:
        """Update data via library."""

        # Only update values once every hour, at the start of the hour.
        current_hour = datetime.now().time().hour
        if current_hour == self.last_hour_fetched:
            return
        else:
            self.last_hour_fetched = current_hour

        try:
            self.meteringpoint = await self.api.meteringpoint()
            self.maxhours = await self.api.maxhours()

            # Max hours first: the fixed price level can fall back on them.
            await self.map_maxhour_values(self.maxhours)
            await self.map_meteringpoint_values(self.meteringpoint)

            return {
                'meteringpoint': self.meteringpoint,
                'maxhours': self.maxhours,
            }
        except (Error, ClientConnectorError) as error:
            LOGGER.error("Update error %s", error)
            raise UpdateFailed(error) from error

    def getMonth(self, object, index):
        try:
            return {
                "value": object['maxHours'][index]['value'],
                "startTime": object['maxHours'][index]['startTime'],
                "endTime": object['maxHours'][index]['endTime'],
                "uom": object['maxHours'][index]['uom'],
            }
        except IndexError:
            LOGGER.debug("Maxhour not found for day %s in month", index)
            return {
                "value": 0,
                "startTime": STATE_UNKNOWN,
                "endTime": STATE_UNKNOWN,
                "uom": "",
            }

    def current_month_average(self) -> float | None:
        """This month's average of the max hours, or None before Elvia has any."""
        month = (self.mapped_maxhours or {}).get("current_month")
        if month is None or month.get("average") is None:
            return None
        return float(month["average"])

    @staticmethod
    def find_price_level(price_levels, level_id, average):
        """Return the fixed price level that applies.

        Elvia names the level in currentFixedPriceLevel.levelId, but it may
        send None. The level is then the one whose [valueMin, valueMax)
        range holds this month's max-hour average, which is how Elvia
        bills it. Returns None when neither is known.
        """
        if level_id is not None:
            return next((level for level in price_levels if level.id == level_id), None)
        if average is None:
            return None
        for level in price_levels:
            low = float(level.valueMin or 0)
            high = None if level.valueMax is None else float(level.valueMax)
            if average >= low and (high is None or average < high):
                return level
        return None

    async def map_maxhour_values(self, data) -> None:

        self.mapped_maxhours = {}

        for aggregateMonth in data['meteringpoints'][0]['maxHoursAggregate']:
            month = "current_month" if aggregateMonth['noOfMonthsBack'] == 0 else "previous_month"
            self.mapped_maxhours[month] = {
                "1": self.getMonth(aggregateMonth, 2),
                "2": self.getMonth(aggregateMonth, 1),
                "3": self.getMonth(aggregateMonth, 0),
                "average": aggregateMonth['averageValue'],
                "uom": aggregateMonth['uom']
            }

    async def map_meteringpoint_values(self, data) -> None:
        """Map values."""

        current_datetime = datetime.now()

        zoneadjust = "+02:00" if localtime().tm_isdst > 0 else "+01:00"

        pretty_now = (
            str(current_datetime.year)
            + "-"
            + str(current_datetime.month).zfill(2)
            + "-"
            + str(current_datetime.day).zfill(2)
            + "T"
            + str(current_datetime.hour).zfill(2)
            + ":"
            + str(current_datetime.minute).zfill(2)
            + ":"
            + str(current_datetime.second).zfill(2)
            + zoneadjust
        )

        today_string = (
            str(current_datetime.year)
            + "-"
            + str(current_datetime.month).zfill(2)
            + "-"
            + str(current_datetime.day).zfill(2)
        )

        self.tariffType = data.gridTariff.tariffType

        tariff_price = data.gridTariff.tariffPrice

        first_metering_point = next(data.meteringPointsAndPriceLevels)
        fixed_price_level_id = first_metering_point.currentFixedPriceLevel.levelId

        self.tariff_prices = []

        for hour in tariff_price.hours:
            start_time = hour.startTime
            end_time = hour.expiredAt
            value = hour.energyPrice.total

            self.tariff_prices.append({
                "startTime": start_time,
                "endTime": end_time,
                "total": value,
            })

            if start_time[0:10] == today_string:
                if (pretty_now >= start_time) and (pretty_now < end_time):
                    # The energy price does not depend on the fixed price level.
                    self.energy_price = value

                    level = None
                    for fixed_price_element in tariff_price.priceInfo.fixedPrices:
                        if hour.fixedPrice.id == fixed_price_element.id:
                            level = self.find_price_level(
                                list(fixed_price_element.priceLevels),
                                fixed_price_level_id,
                                self.current_month_average(),
                            )
                            break

                    if level is None:
                        # Unknown rather than last month's level.
                        self.fixed_price_hourly = None
                        self.fixed_price_level_info = None
                        self.fixed_price_level = None
                    else:
                        self.fixed_price_hourly = next(level.hourPrices).total
                        self.fixed_price_level_info = level.levelInfo
                        self.fixed_price_level = level.monthlyTotal
