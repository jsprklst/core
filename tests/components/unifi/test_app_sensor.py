"""Tests for UniFi application traffic polling."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.components.unifi.app_sensor import (
    AppTrafficCoordinator,
    async_setup_app_traffic,
)
from homeassistant.components.unifi.app_traffic import AppTraffic, TrafficPeriod
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import UpdateFailed

MAC = "00:11:22:33:44:55"


@pytest.fixture
def hub() -> MagicMock:
    """Create a mock authenticated UniFi hub."""
    hub = MagicMock()
    hub.config.option_app_monitor_clients = [MAC]
    hub.config.option_app_monitor_apps = ["4:248"]
    hub.config.option_app_monitor_categories = []
    hub.config.option_app_monitor_groups = {}
    hub.config.option_app_catalog = {}
    hub.config.option_app_category_catalog = {}
    hub.config.app_monitor_targets = {"4:248"}
    hub.api.request = AsyncMock(
        return_value={
            "data": [
                {
                    "client_usage_by_app": [
                        {
                            "client": {"mac": MAC},
                            "usage_by_app": [
                                {
                                    "category": 4,
                                    "application": 248,
                                    "total_bytes": 1000,
                                    "activity_seconds": 99,
                                }
                            ],
                        }
                    ]
                }
            ]
        }
    )
    return hub


async def test_poll_periods(
    hass: HomeAssistant, config_entry: MockConfigEntry, hub: MagicMock
) -> None:
    """Query each calendar period through the existing API session."""
    coordinator = AppTrafficCoordinator(hass, config_entry, hub)
    result = await coordinator._async_update_data()

    assert set(result) == set(TrafficPeriod)
    assert hub.api.request.await_count == 3
    for period, call in zip(TrafficPeriod, hub.api.request.await_args_list, strict=True):
        assert result[period].traffic[(MAC, "4:248")] == AppTraffic(1000, 99)
        assert call.args[0].method == "get"
        assert call.args[0].path.startswith("/traffic?start=")


async def test_bad_poll(
    hass: HomeAssistant, config_entry: MockConfigEntry, hub: MagicMock
) -> None:
    """Report unsupported or incomplete API responses as unavailable."""
    hub.api.request.return_value = {"data": [{}]}
    coordinator = AppTrafficCoordinator(hass, config_entry, hub)
    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()


async def test_disabled(
    hass: HomeAssistant, config_entry: MockConfigEntry, hub: MagicMock
) -> None:
    """Do not poll or create entities unless monitoring is explicitly configured."""
    hub.config.option_app_monitor_apps = []
    hub.config.app_monitor_targets = set()
    config_entry.runtime_data = hub
    add_entities = MagicMock()
    await async_setup_app_traffic(hass, config_entry, add_entities)
    hub.api.request.assert_not_awaited()
    add_entities.assert_not_called()
