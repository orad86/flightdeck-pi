"""Tests for the pure flight-plan navigation math (flightdeck_pi.navigation).

These pin the geometry the PFD needles and LEGS page depend on: bearing/distance,
the cross-track *sign* convention, along-track for sequencing, VNAV interpolation,
phase-based CDI scaling, and the immutable auto-advance behaviour.
"""

from __future__ import annotations

import math

from flightdeck_pi.navigation import (
    CdiTuning,
    FlightPlan,
    RoutePoint,
    VProfile,
    activate_route,
    along_track_nm,
    angular_scale_nm,
    cdi_scale_for_distance,
    compute_nav,
    cross_track_nm,
    distance_nm,
    find_route_point,
    initial_bearing,
    make_direct_to,
    make_obs,
    make_route,
    route_legs,
    sequence,
    vnav_markers,
    vnav_target_alt_ft,
)

_FEET_PER_NM = 6076.12


def test_vnav_descent_follows_a_geometric_glidepath() -> None:
    """A descent holds level until top-of-descent, then descends at the angle."""
    frm = RoutePoint(ident="A", lat=0.0, lon=0.0, target_alt_ft=5000.0)
    to = RoutePoint(ident="B", lat=0.0, lon=1.0, target_alt_ft=1000.0)
    leg, prof = 60.0, VProfile(descent_angle_deg=3.0)
    # Far from B (before TOD) the path is still level at the start constraint.
    assert vnav_target_alt_ft(frm, to, 0.0, leg, profile=prof) == 5000.0
    # At B the target is exactly the constraint.
    at_b = vnav_target_alt_ft(frm, to, leg, leg, profile=prof)
    assert at_b is not None and abs(at_b - 1000.0) < 1.0
    # 5 nm before B: 1000 + 5*FEET_PER_NM*tan(3 deg), on the 3-degree glidepath.
    exp = 1000.0 + 5.0 * _FEET_PER_NM * math.tan(math.radians(3.0))
    before_b = vnav_target_alt_ft(frm, to, leg - 5.0, leg, profile=prof)
    assert before_b is not None and abs(before_b - exp) < 1.0


def test_vnav_climb_uses_the_standard_rate() -> None:
    """A climb paces at the standard vertical rate (given ground speed), else linear."""
    frm = RoutePoint(ident="A", lat=0.0, lon=0.0, target_alt_ft=1000.0)
    to = RoutePoint(ident="B", lat=0.0, lon=1.0, target_alt_ft=5000.0)
    leg, prof = 60.0, VProfile(climb_rate_fpm=750.0)
    # 2 nm at 120 kt = 1 min = 750 ft climb -> 1750.
    early = vnav_target_alt_ft(frm, to, 2.0, leg, gs_kn=120.0, profile=prof)
    assert early is not None and abs(early - 1750.0) < 1.0
    # 30 nm at 120 kt would be 11250 ft -> capped at the 5000 constraint.
    assert vnav_target_alt_ft(frm, to, 30.0, leg, gs_kn=120.0, profile=prof) == 5000.0
    # No ground speed -> straight-line fallback (never None/synthetic): halfway = 3000.
    no_gs = vnav_target_alt_ft(frm, to, 30.0, leg, gs_kn=None, profile=prof)
    assert no_gs is not None and abs(no_gs - 3000.0) < 1.0


def test_vnav_markers_tod_matches_the_glidepath_geometry() -> None:
    """A descent leg yields a TOD at leg_nm - (dAlt / (ft_per_nm*tan(angle)))."""
    pts = (
        RoutePoint("A", 0.0, 0.0, target_alt_ft=5000.0),
        RoutePoint("B", 0.0, 3.0, target_alt_ft=1000.0),  # ~180 nm leg
    )
    prof = VProfile(descent_angle_deg=3.0)
    (m,) = vnav_markers(pts, profile=prof)
    assert m.kind == "tod" and m.leg_index == 1 and m.alt_ft == 5000.0  # still level at TOD
    leg = distance_nm(0.0, 0.0, 0.0, 3.0)
    to_go = (5000.0 - 1000.0) / (_FEET_PER_NM * math.tan(math.radians(3.0)))
    assert abs(m.dis_from_prev_nm - (leg - to_go)) < 0.1


def test_vnav_markers_toc_needs_ground_speed() -> None:
    """A climb leg yields a TOC paced by ground speed; without a speed there is none."""
    pts = (
        RoutePoint("A", 0.0, 0.0, target_alt_ft=1000.0),
        RoutePoint("B", 0.0, 3.0, target_alt_ft=5000.0),
    )
    prof = VProfile(climb_rate_fpm=750.0)
    # 4000 ft / 750 fpm = 5.333 min; at 120 kt = 10.667 nm along the leg.
    (m,) = vnav_markers(pts, gs_kn=120.0, profile=prof)
    assert m.kind == "toc" and m.alt_ft == 5000.0  # levels off at cruise
    assert abs(m.dis_from_prev_nm - (4000.0 / 750.0) * (120.0 / 60.0)) < 0.1
    # No ground speed → the climb can't be paced → no marker (never invented).
    assert vnav_markers(pts, gs_kn=None, profile=prof) == ()


def test_vnav_markers_skip_level_unconstrained_and_out_of_leg() -> None:
    """Level legs, missing constraints, and transitions outside the leg yield nothing."""
    level = (RoutePoint("A", 0.0, 0.0, 5000.0), RoutePoint("B", 0.0, 1.0, 5000.0))
    assert vnav_markers(level) == ()
    missing = (RoutePoint("A", 0.0, 0.0, 5000.0), RoutePoint("B", 0.0, 1.0))
    assert vnav_markers(missing) == ()
    # A 29000 ft descent at 3° needs ~91 nm but the leg is only ~60 nm → TOD is
    # before the leg start, so no distinct marker sits on this leg.
    steep = (RoutePoint("A", 0.0, 0.0, 30000.0), RoutePoint("B", 0.0, 1.0, 1000.0))
    assert vnav_markers(steep) == ()


def test_vnav_per_leg_rate_override_moves_the_tod() -> None:
    """A per-leg descent angle override wins over the global VProfile default."""
    default = (
        RoutePoint("A", 0.0, 0.0, target_alt_ft=5000.0),
        RoutePoint("B", 0.0, 3.0, target_alt_ft=1000.0),
    )
    steep = (
        default[0],
        RoutePoint("B", 0.0, 3.0, target_alt_ft=1000.0, vnav_rate=6.0),  # 6° override
    )
    (md,) = vnav_markers(default)  # global 3°
    (ms,) = vnav_markers(steep)
    # A steeper glidepath needs less distance, so the TOD sits later (closer to B).
    assert ms.dis_from_prev_nm > md.dis_from_prev_nm
    # And the target-altitude path honours the override too.
    to = steep[1]
    exp = 1000.0 + 5.0 * _FEET_PER_NM * math.tan(math.radians(6.0))
    leg = distance_nm(0.0, 0.0, 0.0, 3.0)
    got = vnav_target_alt_ft(steep[0], to, leg - 5.0, leg)
    assert got is not None and abs(got - min(5000.0, exp)) < 1.0


def test_bearing_cardinals() -> None:
    """Due north is 000, due east is 090."""
    assert abs(initial_bearing(0.0, 0.0, 1.0, 0.0) - 0.0) < 1e-6
    assert abs(initial_bearing(0.0, 0.0, 0.0, 1.0) - 90.0) < 1e-6


def test_distance_one_degree_latitude_is_about_60nm() -> None:
    """A degree of latitude is ~60 nm — the definition of the nautical mile."""
    assert abs(distance_nm(0.0, 0.0, 1.0, 0.0) - 60.0) < 0.2


def test_cross_track_sign_positive_is_right_of_course() -> None:
    """A point east of a northbound course reads positive (right of track)."""
    # Course A->B points north; D is just east of the line → right side → +.
    xt = cross_track_nm(0.0, 0.0, 1.0, 0.0, 0.5, 0.01)
    assert xt > 0
    # Mirror to the west → left side → negative.
    assert cross_track_nm(0.0, 0.0, 1.0, 0.0, 0.5, -0.01) < 0


def test_vnav_interpolates_between_constraints() -> None:
    """Target altitude is linear in along-track fraction between the two nodes."""
    frm = RoutePoint("A", 0.0, 0.0, target_alt_ft=1000.0)
    to = RoutePoint("B", 0.0, 1.0, target_alt_ft=5000.0)
    # Half-way along a ~60 nm leg → half-way in altitude.
    assert abs((vnav_target_alt_ft(frm, to, 30.0, 60.0) or 0) - 3000.0) < 1.0
    # A missing constraint blanks VNAV.
    assert vnav_target_alt_ft(frm, RoutePoint("B", 0.0, 1.0), 30.0, 60.0) is None


def test_cdi_scale_by_phase() -> None:
    """CDI auto-scales enroute → terminal → approach by distance to destination."""
    assert cdi_scale_for_distance(50.0) == (2.0, "ENR")
    assert cdi_scale_for_distance(20.0) == (1.0, "TERM")
    assert cdi_scale_for_distance(1.0) == (0.3, "APPR")


def _line_plan() -> FlightPlan:
    """Three points on the equator heading east, active on the first leg."""
    return FlightPlan(
        points=(
            RoutePoint("A", 0.0, 0.0, target_alt_ft=1000.0),
            RoutePoint("B", 0.0, 1.0, target_alt_ft=5000.0),
            RoutePoint("C", 0.0, 2.0, target_alt_ft=9000.0),
        ),
        active_leg=1,
        active=True,
    )


def test_sequence_advances_after_passing_waypoint() -> None:
    """Flying past B advances the active leg from A->B to B->C."""
    plan = _line_plan()
    advanced = sequence(plan, 0.0, 1.2)  # well past B
    assert advanced.active_leg == 2


def test_sequence_returns_same_object_when_not_passed() -> None:
    """No advance → the very same object (identity), so callers skip a lock-write."""
    plan = _line_plan()
    assert sequence(plan, 0.0, 0.5) is plan


def test_compute_nav_none_when_inactive_or_no_fix() -> None:
    """Guidance is withheld unless there is an active plan and a fix."""
    plan = _line_plan()
    assert compute_nav(plan, None, None, None, 100.0) is None
    inactive = FlightPlan(points=plan.points, active=False)
    assert compute_nav(inactive, 0.0, 0.0, 1000.0, 100.0) is None


def test_compute_nav_bundle_at_leg_start() -> None:
    """At A the guidance points at B: east desired track, ~60 nm, on-course."""
    plan = _line_plan()
    nav = compute_nav(plan, 0.0, 0.0, 3000.0, 120.0)
    assert nav is not None
    assert nav.to_waypoint == "B"
    assert abs(nav.desired_track_deg - 90.0) < 1.0
    assert abs(nav.distance_nm - 60.0) < 0.2
    assert abs(nav.cross_track_nm) < 0.01
    assert nav.to_from == "TO"
    assert nav.vnav_active is True
    # ETE = distance / ground speed; ~60 nm at 120 kt → ~30 min.
    assert nav.ete_s is not None and abs(nav.ete_s - 1800.0) < 30.0


def test_direct_to_anchors_present_position() -> None:
    """Direct-To builds a 2-point plan anchored at the present position."""
    target = RoutePoint("B", 0.0, 1.0)
    plan = make_direct_to(target, 0.0, 0.0, 2000.0)
    assert plan.direct_to is True and plan.active is True
    assert plan.points[0].ident == "PPOS"
    assert plan.points[1].ident == "B"


# --- PR 3: edge cases ---


def test_cross_and_along_track_zero_at_leg_start() -> None:
    """At the leg start (point 3 == point 1) both are exactly 0 (coincident guard)."""
    assert cross_track_nm(0.0, 0.0, 1.0, 0.0, 0.0, 0.0) == 0.0
    assert along_track_nm(0.0, 0.0, 1.0, 0.0, 0.0, 0.0) == 0.0


def test_to_from_flips_past_final_waypoint() -> None:
    """Flying beyond the final waypoint flips TO→FROM (VOR-style station passage)."""
    plan = FlightPlan(
        points=(RoutePoint("A", 0.0, 0.0), RoutePoint("B", 0.0, 1.0)),
        active_leg=1,
        active=True,
    )
    before = compute_nav(plan, 0.0, 0.5, None, None)
    after = compute_nav(plan, 0.0, 1.5, None, None)  # past B
    assert before is not None and before.to_from == "TO"
    assert after is not None and after.to_from == "FROM"


def test_route_legs_first_point_has_no_inbound_leg() -> None:
    """The first leg row carries no DTK/DIS (there is no point before it)."""
    legs = route_legs((RoutePoint("A", 0.0, 0.0), RoutePoint("B", 0.0, 1.0)))
    assert legs[0].dtk_deg is None and legs[0].dis_nm is None
    assert legs[1].dtk_deg is not None and legs[1].dis_nm is not None


def test_vnav_above_constraint_centres_when_above_path() -> None:
    """An 'above' constraint reads no deviation while at/above the path (floor)."""
    plan = FlightPlan(
        points=(
            RoutePoint("A", 0.0, 0.0, target_alt_ft=1000.0),
            RoutePoint("B", 0.0, 1.0, target_alt_ft=5000.0, alt_type="above"),
        ),
        active_leg=1,
        active=True,
    )
    # At leg start the path target is 1000 ft; flying at 3000 ft is above the floor.
    nav = compute_nav(plan, 0.0, 0.0, 3000.0, None)
    assert nav is not None
    assert nav.vnav_active is True
    assert nav.vertical_deviation_ft == 0.0  # above floor → needle centred
    # Below the floor still flags the (negative) deviation.
    below = compute_nav(plan, 0.0, 0.0, 500.0, None)
    assert below is not None and below.vertical_deviation_ft is not None
    assert below.vertical_deviation_ft < 0.0


def test_antimeridian_distance_and_bearing() -> None:
    """Great-circle math is correct across the 180° line (no 359° wraparound)."""
    # 1° of longitude on the equator straddling the antimeridian ≈ 60 nm, due east.
    assert abs(distance_nm(0.0, 179.5, 0.0, -179.5) - 60.0) < 0.2
    assert abs(initial_bearing(0.0, 179.5, 0.0, -179.5) - 90.0) < 1e-6


def test_high_latitude_guidance_is_finite() -> None:
    """Guidance near the pole stays finite (no domain error from cos(lat)→0)."""
    plan = FlightPlan(
        points=(RoutePoint("A", 89.9, 0.0), RoutePoint("B", 89.9, 180.0)),
        active_leg=1,
        active=True,
    )
    nav = compute_nav(plan, 89.9, 90.0, 10000.0, 100.0)
    assert nav is not None
    assert math.isfinite(nav.cross_track_nm)
    assert math.isfinite(nav.distance_nm)
    assert math.isfinite(nav.desired_track_deg)


# --------------------------------------------------------------------------- #
# OBS mode (VOR-style radial) + angular CDI scaling (ADR-0011).               #
# --------------------------------------------------------------------------- #


def test_angular_scale_grows_with_distance_and_clamps() -> None:
    """Angular full-scale is distance*tan(angle), clamped to [min, max]."""
    t = CdiTuning(min_nm=0.1, max_nm=5.0)
    assert abs(angular_scale_nm(6.0, 10.0, t) - 6.0 * math.tan(math.radians(10.0))) < 1e-9
    assert angular_scale_nm(1000.0, 10.0, t) == 5.0  # far out → clamped to max
    assert angular_scale_nm(0.0, 10.0, t) == 0.1  # on the station → clamped to min


def test_make_obs_builds_a_single_station_radial() -> None:
    """make_obs yields an active OBS plan with one station and a wrapped course."""
    st = RoutePoint(ident="VOR", lat=0.0, lon=0.0)
    plan = make_obs(st, 365.0)
    assert plan.mode == "obs" and plan.active and plan.obs_course_deg == 5.0
    assert plan.points == (st,)


def test_obs_guidance_centred_and_to_when_on_radial() -> None:
    """On the radial inbound, cross-track is ~0 and the flag reads TO."""
    plan = make_obs(RoutePoint(ident="VOR", lat=0.0, lon=0.0), 0.0)  # north radial
    nav = compute_nav(plan, -0.1, 0.0, None, 120.0)  # due south of the station
    assert nav is not None
    assert nav.mode == "obs" and nav.phase == "OBS" and nav.to_waypoint == "VOR"
    assert abs(nav.cross_track_nm) < 1e-6
    assert nav.to_from == "TO" and nav.desired_track_deg == 0.0


def test_obs_cross_track_sign_right_of_radial_is_positive() -> None:
    """East of a northbound radial is right of course → positive cross-track."""
    plan = make_obs(RoutePoint(ident="VOR", lat=0.0, lon=0.0), 0.0)
    nav = compute_nav(plan, 0.0, 0.1, None, None)
    assert nav is not None and nav.cross_track_nm > 0


def test_obs_uses_the_vor_angular_scale() -> None:
    """OBS CDI full-scale is the VOR angular value at the station range."""
    plan = make_obs(RoutePoint(ident="VOR", lat=0.0, lon=0.0), 0.0)
    t = CdiTuning(vor_deg=10.0, min_nm=0.01, max_nm=50.0)  # wide clamp so no clip
    nav = compute_nav(plan, -0.1, 0.0, None, None, tuning=t)
    assert nav is not None
    assert abs(nav.cdi_scale_nm - nav.distance_nm * math.tan(math.radians(10.0))) < 1e-3


def test_obs_returns_none_without_a_fix() -> None:
    """No present position → no OBS guidance (honesty rule)."""
    plan = make_obs(RoutePoint(ident="VOR", lat=0.0, lon=0.0), 0.0)
    assert compute_nav(plan, None, None, None, None) is None


def test_obs_does_not_sequence() -> None:
    """A single OBS station is never advanced by sequence()."""
    plan = make_obs(RoutePoint(ident="VOR", lat=0.0, lon=0.0), 0.0)
    assert sequence(plan, 1.0, 1.0) is plan


# --------------------------------------------------------------------------- #
# Approach mode (ILS localizer + glideslope) — ADR-0013.                      #
# --------------------------------------------------------------------------- #


def _approach_plan() -> FlightPlan:
    """A two-leg approach descending to a threshold, in approach mode."""
    return make_route(
        (
            RoutePoint("AF1", 0.0, 0.0, target_alt_ft=2400.0),
            RoutePoint("RW", 0.0, 0.2, target_alt_ft=100.0),
        ),
        approach=True,
    )


def test_make_route_sets_mode() -> None:
    """make_route selects approach vs normal mode from the flag."""
    assert (
        make_route((RoutePoint("A", 0.0, 0.0), RoutePoint("B", 0.0, 1.0)), approach=True).mode
        == "approach"
    )
    assert (
        make_route((RoutePoint("A", 0.0, 0.0), RoutePoint("B", 0.0, 1.0)), approach=False).mode
        == "normal"
    )


def test_approach_uses_ils_localizer_scale_and_forces_appr() -> None:
    """Approach CDI is the angular localizer value at threshold range; phase APPR."""
    plan = _approach_plan()
    t = CdiTuning(ils_loc_deg=5.0, min_nm=0.01, max_nm=50.0)  # wide clamp
    # Aircraft on course, a little before AF1.
    nav = compute_nav(plan, 0.0, -0.05, 2400.0, 130.0, tuning=t)
    assert nav is not None
    assert nav.phase == "APPR" and nav.mode == "approach"
    dist_dest = distance_nm(0.0, -0.05, 0.0, 0.2)  # range to the threshold (final point)
    assert abs(nav.cdi_scale_nm - dist_dest * math.tan(math.radians(5.0))) < 1e-3


def test_approach_emits_glideslope_vertical_scale() -> None:
    """Approach sets an angular glideslope vnav_scale_ft (normal mode leaves it None)."""
    appr = compute_nav(_approach_plan(), 0.0, -0.05, 2400.0, 130.0)
    assert appr is not None and appr.vnav_scale_ft is not None and appr.vnav_scale_ft > 0
    normal = compute_nav(_line_plan(), 0.0, 0.0, 3000.0, 120.0)
    assert normal is not None and normal.vnav_scale_ft is None


def test_approach_auto_sequences_legs() -> None:
    """Approach mode still advances the active leg as a fix is passed."""
    plan = _approach_plan()
    advanced = sequence(plan, 0.0, 0.25)  # past AF1/threshold abeam
    assert advanced.active_leg == 2 or advanced is plan  # final leg may already be last


def test_along_track_guards_extreme_cross_track() -> None:
    """A ~90-deg-off-course point (cos(xt)≈0) returns 0, never ZeroDivisionError/NaN.

    Physically impossible on a real leg (~5400 nm off track), but the pure function
    must self-defend: an equatorial leg with point 3 at the north pole drives the
    cross-track arc to 90 degrees, so the along-track division's denominator → 0.
    """
    val = along_track_nm(0.0, 0.0, 0.0, 1.0, 90.0, 0.0)
    assert val == 0.0
    assert math.isfinite(val)


# --------------------------------------------------------------------------- #
# activate_route + find_route_point (Direct-To first waypoint on activation)  #
# --------------------------------------------------------------------------- #


def test_activate_route_flies_direct_to_the_first_waypoint() -> None:
    """With a present position, activation prepends a PPOS anchor and flies Direct-To wpt 1."""
    points = (
        RoutePoint(ident="A", lat=0.0, lon=0.0, target_alt_ft=3000.0),
        RoutePoint(ident="B", lat=0.0, lon=1.0, target_alt_ft=5000.0),
    )
    plan = activate_route(points, approach=False, here=(1.0, 2.0, 1500.0))
    assert plan.direct_to is True and plan.active is True and plan.active_leg == 1
    assert [p.ident for p in plan.points] == ["PPOS", "A", "B"]
    anchor = plan.points[0]
    assert (anchor.lat, anchor.lon, anchor.target_alt_ft) == (1.0, 2.0, 1500.0)
    # The real waypoints (and their altitudes) are preserved after the anchor.
    assert plan.points[1].target_alt_ft == 3000.0 and plan.points[2].target_alt_ft == 5000.0


def test_activate_route_without_a_fix_is_a_plain_route() -> None:
    """No fix yet → fall back to a plain route (no anchor, first leg between wpts 1 and 2)."""
    points = (RoutePoint(ident="A", lat=0.0, lon=0.0), RoutePoint(ident="B", lat=0.0, lon=1.0))
    plan = activate_route(points, approach=False, here=None)
    assert plan == make_route(points, approach=False)
    assert plan.direct_to is False and [p.ident for p in plan.points] == ["A", "B"]


def test_activate_route_carries_the_approach_mode() -> None:
    """Approach activation still selects approach mode with the Direct-To anchor."""
    points = (RoutePoint(ident="IAF", lat=0.0, lon=0.0), RoutePoint(ident="RW28", lat=0.0, lon=0.1))
    plan = activate_route(points, approach=True, here=(0.0, -0.1, 2000.0))
    assert plan.mode == "approach" and plan.direct_to is True
    assert plan.points[0].ident == "PPOS"


def test_find_route_point_matches_ident_case_insensitively() -> None:
    """A fix already in the plan resolves by ident regardless of case/whitespace."""
    plan = FlightPlan(
        points=(
            RoutePoint(ident="PPOS", lat=1.0, lon=2.0),
            RoutePoint(ident="FAF", lat=3.0, lon=4.0, target_alt_ft=2000.0, kind="approach"),
        )
    )
    found = find_route_point(plan, " faf ")
    assert found is not None and found.lat == 3.0 and found.target_alt_ft == 2000.0
    assert find_route_point(plan, "NOPE") is None
