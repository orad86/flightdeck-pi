"""The immutable flight-plan data model: route points, plans, legs, guidance.

Threading role: none; plain frozen dataclasses and literal types, no logic
beyond defaults. The active :class:`FlightPlan` lives in ``state.nav``; the
maths that builds and reads these values is in :mod:`flightdeck_pi.navigation`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

AltType = Literal["at", "above", "below"]


# Guidance source: a normal multi-leg plan, a VOR-style OBS radial, or an
# approach procedure. The mode selects the CDI sensitivity model (see CdiTuning).
NavMode = Literal["normal", "obs", "approach"]


# "OBS" labels VOR-radial guidance; the distance phases label normal/approach.
Phase = Literal["ENR", "TERM", "APPR", "OBS"]


ToFrom = Literal["TO", "FROM"]


@dataclass(frozen=True)
class CdiTuning:
    """Angular CDI/glideslope full-scale deflections (degrees), ported from the
    old FMS: a needle that tightens with range, the way a real VOR/ILS feels.

    Full-scale linear deviation at a given range is ``distance * tan(angle)``,
    clamped to ``[min_nm, max_nm]`` so it neither collapses on top of the station
    nor grows absurd far out. ``vor_deg`` drives OBS mode; ``ils_loc_deg`` /
    ``ils_gs_deg`` drive approach mode (PR2). Defaults match the legacy values
    (VOR 10°, ILS localizer 5°, glideslope 0.7°); overridable via ``NavConfig``.
    """

    vor_deg: float = 10.0
    ils_loc_deg: float = 5.0
    ils_gs_deg: float = 0.7
    min_nm: float = 0.10
    max_nm: float = 5.0


@dataclass(frozen=True)
class VProfile:
    """Standard vertical-path rates the VNAV target is built from (ADR-0017).

    ``descent_angle_deg`` is the geometric flight-path angle a descent follows (a
    3° "standard" glidepath by default): the aircraft stays level until the
    computed top-of-descent, then descends at this angle to meet the constraint.
    ``climb_rate_fpm`` is the vertical speed a climb uses (converted to an
    along-track gradient via ground speed). Both are operator-set in the FPL pane
    and bounded there (descent 2.5-4 deg, climb 200-3000 fpm).
    """

    descent_angle_deg: float = 3.0
    climb_rate_fpm: float = 750.0


VnavMarkerKind = Literal["toc", "tod"]


@dataclass(frozen=True)
class VnavMarker:
    """A top-of-climb / top-of-descent point *surfaced from* the VNAV glidepath.

    These are display-only annotations for the LEGS page: they mark the along-track
    position on a leg where the vertical profile transitions (climb levels off at
    ``toc``; the level cruise meets the descent glidepath at ``tod``). They are
    derived from the *same* geometry :func:`vnav_target_alt_ft` flies (ADR-0017), so
    a marker can never disagree with the path the PFD shows — it does **not** change
    guidance. Table rendering needs no coordinates, so a marker carries only which
    leg it sits on (``leg_index``, the *to* point's index), how far along that leg it
    falls (``dis_from_prev_nm`` from the leg's *from* point), and the altitude there.
    """

    kind: VnavMarkerKind
    leg_index: int
    dis_from_prev_nm: float
    alt_ft: float


@dataclass(frozen=True)
class RoutePoint:
    """One leg endpoint: a waypoint with an optional vertical constraint.

    ``target_alt_ft`` is the editable flight level/altitude for 3-D navigation;
    ``None`` means "no constraint here", which blanks VNAV on its legs. ``kind``
    (airport/navaid/vfr/ifr/user) is carried verbatim so the UI can show the
    right glyph; it never affects the math.

    ``vnav_rate`` is an **optional per-leg override** of the vertical rate used on
    the leg *into* this point: read as a descent angle (deg) when this point is
    lower than the previous, or a climb rate (fpm) when higher. ``None`` falls back
    to the global :class:`VProfile` default — so each altitude change can carry its
    own glidepath/climb without a global setting (the direction disambiguates the
    unit, exactly as the leg's climb/descent sense already does).
    """

    ident: str
    lat: float
    lon: float
    target_alt_ft: float | None = None
    alt_type: AltType = "at"
    kind: str | None = None
    vnav_rate: float | None = None


@dataclass(frozen=True)
class FlightPlan:
    """An ordered route plus which leg is active.

    The active leg runs ``points[active_leg - 1] -> points[active_leg]`` (so
    ``active_leg`` starts at 1). ``direct_to`` is True when ``points[0]`` is a
    synthetic present-position anchor created by a Direct-To. ``active`` gates
    whether guidance/needles are produced at all.

    ``mode`` selects the guidance model: ``"normal"`` multi-leg, ``"obs"`` a
    VOR-style radial (a single station point in ``points`` plus ``obs_course_deg``
    as the dialed course), or ``"approach"`` (PR2). ``obs_course_deg`` is the
    selected radial/course, set only in OBS mode.
    """

    points: tuple[RoutePoint, ...] = ()
    active_leg: int = 1
    direct_to: bool = False
    active: bool = False
    mode: NavMode = "normal"
    obs_course_deg: float | None = None


@dataclass(frozen=True)
class RouteLeg:
    """One row of the LEGS page / one node for the map, with leg geometry.

    ``dtk_deg`` and ``dis_nm`` describe the leg *into* this point (the desired
    track and length from the previous point); both are ``None`` for the first
    point, which has no inbound leg.
    """

    ident: str
    lat: float
    lon: float
    alt_ft: float | None
    alt_type: AltType
    kind: str | None
    dtk_deg: float | None
    dis_nm: float | None
    vnav_rate: float | None = None


@dataclass(frozen=True)
class NavGuidance:
    """Everything the PFD, map, and LEGS page need for the active plan.

    ``mode`` tells the UI how to render the needle (e.g. a green OBS needle).
    ``vnav_scale_ft`` is the vertical full-scale the glideslope/VNAV needle should
    use; ``None`` lets the PFD keep its default scale (approach mode sets an
    angular glideslope scale — PR2).
    """

    to_waypoint: str
    desired_track_deg: float
    bearing_deg: float
    distance_nm: float
    cross_track_nm: float
    cdi_scale_nm: float
    phase: Phase
    to_from: ToFrom
    vnav_target_ft: float | None
    vertical_deviation_ft: float | None
    vnav_active: bool
    ete_s: float | None
    active_leg: int
    route: tuple[RouteLeg, ...]
    mode: NavMode = "normal"
    vnav_scale_ft: float | None = None
