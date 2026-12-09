"""Flight-director command-law tests (pure; ADR-0028).

Each test pins one advisory behaviour of ``compute_fd`` — the sign of a command, a
clamp, or the ``valid`` gate — so the law stays a predictable, documented function.
The FD is display-only: these assert what the V-bar *shows*, never aircraft control.
"""

from __future__ import annotations

from flightdeck_pi.flight_director import (
    BANK_LIMIT_DEG,
    PITCH_DOWN_LIMIT_DEG,
    PITCH_UP_LIMIT_DEG,
    FdCommand,
    compute_fd,
)


def _fd(**over: object) -> FdCommand:
    """compute_fd with sane straight-and-level defaults; override per test."""
    kwargs: dict[str, object] = dict(
        on=True,
        lateral=None,
        vertical="alt",
        selected_hdg_deg=None,
        selected_alt_ft=None,
        selected_vs_fpm=None,
        alt_hold_ft=None,
        desired_track_deg=None,
        cross_track_nm=None,
        vnav_active=False,
        vertical_deviation_ft=None,
        roll_deg=0.0,
        pitch_deg=0.0,
        heading_deg=0.0,
        gps_track_deg=0.0,
        altitude_ft=5000.0,
        ground_speed_kn=100.0,
    )
    kwargs.update(over)
    return compute_fd(**kwargs)  # type: ignore[arg-type]


def test_off_is_invalid_and_zero() -> None:
    """With the FD disarmed the command is invalid and the bars are centred."""
    cmd = _fd(on=False, lateral="hdg", selected_hdg_deg=90.0)
    assert cmd.valid is False
    assert cmd.roll_cmd_deg == 0.0 and cmd.pitch_cmd_deg == 0.0


def test_no_attitude_is_invalid() -> None:
    """No live roll/pitch (IMU gap) ⇒ invalid, so the PFD hides the V-bar."""
    assert _fd(roll_deg=None).valid is False
    assert _fd(pitch_deg=None).valid is False


def test_hdg_mode_banks_toward_the_bug() -> None:
    """HDG mode banks right for a bug to the right, left for a bug to the left."""
    assert _fd(lateral="hdg", selected_hdg_deg=10.0, heading_deg=0.0).roll_cmd_deg > 0
    assert _fd(lateral="hdg", selected_hdg_deg=350.0, heading_deg=0.0).roll_cmd_deg < 0


def test_no_lateral_mode_is_wings_level() -> None:
    """With no lateral mode selected the roll command is exactly wings-level."""
    assert _fd(lateral=None, selected_hdg_deg=90.0).roll_cmd_deg == 0.0


def test_nav_intercept_commands_toward_the_course() -> None:
    """+cross-track (right of course) commands a LEFT bank to regain the centreline."""
    right = _fd(lateral="nav", desired_track_deg=0.0, cross_track_nm=1.0)
    left = _fd(lateral="nav", desired_track_deg=0.0, cross_track_nm=-1.0)
    assert right.roll_cmd_deg < 0
    assert left.roll_cmd_deg > 0


def test_fms_and_nav_share_the_intercept_law() -> None:
    """FMS lateral tracks the course the same way NAV does (same guidance)."""
    nav = _fd(lateral="nav", desired_track_deg=90.0, cross_track_nm=0.5, gps_track_deg=90.0)
    fms = _fd(lateral="fms", desired_track_deg=90.0, cross_track_nm=0.5, gps_track_deg=90.0)
    assert nav.roll_cmd_deg == fms.roll_cmd_deg


def test_nav_without_guidance_is_wings_level() -> None:
    """NAV/FMS with no active guidance (no DTK/xtk) falls back to wings-level."""
    assert _fd(lateral="nav", desired_track_deg=None, cross_track_nm=None).roll_cmd_deg == 0.0


def test_bank_command_is_clamped() -> None:
    """A large heading error is limited to the standard bank limit."""
    cmd = _fd(lateral="hdg", selected_hdg_deg=120.0, heading_deg=0.0)
    assert cmd.roll_cmd_deg == BANK_LIMIT_DEG


def test_alt_mode_holds_the_captured_altitude() -> None:
    """ALT hold flies toward alt_hold_ft (the captured altitude), not the preselect."""
    # A preselect far away must NOT drag ALT hold — only alt_hold_ft matters.
    up = _fd(vertical="alt", alt_hold_ft=5100.0, selected_alt_ft=9000.0, altitude_ft=5000.0)
    down = _fd(vertical="alt", alt_hold_ft=4900.0, selected_alt_ft=9000.0, altitude_ft=5000.0)
    assert up.pitch_cmd_deg > 0
    assert down.pitch_cmd_deg < 0
    # Sitting on the hold altitude ⇒ level.
    assert _fd(vertical="alt", alt_hold_ft=5000.0, altitude_ft=5000.0).pitch_cmd_deg == 0.0


def test_vs_mode_holds_selected_vs_away_from_the_guard() -> None:
    """Far from the preselect guard, VS mode flies the selected vertical speed."""
    assert _fd(vertical="vs", selected_vs_fpm=500.0).pitch_cmd_deg > 0
    assert _fd(vertical="vs", selected_vs_fpm=-500.0).pitch_cmd_deg < 0


def test_vs_arms_alt() -> None:
    """VS always arms ALT (the preselect is its stop guard); ALT/VNAV arm nothing."""
    assert _fd(vertical="vs", selected_vs_fpm=300.0).vertical_armed == "alt"
    assert _fd(vertical="alt", alt_hold_ft=5000.0).vertical_armed is None
    assert _fd(vertical="vnav").vertical_armed is None


def test_vs_levels_off_approaching_the_preselect_guard() -> None:
    """Closing on the preselect, VS blends toward level-off (smaller |VS| than commanded)."""
    climbing = dict(vertical="vs", selected_vs_fpm=1000.0, ground_speed_kn=120.0)
    far = _fd(selected_alt_ft=9000.0, altitude_ft=5000.0, **climbing)  # 4000 ft to go
    near = _fd(selected_alt_ft=5050.0, altitude_ft=5000.0, **climbing)  # 50 ft to go, closing
    at = _fd(selected_alt_ft=5000.0, altitude_ft=5000.0, **climbing)  # on the guard
    assert far.pitch_cmd_deg > near.pitch_cmd_deg > 0  # blending down as we close
    assert at.pitch_cmd_deg == 0.0  # levelled at the guard


def test_vs_ignores_the_guard_when_departing_it() -> None:
    """A VS set away from the preselect is not captured — it flies the full VS."""
    away = _fd(vertical="vs", selected_vs_fpm=1000.0, selected_alt_ft=4000.0, altitude_ft=5000.0)
    full = _fd(vertical="vs", selected_vs_fpm=1000.0)
    assert away.pitch_cmd_deg == full.pitch_cmd_deg


def test_vs_mode_without_reference_is_neutral() -> None:
    """VS mode with no VS reference set commands neutral pitch (monitor warns of this)."""
    assert _fd(vertical="vs", selected_vs_fpm=None).pitch_cmd_deg == 0.0


def test_vnav_nulls_vertical_deviation() -> None:
    """VNAV descends when above the path (positive deviation) and climbs when below."""
    above = _fd(vertical="vnav", vnav_active=True, vertical_deviation_ft=100.0)
    below = _fd(vertical="vnav", vnav_active=True, vertical_deviation_ft=-100.0)
    assert above.pitch_cmd_deg < 0
    assert below.pitch_cmd_deg > 0


def test_vnav_inactive_is_neutral() -> None:
    """VNAV mode with no active path commands neutral pitch (never synthetic guidance)."""
    assert _fd(vertical="vnav", vnav_active=False, vertical_deviation_ft=100.0).pitch_cmd_deg == 0.0


def test_pitch_command_is_clamped_both_ways() -> None:
    """At low ground speed a steep target VS is clamped to the pitch-command limits."""
    up = _fd(vertical="vs", selected_vs_fpm=5000.0, ground_speed_kn=10.0)
    down = _fd(vertical="vs", selected_vs_fpm=-5000.0, ground_speed_kn=10.0)
    assert up.pitch_cmd_deg == PITCH_UP_LIMIT_DEG
    assert down.pitch_cmd_deg == PITCH_DOWN_LIMIT_DEG


def test_modes_are_echoed_when_valid() -> None:
    """A valid command echoes the armed modes for the FMA annunciation."""
    cmd = _fd(lateral="fms", vertical="vnav")
    assert cmd.on is True and cmd.valid is True
    assert cmd.lateral == "fms" and cmd.vertical == "vnav"


# --------------------------------------------------------------------------- #
# AppState capture state machine (VS → ALT hand-off, ALT-hold altitude)       #
# --------------------------------------------------------------------------- #

from flightdeck_pi.app_state import AppState  # noqa: E402
from flightdeck_pi.parser import validate  # noqa: E402

# GGA fix at ~545.4 m ≈ 1789 ft.
_GGA = "$GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,*47"


def _state_with_alt() -> AppState:
    state = AppState()
    parsed = validate(_GGA)
    assert parsed is not None
    state.gnss.apply_nmea(parsed)
    return state


def test_engaging_alt_captures_present_altitude() -> None:
    """ALT hold captures the present altitude (not the preselect) as its hold target."""
    state = _state_with_alt()
    state.nav.set_selected_altitude(9000.0)  # a far preselect must NOT become the hold target
    state.nav.set_fd_vertical("alt")
    hold = state.snapshot().alt_hold_ft
    assert hold is not None and abs(hold - 1789.0) < 2.0


def test_vs_captures_and_hands_off_to_alt_at_the_guard() -> None:
    """VS flips to ALT (holding the guard altitude) once within the flip band and closing."""
    state = _state_with_alt()  # ~1789 ft
    state.nav.set_fd_vertical("vs")
    state.nav.set_selected_vs(500.0)  # climbing
    state.nav.set_selected_altitude(1800.0)  # preselect just above → within ~11 ft
    state.nav.tick_flight_director(1789.0)
    snap = state.snapshot()
    assert snap.fd_vertical == "alt"
    assert snap.alt_hold_ft == 1800.0


def test_vs_captures_on_arrival_even_if_vs_points_away() -> None:
    """Sitting on the guard (err ≈ 0) captures ALT regardless of the VS direction."""
    state = _state_with_alt()  # ~1789 ft
    state.nav.set_fd_vertical("vs")
    state.nav.set_selected_vs(-600.0)  # descending, but we're already at the guard
    state.nav.set_selected_altitude(1789.0)
    state.nav.tick_flight_director(1789.0)
    assert state.snapshot().fd_vertical == "alt"


def test_vs_does_not_capture_far_from_the_guard() -> None:
    """Far from the preselect, VS stays VS (no premature capture)."""
    state = _state_with_alt()
    state.nav.set_fd_vertical("vs")
    state.nav.set_selected_vs(500.0)
    state.nav.set_selected_altitude(9000.0)
    state.nav.tick_flight_director(1789.0)
    assert state.snapshot().fd_vertical == "vs"


def test_vs_does_not_capture_when_departing_the_guard() -> None:
    """VS set away from a nearby preselect is not captured (it is leaving that altitude)."""
    state = _state_with_alt()
    state.nav.set_fd_vertical("vs")
    state.nav.set_selected_vs(500.0)  # climbing away
    state.nav.set_selected_altitude(1750.0)  # preselect below us → departing
    state.nav.tick_flight_director(1789.0)
    assert state.snapshot().fd_vertical == "vs"
