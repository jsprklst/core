"""Application traffic statistics from UniFi Network."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

# DPI application codes combine the category and application ID.
# Common applications, verified against the UniFi DPI catalog.
APP_NAMES = {
    "0:40": "Telegram",
    "0:41": "WhatsApp",
    "0:107": "Snapchat",
    "0:127": "Facebook Messenger",
    "4:19": "Twitch",
    "4:112": "YouTube",
    "4:130": "Spotify",
    "4:132": "Netflix",
    "4:248": "TikTok",
    "4:273": "Disney+",
    "6:33": "Discord",
    "8:90": "Fortnite",
    "8:156": "Minecraft",
    "8:253": "Roblox",
    "24:3": "Facebook",
    "24:10": "X",
    "24:17": "Pinterest",
    "24:149": "Reddit",
    "24:158": "Instagram",
}


# Stable fallback categories; the controller catalog takes precedence.
CATEGORY_NAMES = {
    "0": "Instant messaging",
    "4": "Streaming Media",
    "6": "Voice over IP",
    "8": "Games",
    "11": "Bypass Proxies and Tunnels",
    "24": "Social Network",
}


def compound_app_id(code: str) -> int:
    """Convert the traffic response's category:application to a DPI ID."""
    category, application = map(int, code.split(":"))
    if not 0 <= category <= 32767 or not 0 <= application <= 65535:
        raise ValueError("Invalid DPI application code")
    return (category << 16) | application


def app_code(value: int) -> str:
    """Convert a DPI catalog ID to the key used by the traffic response."""
    if type(value) is not int or not 0 <= value <= 2147483647:
        raise ValueError("Invalid DPI application ID")
    return f"{value >> 16}:{value & 65535}"


def monitoring_targets(
    apps: set[str], categories: set[str], groups: dict[str, list[str]]
) -> set[str]:
    """Build distinct namespaced keys without changing existing app IDs."""
    return apps | {f"category:{cat}" for cat in categories} | {
        f"group:{name}" for name in groups
    }


def target_name(
    target: str, apps: dict[str, str], categories: dict[str, str]
) -> str:
    """Name a monitoring target."""
    if target.startswith("category:"):
        category = target.removeprefix("category:")
        return f"{categories.get(category, category)} category"
    if target.startswith("group:"):
        return f"{target.removeprefix('group:')} group"
    return apps.get(target, target)


def normalize_groups(
    value: Any, catalog: dict[str, str],
    categories: dict[str, str] | None = None,
) -> dict[str, list[str]]:
    """Validate custom groups containing application and category IDs or names."""
    if not isinstance(value, dict) or len(value) > 30:
        raise ValueError("Groups must be an object containing at most 30 groups")
    groups = {}
    categories = categories or CATEGORY_NAMES
    seen = set()
    for name, members in value.items():
        if (
            not isinstance(name, str) or not name.strip()
            or len(name) > 60 or name.casefold().strip() in seen
            or not isinstance(members, list) or not 1 <= len(members) <= 100
        ):
            raise ValueError("Invalid group name or members")
        name = name.strip()
        seen.add(name.casefold())
        resolved = set()
        for member in members:
            if not isinstance(member, str):
                raise ValueError("Group members must be application names or IDs")
            if member.casefold().startswith("category:"):
                value = member.split(":", 1)[1].strip()
                matches = [
                    code for code, label in categories.items()
                    if code == value or label.casefold() == value.casefold()
                ]
                if len(matches) != 1:
                    raise ValueError("Unknown or ambiguous group category")
                resolved.add(f"category:{matches[0]}")
                continue
            if member in catalog:
                resolved.add(member)
                continue
            matches = [
                code for code, label in catalog.items()
                if label.casefold() == member.strip().casefold()
            ]
            if len(matches) != 1:
                raise ValueError("Unknown or ambiguous group application")
            resolved.add(matches[0])
        groups[name] = sorted(resolved)
    return groups


class TrafficPeriod(StrEnum):
    """Calendar periods in the Home Assistant time zone."""

    TODAY = "today"
    WEEK = "this_week"
    MONTH = "this_month"


@dataclass(frozen=True)
class AppTraffic:
    """Volume and network activity, not foreground screen time."""

    total_bytes: int
    activity_seconds: int | None


def period_start(now: datetime, period: TrafficPeriod) -> datetime:
    """Return the local calendar boundary."""
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == TrafficPeriod.WEEK:
        return midnight - timedelta(days=midnight.weekday())
    if period == TrafficPeriod.MONTH:
        return midnight.replace(day=1)
    return midnight


def traffic_path(start: datetime, end: datetime) -> str:
    """Build the internal v2 traffic request using epoch milliseconds."""
    return (
        f"/traffic?start={int(start.timestamp() * 1000)}"
        f"&end={int(end.timestamp() * 1000)}&includeUnidentified=true"
    )


def parse_traffic(
    response: list[dict[str, Any]],
    clients: set[str],
    apps: set[str],
    categories: set[str] | None = None,
    groups: dict[str, list[str]] | None = None,
) -> dict[tuple[str, str], AppTraffic]:
    """Parse only selected clients and apps from a complete response.

    An absent app has no reported activity in this interval. A present app
    without activity_seconds has unknown activity duration, not zero.
    """
    if (
        len(response) != 1
        or not isinstance(response[0], dict)
        or not isinstance(response[0].get("client_usage_by_app"), list)
    ):
        raise ValueError("Missing client application traffic")

    categories = categories or set()
    groups = groups or {}
    targets = monitoring_targets(apps, categories, groups)
    result = {
        (mac, app): AppTraffic(0, 0) for mac in clients for app in targets
    }
    group_members = {name: set(members) for name, members in groups.items()}
    seen = set()
    for row in response[0]["client_usage_by_app"]:
        mac = row["client"]["mac"].lower()
        if mac not in clients:
            continue
        for app in row["usage_by_app"]:
            app_id = f"{app['category']}:{app['application']}"
            category = str(app["category"])
            matched = []
            if app_id in apps:
                matched.append(app_id)
            if category in categories:
                matched.append(f"category:{category}")
            matched.extend(
                f"group:{name}" for name, members in group_members.items()
                if app_id in members or f"category:{category}" in members
            )
            if not matched:
                continue
            # One response must not count an app twice.
            if (mac, app_id) in seen:
                raise ValueError("Duplicate client application traffic")
            seen.add((mac, app_id))
            value = AppTraffic(app["total_bytes"], app.get("activity_seconds"))
            if (
                not isinstance(value.total_bytes, int)
                or value.total_bytes < 0
                or (
                    value.activity_seconds is not None
                    and (
                        not isinstance(value.activity_seconds, int)
                        or value.activity_seconds < 0
                    )
                )
            ):
                raise ValueError("Invalid application traffic counters")
            for target in matched:
                key = (mac, target)
                previous = result[key]
                # Summed per-app activity may overlap; never label it screen time.
                duration = (
                    None
                    if previous.activity_seconds is None or value.activity_seconds is None
                    else previous.activity_seconds + value.activity_seconds
                )
                result[key] = AppTraffic(previous.total_bytes + value.total_bytes, duration)
    return result
