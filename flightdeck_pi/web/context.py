"""The shared context every router closes over.

Threading role: none — a frozen bundle of the immutable config, the shared
``AppState``, the read-only aviation/route databases, the CDI tuning built from
config, and the optional mode controller. Passing this one object into each
router factory keeps the dependency wiring **explicit and junior-readable** (no
FastAPI dependency-injection magic): a router lists exactly what it needs by
reaching through ``ctx``. It is built once by :func:`build_context` in the app
factory. Everything here is off the data path (ADR-0004).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from flightdeck_pi.app_state import AppState
from flightdeck_pi.config import AppConfig
from flightdeck_pi.mode_controller import ModeController
from flightdeck_pi.navdb import NavDb
from flightdeck_pi.navigation import CdiTuning
from flightdeck_pi.routes import RouteDb
from flightdeck_pi.web import serializers


@dataclass(frozen=True)
class AppContext:
    """Everything the routers need, wired once at startup."""

    config: AppConfig
    state: AppState
    navdb: NavDb
    routedb: RouteDb
    cdi_tuning: CdiTuning
    mode_controller: ModeController | None
    # Per-sensor display parameters, lifted out of config once.
    imu_heading_offset_deg: float
    gps_stale_s: float
    imu_stale_s: float
    adsb_stale_s: float

    def status_payload(self) -> dict[str, Any]:
        """The full live snapshot the UI renders.

        A pure read: leg auto-sequencing is owned by the lifespan task, so a
        status read (or any number of /ws clients) never mutates navigation.
        Non-finite floats become null so the frame is always valid JSON.
        """
        payload = serializers.status_payload(
            self.state.snapshot(),
            heading_offset_deg=self.imu_heading_offset_deg,
            now_monotonic=time.monotonic(),
            gps_stale_s=self.gps_stale_s,
            imu_stale_s=self.imu_stale_s,
            adsb_stale_s=self.adsb_stale_s,
            cdi_tuning=self.cdi_tuning,
        )
        result: dict[str, Any] = serializers.finite_or_none(payload)
        return result


def build_context(
    config: AppConfig,
    state: AppState,
    mode_controller: ModeController | None,
) -> AppContext:
    """Load the read-only databases and assemble the router context."""
    # Aviation database (ident → coordinates + search), loaded once. Read-only and
    # off the data path; an empty db (missing navdata) just means idents can't be
    # resolved, never an error.
    navdb = NavDb.load()
    # Bundled route/approach database (the maintainable routes/*.json files), loaded
    # once alongside navdb — same read-only, off-the-data-path contract (ADR-0013).
    routedb = RouteDb.load()
    # Angular CDI sensitivity (OBS/approach), built once from config — passed into
    # the pure guidance math so the needle model stays tunable without code edits.
    cdi_tuning = CdiTuning(
        vor_deg=config.nav.vor_fullscale_deg,
        ils_loc_deg=config.nav.ils_loc_fullscale_deg,
        ils_gs_deg=config.nav.ils_gs_fullscale_deg,
        min_nm=config.nav.cdi_min_nm,
        max_nm=config.nav.cdi_max_nm,
    )
    return AppContext(
        config=config,
        state=state,
        navdb=navdb,
        routedb=routedb,
        cdi_tuning=cdi_tuning,
        mode_controller=mode_controller,
        imu_heading_offset_deg=config.imu_serial.heading_offset_deg,
        gps_stale_s=config.serial.stale_timeout_s,
        imu_stale_s=config.imu_serial.stale_timeout_s,
        adsb_stale_s=config.adsb.stale_timeout_s,
    )
