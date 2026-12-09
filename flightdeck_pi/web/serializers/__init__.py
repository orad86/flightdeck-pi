"""Pure snapshot → JSON serialisers for the web telemetry.

Threading role: none. Every function here is pure — it takes an immutable
``StateSnapshot`` (or a frozen sub-object) and returns the ``camelCase`` dict the
frontend expects. No I/O, no globals, no clock reads except an injectable
``now_monotonic`` used only for freshness. Kept separate from the routers so the
serialisation shape is testable in isolation and a junior can find "how a field
reaches the UI" in one package.

Convention: a ``null`` block means "hide this in the UI" (``imu`` / ``nav`` /
``mode`` readouts follow this — present only when live/active).

Layout (one module per ``state`` area):
  * :mod:`.common` — units, freshness, position and finiteness helpers;
  * :mod:`.status` — the top-level payload and the recording block;
  * :mod:`.nav` — flight plan, guidance, VNAV, flight director;
  * :mod:`.sensors` — IMU and ADS-B traffic;
  * :mod:`.modes` — live / simulator / playback.
Everything public is re-exported here, so ``serializers.status_payload`` works.
"""

from __future__ import annotations

from flightdeck_pi.web.serializers.common import FEET_PER_METRE as FEET_PER_METRE
from flightdeck_pi.web.serializers.common import finite_or_none as finite_or_none
from flightdeck_pi.web.serializers.common import fresh as fresh
from flightdeck_pi.web.serializers.common import present_position as present_position
from flightdeck_pi.web.serializers.modes import mode_payload as mode_payload
from flightdeck_pi.web.serializers.modes import sim_controls_payload as sim_controls_payload
from flightdeck_pi.web.serializers.modes import sim_readout_payload as sim_readout_payload
from flightdeck_pi.web.serializers.modes import transport_payload as transport_payload
from flightdeck_pi.web.serializers.nav import DEFAULT_CDI_TUNING as DEFAULT_CDI_TUNING
from flightdeck_pi.web.serializers.nav import fd_payload as fd_payload
from flightdeck_pi.web.serializers.nav import flightplan_to_dict as flightplan_to_dict
from flightdeck_pi.web.serializers.nav import guidance_to_dict as guidance_to_dict
from flightdeck_pi.web.serializers.nav import leg_to_dict as leg_to_dict
from flightdeck_pi.web.serializers.nav import nav_payload as nav_payload
from flightdeck_pi.web.serializers.nav import routepoint_to_dict as routepoint_to_dict
from flightdeck_pi.web.serializers.nav import vnav_marker_to_dict as vnav_marker_to_dict
from flightdeck_pi.web.serializers.nav import vprofile_to_dict as vprofile_to_dict
from flightdeck_pi.web.serializers.sensors import aircraft_payload as aircraft_payload
from flightdeck_pi.web.serializers.sensors import imu_payload as imu_payload
from flightdeck_pi.web.serializers.status import FIX_QUALITY_LABELS as FIX_QUALITY_LABELS
from flightdeck_pi.web.serializers.status import logging_payload as logging_payload
from flightdeck_pi.web.serializers.status import status_payload as status_payload
