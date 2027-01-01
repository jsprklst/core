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

    result = {
        (mac, app): AppTraffic(0, 0) for mac in clients for app in apps
    }
    for row in response[0]["client_usage_by_app"]:
        mac = row["client"]["mac"].lower()
        if mac not in clients:
            continue
        for app in row["usage_by_app"]:
            app_id = f"{app['category']}:{app['application']}"
            if app_id not in apps:
                continue
            key = (mac, app_id)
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
            result[key] = value
    return result
