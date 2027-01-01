"""Tests for UniFi application traffic parsing and calendar intervals."""

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from homeassistant.components.unifi.app_traffic import (
    APP_NAMES,
    AppTraffic,
    TrafficPeriod,
    parse_traffic,
    period_start,
    traffic_path,
)

MAC = "00:11:22:33:44:55"


def test_parse_traffic() -> None:
    """Keep distinct compound IDs, selected clients and missing duration."""
    response = [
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
                        },
                        {"category": 13, "application": 248, "total_bytes": 2000},
                        {
                            "category": 24,
                            "application": 158,
                            "total_bytes": 3000,
                            "activity_seconds": 30,
                        },
                    ],
                },
                {
                    "client": {"mac": "00:00:00:00:00:00"},
                    "usage_by_app": [
                        {
                            "category": 4,
                            "application": 248,
                            "total_bytes": 9000,
                            "activity_seconds": 999,
                        }
                    ],
                },
            ]
        }
    ]
    assert parse_traffic(
        response, {MAC}, {"4:248", "13:248", "8:253"}
    ) == {
        (MAC, "4:248"): AppTraffic(1000, 99),
        (MAC, "13:248"): AppTraffic(2000, None),
        (MAC, "8:253"): AppTraffic(0, 0),
    }
    assert APP_NAMES["4:248"] == "TikTok"


@pytest.mark.parametrize("response", [[], [{}], [{"client_usage_by_app": None}]])
def test_bad_response(response: list[dict[str, Any]]) -> None:
    """Do not show false zeroes on malformed API responses."""
    with pytest.raises(ValueError):
        parse_traffic(response, {MAC}, {"4:248"})


@pytest.mark.parametrize(
    ("period", "day"),
    [(TrafficPeriod.TODAY, 29), (TrafficPeriod.WEEK, 26), (TrafficPeriod.MONTH, 1)],
)
def test_period_start(period: TrafficPeriod, day: int) -> None:
    """Use local calendar bounds including the daylight saving offset."""
    now = datetime(2026, 10, 29, 15, tzinfo=ZoneInfo("Europe/Amsterdam"))
    assert period_start(now, period) == datetime(
        2026, 10, day, tzinfo=ZoneInfo("Europe/Amsterdam")
    )


def test_traffic_path() -> None:
    """UniFi expects epoch milliseconds."""
    start = datetime(1970, 1, 1, tzinfo=UTC)
    end = datetime(1970, 1, 2, tzinfo=UTC)
    assert traffic_path(start, end) == (
        "/traffic?start=0&end=86400000&includeUnidentified=true"
    )

def test_week_crosses_daylight_saving_change() -> None:
    """Calculate calendar starts with the offset valid at the boundary."""
    zone = ZoneInfo("Europe/Amsterdam")
    now = datetime(2026, 10, 25, 15, tzinfo=zone)
    start = period_start(now, TrafficPeriod.WEEK)
    assert start == datetime(2026, 10, 19, tzinfo=zone)
    assert start.utcoffset() != now.utcoffset()
