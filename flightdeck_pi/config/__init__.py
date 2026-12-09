"""Configuration schema and loader.

Threading role: none — config is loaded once at startup and is immutable
thereafter (frozen dataclasses), so it is safe to share across all threads.

The schema below mirrors ``config/config.example.yaml`` one-to-one. Loading
fills defaults for anything omitted and validates types and ranges; a bad value
raises :class:`ConfigError` naming the offending ``section.key`` so the operator
knows exactly what to fix. The app refuses to start on a bad config rather than
limping along with surprising defaults.

Layout: :mod:`.schema` holds the dataclasses, :mod:`.loader` the parsing and
validation. Public names are re-exported here, so
``from flightdeck_pi.config import AppConfig`` keeps working.

Prose reference: ``docs/03-config-reference.md``.
"""

from __future__ import annotations

from flightdeck_pi.config.loader import ConfigError as ConfigError
from flightdeck_pi.config.loader import default_config as default_config
from flightdeck_pi.config.loader import load_config as load_config
from flightdeck_pi.config.schema import AdsbConfig as AdsbConfig
from flightdeck_pi.config.schema import AppConfig as AppConfig
from flightdeck_pi.config.schema import BroadcastConfig as BroadcastConfig
from flightdeck_pi.config.schema import DiskThresholds as DiskThresholds
from flightdeck_pi.config.schema import FilterConfig as FilterConfig
from flightdeck_pi.config.schema import HotspotConfig as HotspotConfig
from flightdeck_pi.config.schema import ImuFusionConfig as ImuFusionConfig
from flightdeck_pi.config.schema import ImuLoggingConfig as ImuLoggingConfig
from flightdeck_pi.config.schema import ImuSerialConfig as ImuSerialConfig
from flightdeck_pi.config.schema import LoggingConfig as LoggingConfig
from flightdeck_pi.config.schema import ModesConfig as ModesConfig
from flightdeck_pi.config.schema import NavConfig as NavConfig
from flightdeck_pi.config.schema import PlaybackConfig as PlaybackConfig
from flightdeck_pi.config.schema import ReconnectBackoff as ReconnectBackoff
from flightdeck_pi.config.schema import SerialConfig as SerialConfig
from flightdeck_pi.config.schema import SimDefaultsConfig as SimDefaultsConfig
from flightdeck_pi.config.schema import WebConfig as WebConfig
