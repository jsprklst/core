"""Tests for optional official UniFi DPI management."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from homeassistant.components.unifi.app_management import (
    AppManagementError,
    async_provision_policies,
    build_policy,
    destination_filters,
    parse_catalog,
    same_scope,
)
from homeassistant.components.unifi.app_traffic import compound_app_id

MAC = "00:11:22:33:44:55"
SOURCE = "00000000-0000-0000-0000-000000000001"
DESTINATION = "00000000-0000-0000-0000-000000000002"
SITE = "00000000-0000-0000-0000-000000000003"
APPS = {"4:248": "TikTok", "8:253": "Roblox"}
CATEGORIES = {"8": "Games"}


def test_catalog_and_filters() -> None:
    """Translate compound IDs and create explicit nonempty filters."""
    assert parse_catalog(
        [{"id": compound_app_id(code), "name": label} for code, label in APPS.items()],
        [{"id": 8, "name": "Games"}],
    ) == (APPS, CATEGORIES)
    with pytest.raises(AppManagementError):
        parse_catalog([{"id": 248, "name": "TikTok"}], [{"id": 8, "name": "Games"}])
    assert destination_filters("category:8", {}, APPS, CATEGORIES) == [{
        "type": "APPLICATION_CATEGORY",
        "applicationCategoryFilter": {"applicationCategoryIds": [8]},
    }]
    assert destination_filters("group:Games", {"Games": ["8:253"]}, APPS, CATEGORIES) == [{
        "type": "APPLICATION",
        "applicationFilter": {"applicationIds": [compound_app_id("8:253")]},
    }]
    assert destination_filters(
        "group:Entertainment", {"Entertainment": ["category:8", "8:253", "4:248"]}, APPS, CATEGORIES
    ) == [
        {"type": "APPLICATION_CATEGORY", "applicationCategoryFilter": {"applicationCategoryIds": [8]}},
        {"type": "APPLICATION", "applicationFilter": {"applicationIds": [compound_app_id("4:248")]}},
    ]
    with pytest.raises(AppManagementError):
        destination_filters("group:Empty", {}, APPS, CATEGORIES)
    with pytest.raises(AppManagementError):
        destination_filters("4:248", {}, {"4:248": "Wrong app"}, CATEGORIES)


def test_policy_scope() -> None:
    """Require a disabled block scoped to a single MAC and both zones."""
    policy = build_policy(
        MAC, "4:248", "TikTok", SOURCE, DESTINATION,
        destination_filters("4:248", {}, APPS, CATEGORIES)[0],
    )
    assert policy["enabled"] is False
    assert policy["action"] == {"type": "BLOCK"}
    assert policy["source"]["trafficFilter"]["macAddressFilter"]["macAddresses"] == [MAC]
    assert same_scope({**policy, "enabled": True}, policy)
    assert not same_scope({**policy, "source": {"zoneId": SOURCE}}, policy)
    with pytest.raises(AppManagementError):
        build_policy("bad", "4:248", "TikTok", SOURCE, DESTINATION, policy["destination"]["trafficFilter"])


async def test_provision_is_idempotent() -> None:
    """Create only missing disabled policies and never rewrite existing ones."""
    config = SimpleNamespace(
        option_app_auto_policies=True,
        option_app_api_key="test-key",
        app_monitor_targets={"4:248", "category:8", "group:Entertainment"},
        option_app_policy_targets=[],
        option_app_monitor_clients=[MAC],
        option_app_monitor_groups={"Entertainment": ["category:8", "4:248"]},
        option_app_source_zone="Internal",
        option_app_destination_zone="External",
        site="default",
    )
    hub = SimpleNamespace(config=config, hass=None, is_admin=True, api=SimpleNamespace(
        firewall_policies=SimpleNamespace(update=AsyncMock())
    ))
    existing = []
    zones = [{"id": SOURCE, "name": "Internal"}, {"id": DESTINATION, "name": "External"}]
    async def list_all(path):
        return zones if path.endswith("/zones") else existing.copy()
    async def request(method, path, **kwargs):
        assert method == "POST"
        assert kwargs["json"]["enabled"] is False
        existing.append(kwargs["json"])
        return kwargs["json"]
    with patch("homeassistant.components.unifi.app_management.AppManagementAPI") as cls:
        api = cls.return_value
        api.catalog = AsyncMock(return_value=(APPS, CATEGORIES))
        api.site_id = AsyncMock(return_value=SITE)
        api.list_all = AsyncMock(side_effect=list_all)
        api.request = AsyncMock(side_effect=request)
        await async_provision_policies(hub)
        await async_provision_policies(hub)
        assert api.request.await_count == 2
        assert len(existing) == 2
        # A manually modified policy must not be overwritten or duplicated.
        existing[0]["action"] = {"type": "ALLOW"}
        await async_provision_policies(hub)
        assert api.request.await_count == 2
        config.option_app_auto_policies = False
        await async_provision_policies(hub)
        assert api.request.await_count == 2
