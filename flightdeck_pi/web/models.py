"""Pydantic request-body models for the web API (input validation only).

These are the schemas FastAPI validates each request against *before* a handler
runs. Kept in one place so the routers and the flight-plan store share them
(e.g. ``RoutePointIn`` is used by the flight-plan and plan-library routers).

Threading role: none — pure declarative schemas, off the data path (ADR-0004).
The latitude/longitude/altitude bounds reject out-of-range or non-finite values
(NaN/inf) at parse time so a bad client value can never reach the great-circle
math and produce a NaN nav block.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

# Upper bounds on client-supplied collections. These keep an accidental (or
# agent) over-large request from being re-resolved and re-serialised on every
# /ws tick, or filling the disk — the web layer is off the data path (ADR-0004)
# but it should still never wedge itself. A real route is a few dozen legs.
_MAX_ROUTE_POINTS = 1000
_MAX_MAP_OBJECTS = 20000

# Latitude/longitude/altitude come straight from clients; reject out-of-range or
# non-finite values (NaN/inf) so they can never reach the great-circle math and
# produce a NaN nav block. ``allow_inf_nan=False`` rejects NaN/inf at parse time.
_Latitude = Field(default=None, ge=-90.0, le=90.0, allow_inf_nan=False)
_Longitude = Field(default=None, ge=-180.0, le=180.0, allow_inf_nan=False)
_Altitude = Field(default=None, allow_inf_nan=False)


class LoggingUpdate(BaseModel):
    """Body of POST /api/logging: every field optional (change any of them)."""

    device: str | None = None
    enabled: bool | None = None
    imuLogMode: str | None = None


# The waypoint symbols the Layers editor offers (layers.js) and the colour format its
# <input type="color"> produces. Records are rendered into Leaflet HTML, so anything
# outside these is refused rather than stored (ADR-0036: no stored XSS).
WAYPOINT_SYMBOLS = frozenset({"●", "▲", "■", "★", "✚", "⚑"})
_HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


class ObjectsDoc(BaseModel):
    """Body of PUT /api/objects — the full set of map objects to persist.

    Each record is otherwise opaque to the backend (waypoint / route / track from the
    frontend) and stored verbatim — except ``symbol`` and ``color``, which are drawn
    as HTML on the map and so must come from the editor's fixed set / be ``#rrggbb``.
    """

    objects: list[dict[str, Any]] = Field(max_length=_MAX_MAP_OBJECTS)

    @field_validator("objects")
    @classmethod
    def _safe_display_fields(cls, objects: list[dict[str, Any]]) -> list[dict[str, Any]]:
        for obj in objects:
            if "symbol" in obj and obj["symbol"] not in WAYPOINT_SYMBOLS:
                raise ValueError(f"symbol must be one of {sorted(WAYPOINT_SYMBOLS)}")
            color = obj.get("color")
            if "color" in obj and not (isinstance(color, str) and _HEX_COLOR.match(color)):
                raise ValueError("color must be #rrggbb")
        return objects


class RoutePointIn(BaseModel):
    """One waypoint in a posted flight plan.

    ``lat``/``lon`` are optional: when omitted, the backend resolves them from the
    navigation database by ``ident`` — so a human UI *or an AI agent* can post a
    route as bare identifiers. ``targetAltFt`` is the editable flight level for
    3-D navigation; ``altType`` is the FMS constraint qualifier.
    """

    ident: str
    lat: float | None = _Latitude
    lon: float | None = _Longitude
    targetAltFt: float | None = _Altitude
    altType: str = "at"
    kind: str | None = None
    # Optional per-leg VNAV rate override for the leg *into* this point: a descent
    # angle (deg) when lower than the previous point, or a climb rate (fpm) when
    # higher. None uses the global VProfile default.
    vnavRate: float | None = None


class FlightPlanIn(BaseModel):
    """Body of PUT /api/flightplan — replace (and by default activate) the route.

    ``approach`` activates the combined plan in approach mode (ILS localizer +
    glideslope on the final legs) — set by the FPL editor when an approach has been
    appended to the destination airport.
    """

    points: list[RoutePointIn] = Field(max_length=_MAX_ROUTE_POINTS)
    active: bool = True
    activeLeg: int = 1
    approach: bool = False


class DirectToIn(BaseModel):
    """Body of POST /api/flightplan/direct-to — fly direct to one waypoint."""

    ident: str
    lat: float | None = _Latitude
    lon: float | None = _Longitude
    targetAltFt: float | None = _Altitude


class ObsIn(BaseModel):
    """Body of POST /api/flightplan/obs — fly a VOR-style radial to/from a station.

    ``course`` is the dialed radial in degrees true (0-360). ``ident`` is optional:
    when omitted while OBS is already engaged, only the course is re-dialed (what
    the EHSI course-bug steppers send), keeping the current station.
    """

    course: float = Field(ge=0.0, le=360.0, allow_inf_nan=False)
    ident: str | None = None
    lat: float | None = _Latitude
    lon: float | None = _Longitude


class SavedPlanIn(BaseModel):
    """Body of PUT /api/flightplans/{name} — save a named plan to the library."""

    points: list[RoutePointIn] = Field(max_length=_MAX_ROUTE_POINTS)


class LoadRouteIn(BaseModel):
    """Body of POST /api/flightplan/load-route — load a bundled route by id."""

    id: str


class ApproachIn(BaseModel):
    """Body of POST /api/flightplan/approach — splice a bundled approach onto the route.

    Pick the approach by explicit route ``id``, or by ``airport`` (+ optional ``runway``);
    the chosen approach's fixes replace the destination airport, activating approach mode.
    """

    airport: str
    id: str | None = None
    runway: str | None = None


class VProfileIn(BaseModel):
    """Body of POST /api/nav/vprofile — standard climb/descent rates (ADR-0017).

    The FPL pane sets these; the ranges are the accepted-standard bounds (a 2.5-4 deg
    descent glidepath, a 200-3000 fpm climb). Out-of-range values are a 422.
    """

    descentAngleDeg: float = Field(ge=2.5, le=4.0, allow_inf_nan=False)
    climbRateFpm: float = Field(ge=200.0, le=3000.0, allow_inf_nan=False)


class SelectedAltIn(BaseModel):
    """Body of POST /api/nav/selected-altitude — the ALT SEL preselect (null clears)."""

    altFt: float | None = Field(default=None, ge=-2000.0, le=60000.0, allow_inf_nan=False)


class HeadingBugIn(BaseModel):
    """Body of POST /api/nav/heading-bug — the heading select 0-360 (null clears)."""

    hdgDeg: float | None = Field(default=None, ge=0.0, le=360.0, allow_inf_nan=False)


class CourseBugIn(BaseModel):
    """Body of POST /api/nav/course-bug — the course select 0-360 (null clears)."""

    crsDeg: float | None = Field(default=None, ge=0.0, le=360.0, allow_inf_nan=False)


class VnavIn(BaseModel):
    """Body of POST /api/nav/vnav — arm/disarm VNAV (the glideslope/VNAV mode)."""

    enabled: bool


class FdIn(BaseModel):
    """Body of POST /api/nav/fd — arm/disarm the flight-director master (ADR-0028)."""

    on: bool


class LateralModeIn(BaseModel):
    """Body of POST /api/nav/lateral-mode — the FD lateral mode; null ⇒ wings level."""

    mode: Literal["hdg", "nav", "fms"] | None = None


class VerticalModeIn(BaseModel):
    """Body of POST /api/nav/vertical-mode — the FD vertical mode (alt/vs/vnav)."""

    mode: Literal["alt", "vs", "vnav"]


class SelectedVsIn(BaseModel):
    """Body of POST /api/nav/selected-vs — the VS knob reference in fpm (null clears)."""

    vsFpm: float | None = Field(default=None, ge=-6000.0, le=6000.0, allow_inf_nan=False)


class ModeIn(BaseModel):
    """Body of POST /api/mode — switch the operating mode (ADR-0014).

    ``file`` names the recording to replay when ``mode == "playback"``.
    """

    mode: str
    file: str | None = None


class SimControlsIn(BaseModel):
    """Body of POST /api/sim/controls — commanded inputs, all optional (merged).

    The simulator is hand-flown (manual control): each field that is present
    replaces that commanded value; absent fields keep their current setting.
    """

    turnRateDps: float | None = Field(default=None, ge=-30.0, le=30.0, allow_inf_nan=False)
    airspeedKn: float | None = Field(default=None, ge=0.0, le=1000.0, allow_inf_nan=False)
    verticalSpeedFpm: float | None = Field(
        default=None, ge=-15000.0, le=15000.0, allow_inf_nan=False
    )
    windDirDeg: float | None = Field(default=None, ge=0.0, le=360.0, allow_inf_nan=False)
    windSpeedKn: float | None = Field(default=None, ge=0.0, le=300.0, allow_inf_nan=False)


class TransportIn(BaseModel):
    """Body of POST /api/playback/transport — one play-bar command."""

    action: str  # play | pause | stop | seek | speed
    elapsedS: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    speed: float | None = Field(default=None, gt=0.0, le=16.0, allow_inf_nan=False)
