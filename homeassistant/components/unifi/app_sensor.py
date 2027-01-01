"""Opt-in UniFi application traffic sensors."""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

import aiounifi
from aiounifi.models.api import ApiRequestV2

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import UnitOfInformation, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import CONNECTION_NETWORK_MAC, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)
from homeassistant.util import dt as dt_util

from .app_traffic import (
    APP_NAMES,
    CATEGORY_NAMES,
    AppTraffic,
    TrafficPeriod,
    parse_traffic,
    period_start,
    traffic_path,
    target_name,
)
from .const import LOGGER

if TYPE_CHECKING:
    from . import UnifiConfigEntry
    from .hub import UnifiHub


@dataclass(frozen=True)
class PeriodTraffic:
    """Traffic data and its calendar boundary."""

    start: datetime
    traffic: dict[tuple[str, str], AppTraffic]


class AppTrafficCoordinator(DataUpdateCoordinator[dict[TrafficPeriod, PeriodTraffic]]):
    """Poll the existing authenticated UniFi session."""

    def __init__(
        self, hass: HomeAssistant, config_entry: UnifiConfigEntry, hub: UnifiHub
    ) -> None:
        """Initialize application monitoring."""
        super().__init__(
            hass,
            LOGGER,
            name="UniFi application traffic",
            config_entry=config_entry,
            update_interval=timedelta(minutes=5),
            always_update=False,
        )
        self.hub = hub
        self.clients = {mac.lower() for mac in hub.config.option_app_monitor_clients}
        self.apps = set(hub.config.option_app_monitor_apps)
        self.categories = set(hub.config.option_app_monitor_categories)
        self.groups = hub.config.option_app_monitor_groups
        self.targets = hub.config.app_monitor_targets
        self.app_names = {**APP_NAMES, **hub.config.option_app_catalog}
        self.category_names = {**CATEGORY_NAMES, **hub.config.option_app_category_catalog}

    async def _async_update_data(self) -> dict[TrafficPeriod, PeriodTraffic]:
        """Get calendar totals instead of accumulating overlapping samples."""
        now = dt_util.now()
        result = {}
        for period in TrafficPeriod:
            start = period_start(now, period)
            try:
                async with asyncio.timeout(15):
                    response = await self.hub.api.request(
                        ApiRequestV2(method="get", path=traffic_path(start, now))
                    )
                traffic = parse_traffic(
                    response.get("data", []), self.clients, self.apps,
                    self.categories, self.groups,
                )
            except (
                TimeoutError,
                aiounifi.AiounifiException,
                ValueError,
                KeyError,
                TypeError,
            ) as err:
                raise UpdateFailed("Unable to retrieve application traffic") from err
            result[period] = PeriodTraffic(start, traffic)
        return result


async def async_setup_app_traffic(
    hass: HomeAssistant,
    config_entry: UnifiConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up only explicitly selected device and application combinations."""
    hub = config_entry.runtime_data
    if not hub.config.option_app_monitor_clients or not hub.config.app_monitor_targets:
        return

    coordinator = AppTrafficCoordinator(hass, config_entry, hub)
    await coordinator.async_refresh()

    async_add_entities(
        AppTrafficSensor(coordinator, config_entry, mac, app, period, duration)
        for mac in sorted(coordinator.clients)
        for app in sorted(coordinator.targets)
        for period in TrafficPeriod
        for duration in (False, True)
    )


class AppTrafficSensor(CoordinatorEntity[AppTrafficCoordinator], SensorEntity):
    """A calendar total of network traffic or activity."""

    _attr_has_entity_name = True
    _attr_state_class = SensorStateClass.TOTAL

    def __init__(
        self,
        coordinator: AppTrafficCoordinator,
        entry: UnifiConfigEntry,
        mac: str,
        app: str,
        period: TrafficPeriod,
        duration: bool,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._key = (mac, app)
        self._period = period
        self._duration = duration
        aggregate = app.startswith(("category:", "group:"))
        metric = (
            "summed network activity" if duration and aggregate
            else "network activity" if duration else "data"
        )
        label = target_name(app, coordinator.app_names, coordinator.category_names)
        self._attr_name = (
            f"{label} {metric} {period.replace('_', ' ')}"
        )
        self._attr_unique_id = f"{entry.entry_id}-{mac}-{app}-{period}-{metric}"
        client = coordinator.hub.api.clients.get(mac)
        self._attr_device_info = DeviceInfo(
            connections={(CONNECTION_NETWORK_MAC, mac)},
            name=(client.name or client.hostname or mac) if client else mac,
        )
        if duration:
            self._attr_device_class = SensorDeviceClass.DURATION
            self._attr_native_unit_of_measurement = UnitOfTime.SECONDS
            self._attr_suggested_unit_of_measurement = UnitOfTime.MINUTES
        else:
            self._attr_device_class = SensorDeviceClass.DATA_SIZE
            self._attr_native_unit_of_measurement = UnitOfInformation.BYTES
            self._attr_suggested_unit_of_measurement = UnitOfInformation.MEGABYTES

    @property
    def native_value(self) -> int | None:
        """Return the current network statistic."""
        if not self.coordinator.data:
            return None
        traffic = self.coordinator.data[self._period].traffic[self._key]
        return traffic.activity_seconds if self._duration else traffic.total_bytes

    @property
    def last_reset(self) -> datetime | None:
        """Report when the calendar period started."""
        if not self.coordinator.data:
            return None
        return self.coordinator.data[self._period].start
