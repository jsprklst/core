"""Optional local official UniFi API for DPI catalogs and disabled block policies."""

import asyncio
import re
import ssl
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from aiohttp import ClientError
import aiounifi
from yarl import URL

from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .app_traffic import APP_NAMES, app_code, compound_app_id, target_name
from .const import LOGGER


class AppManagementError(Exception):
    """Report an API or validation failure without including credentials."""


class AppManagementAPI:
    """Access only the configured local controller with its integration API key."""

    def __init__(self, hass, config, key: str) -> None:
        self.hass = hass
        self.session = async_get_clientsession(hass)
        self.base = URL.build(scheme="https", host=config.host, port=config.port)
        self.key = key
        self.ssl = config.ssl_context

    async def request(self, method: str, path: str, **kwargs) -> dict:
        """Make a bounded request, without forwarding the key to redirects."""
        try:
            if isinstance(self.ssl, str):
                self.ssl = await self.hass.async_add_executor_job(
                    lambda: ssl.create_default_context(cafile=self.ssl)
                )
            async with asyncio.timeout(12), self.session.request(
                method,
                self.base.with_path(f"/proxy/network/integration/v1/{path.lstrip('/')}"),
                headers={"X-API-Key": self.key, "Accept": "application/json"},
                ssl=self.ssl,
                allow_redirects=False,
                **kwargs,
            ) as response:
                if not 200 <= response.status < 300:
                    raise AppManagementError(f"UniFi API HTTP {response.status}")
                if response.status == 204:
                    return {}
                result = await response.json()
                if not isinstance(result, dict):
                    raise AppManagementError("Unexpected UniFi API response")
                return result
        except (ClientError, TimeoutError, ValueError, OSError) as err:
            raise AppManagementError("UniFi local integration API unavailable") from err

    async def list_all(self, path: str) -> list[dict]:
        """Read a complete paginated list, or fail without using partial results."""
        rows = []
        for _ in range(100):
            result = await self.request(
                "GET", path, params={"offset": len(rows), "limit": 200}
            )
            page, total = result.get("data"), result.get("totalCount")
            if not isinstance(page, list) or type(total) is not int or total < 0:
                raise AppManagementError("Invalid paginated response")
            if not all(isinstance(row, dict) for row in page):
                raise AppManagementError("Invalid catalog row")
            rows.extend(page)
            if len(rows) == total:
                return rows
            if len(rows) > total or not page:
                raise AppManagementError("Incomplete paginated response")
        raise AppManagementError("Pagination limit reached")

    async def catalog(self) -> tuple[dict[str, str], dict[str, str]]:
        """Return application and category labels keyed by traffic IDs."""
        app_rows, category_rows = await asyncio.gather(
            self.list_all("dpi/applications"), self.list_all("dpi/categories")
        )
        return parse_catalog(app_rows, category_rows)

    async def site_id(self, site: str) -> str:
        """Resolve the configured site; do not fall back to another site."""
        matches = [
            row["id"] for row in await self.list_all("sites")
            if row.get("internalReference") == site
        ]
        if len(matches) != 1:
            raise AppManagementError("Configured site cannot be identified")
        return str(UUID(matches[0]))


def parse_catalog(app_rows, category_rows) -> tuple[dict[str, str], dict[str, str]]:
    """Validate controller DPI IDs and labels."""
    try:
        apps = {app_code(row["id"]): row["name"] for row in app_rows}
        categories = {str(row["id"]): row["name"] for row in category_rows}
        if (
            not apps or not categories
            or any(type(row["id"]) is not int or row["id"] < 0 for row in category_rows)
            or not all(isinstance(name, str) and name for name in (*apps.values(), *categories.values()))
        ):
            raise ValueError
        # Legacy traffic uses category:application; official DPI uses compound IDs.
        # Reject a catalog whose known anchor IDs map to a different application.
        if not any(
            apps.get(code, "").casefold() == label.casefold()
            for code, label in APP_NAMES.items()
        ):
            raise ValueError("DPI ID mapping could not be verified")
        return apps, categories
    except (KeyError, TypeError, ValueError) as err:
        raise AppManagementError("Invalid DPI catalog") from err


def destination_filters(
    target: str, groups: Mapping[str, list[str]],
    apps: Mapping[str, str], categories: Mapping[str, str],
) -> list[dict]:
    """Build one application and/or category filter for a monitoring target."""
    members = (
        groups.get(target.removeprefix("group:"), [])
        if target.startswith("group:") else [target]
    )
    if not members:
        raise AppManagementError("Empty policy target")
    selected_categories = {
        member.removeprefix("category:")
        for member in members if member.startswith("category:")
    }
    selected_apps = {member for member in members if not member.startswith("category:")}
    if any(code not in categories for code in selected_categories):
        raise AppManagementError("Category not found in controller catalog")
    if any(code not in apps for code in selected_apps):
        raise AppManagementError("Application not found in controller catalog")
    # An explicitly selected app already covered by a category needs no app rule.
    selected_apps = {
        code for code in selected_apps
        if code.split(":", 1)[0] not in selected_categories
    }
    filters = []
    if selected_categories:
        filters.append({
            "type": "APPLICATION_CATEGORY",
            "applicationCategoryFilter": {
                "applicationCategoryIds": sorted({int(code) for code in selected_categories})
            },
        })
    if selected_apps:
        if len(selected_apps) > 100:
            raise AppManagementError("Application filter exceeds 100 applications")
        for code in selected_apps:
            if code in APP_NAMES and apps[code].casefold() != APP_NAMES[code].casefold():
                raise AppManagementError("Known application ID does not match the controller catalog")
        filters.append({
            "type": "APPLICATION",
            "applicationFilter": {
                "applicationIds": sorted({compound_app_id(code) for code in selected_apps})
            },
        })
    return filters


def build_policy(mac, target, label, source_id, destination_id, traffic_filter):
    """Build a disabled, MAC-scoped, outbound-only block policy."""
    # Do not let a malformed client or empty filter become a broad rule.
    if not re.fullmatch(r"[0-9a-f]{2}(:[0-9a-f]{2}){5}", mac.lower()):
        raise AppManagementError("Invalid client MAC address")
    source_id, destination_id = str(UUID(source_id)), str(UUID(destination_id))
    if source_id == destination_id or not traffic_filter:
        raise AppManagementError("Invalid firewall zones or filter")
    return {
        "name": f"HA App Monitor {mac} {label}",
        "description": f"HA App Monitor managed: {mac}/{target}",
        "enabled": False,
        "action": {"type": "BLOCK"},
        "source": {"zoneId": source_id, "trafficFilter": {
            "type": "MAC_ADDRESS", "macAddressFilter": {"macAddresses": [mac.lower()]}
        }},
        "destination": {"zoneId": destination_id, "trafficFilter": traffic_filter},
        "ipProtocolScope": {"ipVersion": "IPV4_AND_IPV6"},
        "loggingEnabled": False,
    }


def same_scope(existing: dict, expected: dict) -> bool:
    """Match only identical scope; ignore harmless additional null fields."""
    def contains(actual: Any, wanted: Any) -> bool:
        if isinstance(wanted, dict):
            return isinstance(actual, dict) and all(
                key in actual and contains(actual[key], value) for key, value in wanted.items()
            ) and all(key in wanted or value is None for key, value in actual.items())
        if isinstance(wanted, list):
            return isinstance(actual, list) and sorted(actual) == sorted(wanted)
        return actual == wanted
    return all(contains(existing.get(key), expected[key]) for key in
               ("action", "source", "destination", "ipProtocolScope"))


async def async_provision_policies(hub) -> None:
    """Create missing disabled policies; never alter, enable, reorder or delete."""
    config = hub.config
    if not config.option_app_auto_policies or not config.option_app_api_key:
        return
    if not hub.is_admin:
        LOGGER.warning("App firewall provisioning requires an admin UniFi account")
        return
    # Custom groups are the default policy targets. Individual apps and
    # native categories remain monitoring-only unless explicitly selected.
    targets = {
        target for target in config.app_monitor_targets
        if target.startswith("group:") or target in config.option_app_policy_targets
    }
    clients = sorted({mac.lower() for mac in config.option_app_monitor_clients})
    if not targets or not clients:
        return
    if len(clients) * len(targets) > 100:
        LOGGER.warning("App firewall provisioning limited to 100 combinations per site")
        return
    api = AppManagementAPI(hub.hass, config, config.option_app_api_key)
    try:
        async with asyncio.timeout(90):
            apps, categories = await api.catalog()
            site_id = await api.site_id(config.site)
            root = f"sites/{site_id}/firewall"
            zones = await api.list_all(f"{root}/zones")
            def zone_id(name):
                matches = [z["id"] for z in zones if z.get("name") == name]
                if len(matches) != 1:
                    raise AppManagementError("Configured firewall zone not found or ambiguous")
                return str(UUID(matches[0]))
            source = zone_id(config.option_app_source_zone)
            destination = zone_id(config.option_app_destination_zone)
            # Validate every combination before writing any rule.
            wanted = []
            for target in sorted(targets):
                filters = destination_filters(
                    target, config.option_app_monitor_groups, apps, categories
                )
                for traffic_filter in filters:
                    filter_type = traffic_filter["type"]
                    label = target_name(target, apps, categories)
                    if target.startswith("group:"):
                        label += " categories" if filter_type == "APPLICATION_CATEGORY" else " apps"
                    for mac in clients:
                        wanted.append(build_policy(
                            mac, f"{target}/{filter_type}", label,
                            source, destination, traffic_filter,
                        ))
            if len(wanted) > 100:
                raise AppManagementError("Policy provisioning limited to 100 rules")
            
            existing = await api.list_all(f"{root}/policies")
            for policy in wanted:
                matches = [
                    row for row in existing if row.get("description") == policy["description"]
                    or row.get("name") == policy["name"]
                ]
                if matches:
                    if (
                        len(matches) != 1
                        or matches[0].get("description") != policy["description"]
                        or not same_scope(matches[0], policy)
                    ):
                        LOGGER.warning("App firewall policy collision or changed scope; no policy modified")
                    continue
                await api.request("POST", f"{root}/policies", json=policy)
            # Existing UniFi integration discovers the new policies as ordinary switches.
            await hub.api.firewall_policies.update()
    except (AppManagementError, TimeoutError, ValueError, KeyError, TypeError) as err:
        LOGGER.warning(
            "App firewall provisioning incomplete; existing policies untouched: %s",
            str(err) if isinstance(err, AppManagementError) else type(err).__name__,
        )
    except aiounifi.AiounifiException:
        LOGGER.warning("App firewall policy refresh failed")
