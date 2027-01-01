"""UniFi Network config entry abstraction."""

from dataclasses import dataclass
from datetime import timedelta
import ssl
from typing import TYPE_CHECKING, Literal, Self

from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
)

from ..app_traffic import monitoring_targets
from ..const import (
    CONF_ALLOW_BANDWIDTH_SENSORS,
    CONF_ALLOW_UPTIME_SENSORS,
    CONF_APP_API_KEY,
    CONF_APP_AUTO_POLICIES,
    CONF_APP_CATALOG,
    CONF_APP_CATEGORY_CATALOG,
    CONF_APP_DESTINATION_ZONE,
    CONF_APP_MONITOR_APPS,
    CONF_APP_MONITOR_CATEGORIES,
    CONF_APP_MONITOR_GROUPS,
    CONF_APP_SOURCE_ZONE,
    CONF_APP_POLICY_TARGETS,
    CONF_APP_MONITOR_CLIENTS,
    CONF_BLOCK_CLIENT,
    CONF_CLIENT_SOURCE,
    CONF_DETECTION_TIME,
    CONF_DPI_RESTRICTIONS,
    CONF_IGNORE_LOCAL_MAC,
    CONF_IGNORE_WIRED_BUG,
    CONF_SITE_ID,
    CONF_SSID_FILTER,
    CONF_TRACK_CLIENTS,
    CONF_TRACK_DEVICES,
    CONF_TRACK_WIRED_CLIENTS,
    DEFAULT_ALLOW_BANDWIDTH_SENSORS,
    DEFAULT_ALLOW_UPTIME_SENSORS,
    DEFAULT_DETECTION_TIME,
    DEFAULT_DPI_RESTRICTIONS,
    DEFAULT_IGNORE_LOCAL_MAC,
    DEFAULT_IGNORE_WIRED_BUG,
    DEFAULT_TRACK_CLIENTS,
    DEFAULT_TRACK_DEVICES,
    DEFAULT_TRACK_WIRED_CLIENTS,
)

if TYPE_CHECKING:
    from .. import UnifiConfigEntry


@dataclass
class UnifiConfig:
    """Represent a UniFi config entry."""

    entry: UnifiConfigEntry

    host: str
    port: int
    username: str
    password: str
    site: str
    ssl_context: ssl.SSLContext | Literal[False]

    option_supported_clients: list[str]
    """Allow creating entities from clients."""

    # Device tracker options

    option_track_clients: list[str]
    """Config entry option to not track clients."""
    option_track_wired_clients: list[str]
    """Config entry option to not track wired clients."""
    option_track_devices: bool
    """Config entry option to not track devices."""
    option_ssid_filter: set[str]
    """Config entry option listing what SSIDs are being used to track clients."""
    option_detection_time: timedelta
    """Config entry option defining number of seconds from last seen to away"""
    option_ignore_wired_bug: bool
    """Config entry option to ignore wired bug."""
    option_ignore_local_mac: bool
    """Config entry option to ignore clients with locally-administered (randomized) MACs."""

    # Client control options

    option_block_clients: list[str]
    """Config entry option with list of clients to control network access."""
    option_dpi_restrictions: bool
    """Config entry option to control DPI restriction groups."""

    option_app_monitor_clients: list[str]
    option_app_monitor_apps: list[str]
    option_app_monitor_categories: list[str]
    option_app_monitor_groups: dict[str, list[str]]
    option_app_catalog: dict[str, str]
    option_app_category_catalog: dict[str, str]
    option_app_api_key: str
    option_app_auto_policies: bool
    option_app_policy_targets: list[str]
    option_app_source_zone: str
    option_app_destination_zone: str

    @property
    def app_monitor_targets(self) -> set[str]:
        """Get selected apps, categories and custom groups."""
        return monitoring_targets(
            set(self.option_app_monitor_apps),
            set(self.option_app_monitor_categories),
            self.option_app_monitor_groups,
        )

    # Statistics sensor options

    option_allow_bandwidth_sensors: bool
    """Config entry option to allow bandwidth sensors."""
    option_allow_uptime_sensors: bool
    """Config entry option to allow uptime sensors."""

    @classmethod
    def from_config_entry(cls, config_entry: UnifiConfigEntry) -> Self:
        """Create object from config entry."""
        config = config_entry.data
        options = config_entry.options
        return cls(
            entry=config_entry,
            host=config[CONF_HOST],
            username=config[CONF_USERNAME],
            password=config[CONF_PASSWORD],
            port=config[CONF_PORT],
            site=config[CONF_SITE_ID],
            ssl_context=config.get(CONF_VERIFY_SSL, False),
            option_supported_clients=options.get(CONF_CLIENT_SOURCE, []),
            option_track_clients=options.get(CONF_TRACK_CLIENTS, DEFAULT_TRACK_CLIENTS),
            option_track_wired_clients=options.get(
                CONF_TRACK_WIRED_CLIENTS, DEFAULT_TRACK_WIRED_CLIENTS
            ),
            option_track_devices=options.get(CONF_TRACK_DEVICES, DEFAULT_TRACK_DEVICES),
            option_ssid_filter=set(options.get(CONF_SSID_FILTER, [])),
            option_detection_time=timedelta(
                seconds=options.get(CONF_DETECTION_TIME, DEFAULT_DETECTION_TIME)
            ),
            option_ignore_wired_bug=options.get(
                CONF_IGNORE_WIRED_BUG, DEFAULT_IGNORE_WIRED_BUG
            ),
            option_ignore_local_mac=options.get(
                CONF_IGNORE_LOCAL_MAC, DEFAULT_IGNORE_LOCAL_MAC
            ),
            option_block_clients=options.get(CONF_BLOCK_CLIENT, []),
            option_dpi_restrictions=options.get(
                CONF_DPI_RESTRICTIONS, DEFAULT_DPI_RESTRICTIONS
            ),
            option_app_monitor_clients=options.get(CONF_APP_MONITOR_CLIENTS, []),
            option_app_monitor_apps=options.get(CONF_APP_MONITOR_APPS, []),
            option_app_monitor_categories=options.get(CONF_APP_MONITOR_CATEGORIES, []),
            option_app_monitor_groups=options.get(CONF_APP_MONITOR_GROUPS, {}),
            option_app_catalog=options.get(CONF_APP_CATALOG, {}),
            option_app_category_catalog=options.get(CONF_APP_CATEGORY_CATALOG, {}),
            option_app_api_key=options.get(CONF_APP_API_KEY, ""),
            option_app_auto_policies=options.get(CONF_APP_AUTO_POLICIES, False),
            option_app_policy_targets=options.get(CONF_APP_POLICY_TARGETS, []),
            option_app_source_zone=options.get(CONF_APP_SOURCE_ZONE, "Internal"),
            option_app_destination_zone=options.get(CONF_APP_DESTINATION_ZONE, "External"),
            option_allow_bandwidth_sensors=options.get(
                CONF_ALLOW_BANDWIDTH_SENSORS, DEFAULT_ALLOW_BANDWIDTH_SENSORS
            ),
            option_allow_uptime_sensors=options.get(
                CONF_ALLOW_UPTIME_SENSORS, DEFAULT_ALLOW_UPTIME_SENSORS
            ),
        )
