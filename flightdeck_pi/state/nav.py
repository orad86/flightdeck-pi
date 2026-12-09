"""Navigation store: flight plan, VNAV profile, reference bugs, flight director.

Web/nav-owned state (ADR-0010, ADR-0028). Every mutator runs from the web
layer — REST handlers and the auto-sequence task — and never touches the serial
reader, logger or broadcaster (ADR-0004), so changing the route can never
disturb recording. All of it is display/advisory: the flight director draws
command bars the pilot hand-flies; nothing here controls an aircraft.
"""

from __future__ import annotations

import threading

from flightdeck_pi.flight_director import ALT_CAPTURE_FLIP_FT, LateralMode, VerticalMode
from flightdeck_pi.navigation import (
    FlightPlan,
    RoutePoint,
    VProfile,
    make_direct_to,
    make_obs,
    sequence,
)
from flightdeck_pi.state.gnss import GnssStore

_FEET_PER_METRE = 3.28084  # GPS elevation (m) → ft, for the ALT-hold capture
_ALT_ARRIVED_FT = 15.0  # within this of the guard, VS captures ALT even if the VS points away


class NavStore:
    """The active route plus the mode-control references and FD modes."""

    def __init__(self, lock: threading.Lock, gnss: GnssStore) -> None:
        self._lock = lock
        # Read (under the shared lock) only to capture the present altitude when
        # ALT hold engages. The nav store never writes GNSS state.
        self._gnss = gnss
        self.flight_plan = FlightPlan()
        # The route in effect just before OBS was engaged, so a NAV→FMS toggle can
        # resume sequencing exactly where it left off (OBS replaces the whole plan
        # with a single station). None whenever OBS was not entered from a route.
        self.route_before_obs: FlightPlan | None = None
        # Operator's standard climb/descent rates for the VNAV path (ADR-0017).
        self.vprofile = VProfile()
        # Pilot-set reference bugs (ALT SEL / heading / course). None until set.
        self.selected_alt_ft: float | None = None
        self.selected_hdg_deg: float | None = None
        self.selected_crs_deg: float | None = None
        # Flight-director state (ADR-0028). VNAV armed is derived from the vertical
        # mode (``fd_vertical == "vnav"``), so the default vertical mode is ``vnav``.
        self.fd_on = False
        self.fd_lateral: LateralMode | None = None
        self.fd_vertical: VerticalMode = "vnav"
        self.selected_vs_fpm: float | None = None
        self.alt_hold_ft: float | None = None  # the altitude ALT hold holds

    # ------------------------------------------------------------ flight plan
    def set_flight_plan(self, plan: FlightPlan) -> None:
        """Replace the active flight plan (e.g. on EXEC / activate)."""
        with self._lock:
            self.flight_plan = plan
            self.route_before_obs = None  # a new route supersedes any OBS-resume target

    def clear_flight_plan(self) -> None:
        """Remove all navigation (the CLEAR action)."""
        with self._lock:
            self.flight_plan = FlightPlan()
            self.route_before_obs = None

    def direct_to(
        self, target: RoutePoint, *, lat: float, lon: float, alt_ft: float | None
    ) -> None:
        """Engage Direct-To: a single active leg from the present position to ``target``."""
        with self._lock:
            self.flight_plan = make_direct_to(target, lat, lon, alt_ft)
            self.route_before_obs = None

    def set_obs(self, station: RoutePoint, course_deg: float) -> None:
        """Engage VOR-style OBS guidance to ``station`` on the dialed ``course_deg``.

        The first engage from a route stashes that route so :meth:`resume_route`
        can restore FMS sequencing; a re-dial (already OBS) leaves the stash alone,
        so the original route survives repeated re-dials.
        """
        with self._lock:
            if self.flight_plan.mode != "obs" and self.flight_plan.active:
                self.route_before_obs = self.flight_plan
            self.flight_plan = make_obs(station, course_deg)

    def resume_route(self) -> FlightPlan | None:
        """Leave OBS and restore the route in effect before it was engaged.

        Returns the resumed plan, or None when there is nothing to resume. The
        NAV→FMS toggle path.
        """
        with self._lock:
            resumed = self.route_before_obs
            if resumed is None:
                return None
            self.flight_plan = resumed
            self.route_before_obs = None
            return resumed

    def advance_flight_plan(self, lat: float | None, lon: float | None) -> None:
        """Auto-sequence the active leg when a waypoint is passed.

        ``sequence`` returns the same object when nothing changes, so the write is
        skipped on almost every tick. OBS is a single station with no legs.
        """
        with self._lock:
            if self.flight_plan.mode == "obs":
                return
            advanced = sequence(self.flight_plan, lat, lon)
            if advanced is not self.flight_plan:
                self.flight_plan = advanced

    def set_vprofile(self, profile: VProfile) -> None:
        """Set the standard climb/descent rates the VNAV path is built from (ADR-0017)."""
        with self._lock:
            self.vprofile = profile

    # --------------------------------------------------------- reference bugs
    def set_selected_altitude(self, alt_ft: float | None) -> None:
        """Set the altitude preselect (ALT SEL), the altitude alert reference."""
        with self._lock:
            self.selected_alt_ft = alt_ft

    def set_selected_heading(self, hdg_deg: float | None) -> None:
        """Set the heading bug (0-360)."""
        with self._lock:
            self.selected_hdg_deg = hdg_deg % 360.0 if hdg_deg is not None else None

    def set_selected_course(self, crs_deg: float | None) -> None:
        """Set the course bug (0-360)."""
        with self._lock:
            self.selected_crs_deg = crs_deg % 360.0 if crs_deg is not None else None

    def set_selected_vs(self, vs_fpm: float | None) -> None:
        """Set the selected vertical speed (the VS knob); None clears it."""
        with self._lock:
            self.selected_vs_fpm = vs_fpm

    # -------------------------------------------------------- flight director
    def set_vnav_enabled(self, enabled: bool) -> None:
        """Arm/disarm VNAV. VNAV armed is the ``vnav`` vertical mode: arming selects
        it, disarming falls back to ``alt`` (altitude hold)."""
        with self._lock:
            self.fd_vertical = "vnav" if enabled else "alt"

    def set_fd_on(self, on: bool) -> None:
        """Arm/disarm the flight director master."""
        with self._lock:
            self.fd_on = on

    def set_fd_lateral(self, mode: LateralMode | None) -> None:
        """Set the FD lateral mode (hdg/nav/fms); None ⇒ wings level.

        Doesn't touch the flight plan: the needle source (OBS vs plan) is switched
        separately via :meth:`set_obs` / :meth:`resume_route`.
        """
        with self._lock:
            self.fd_lateral = mode

    def set_fd_vertical(self, mode: VerticalMode) -> None:
        """Set the FD vertical mode (alt/vs/vnav).

        Engaging ALT captures the *present* altitude as the hold target; the
        preselect is not a target, it only guards VS.
        """
        with self._lock:
            self.fd_vertical = mode
            if mode == "alt":
                elev = self._gnss.fix.elevation_m
                self.alt_hold_ft = elev * _FEET_PER_METRE if elev is not None else None

    def tick_flight_director(self, alt_ft: float | None) -> None:
        """Advance the FD vertical capture (VS → ALT). Called each UI tick.

        In VS mode ALT is armed: once we reach the preselect guard (and are moving
        toward it) the mode flips to ALT holding that altitude.
        """
        with self._lock:
            if self.fd_vertical != "vs":
                return
            sel, vs = self.selected_alt_ft, self.selected_vs_fpm
            if sel is None or alt_ft is None:
                return
            err = sel - alt_ft
            toward = vs is None or vs == 0.0 or ((err >= 0.0) == (vs > 0.0))
            arrived = abs(err) <= _ALT_ARRIVED_FT  # at the guard: capture regardless of VS dir
            if abs(err) <= ALT_CAPTURE_FLIP_FT and (toward or arrived):
                self.fd_vertical = "alt"
                self.alt_hold_ft = sel
