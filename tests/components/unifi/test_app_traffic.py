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


def test_categories_and_groups() -> None:
    """Aggregate all matching apps, including unselected individual apps."""
    response = [{"client_usage_by_app": [{"client": {"mac": MAC}, "usage_by_app": [
        {"category": 8, "application": 253, "total_bytes": 100, "activity_seconds": 20},
        {"category": 8, "application": 999, "total_bytes": 200, "activity_seconds": 50},
        {"category": 4, "application": 248, "total_bytes": 300, "activity_seconds": 10},
        {"category": 24, "application": 158, "total_bytes": 50},
    ]}]}]
    results = parse_traffic(
        response, {MAC}, {"8:253"}, {"8", "24", "11"},
        {"Social": ["4:248", "24:158"], "Games": ["category:8", "8:253"]},
    )
    assert results[(MAC, "8:253")] == AppTraffic(100, 20)
    assert results[(MAC, "category:8")] == AppTraffic(300, 70)
    assert results[(MAC, "category:24")] == AppTraffic(50, None)
    assert results[(MAC, "category:11")] == AppTraffic(0, 0)
    assert results[(MAC, "group:Social")] == AppTraffic(350, None)
    assert results[(MAC, "group:Games")] == AppTraffic(300, 70)


def test_group_validation() -> None:
    """Allow names or app IDs, but reject unknown or ambiguous names."""
    from homeassistant.components.unifi.app_traffic import normalize_groups

    assert normalize_groups({"Social": ["TikTok", "4:248"]}, APP_NAMES) == {
        "Social": ["4:248"]
    }
    assert normalize_groups(
        {"Entertainment": ["category:Games", "TikTok"]}, APP_NAMES
    ) == {"Entertainment": ["4:248", "category:8"]}
    with pytest.raises(ValueError):
        normalize_groups({"Social": ["Not an app"]}, APP_NAMES)
    with pytest.raises(ValueError):
        normalize_groups({"Social": ["TikTok"]}, {**APP_NAMES, "1:2": "TikTok"})
