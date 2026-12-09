"""Live / simulator / playback mode blocks of the telemetry.

Threading role: none; pure functions over frozen ``state.modes`` values.
"""

from __future__ import annotations

from typing import Any

from flightdeck_pi.app_state import (
    ModeStatus,
    SimReadout,
    TransportStatus,
)
from flightdeck_pi.sim.kinematics import SimControls


def sim_readout_payload(sim: SimReadout) -> dict[str, Any]:
    """The simulated aircraft's live state (simulator mode only)."""
    return {
        "lat": sim.lat,
        "lon": sim.lon,
        "altFt": sim.alt_ft,
        "headingDeg": sim.heading_deg,
        "groundSpeedKn": sim.ground_speed_kn,
        "verticalSpeedFpm": sim.vertical_speed_fpm,
        "bankDeg": sim.bank_deg,
        "pitchDeg": sim.pitch_deg,
    }


def transport_payload(transport: TransportStatus) -> dict[str, Any]:
    """The playback transport state driving the play-bar (playback mode only)."""
    return {
        "state": transport.state,
        "elapsedS": transport.elapsed_s,
        "totalS": transport.total_s,
        "fileName": transport.file_name,
        "speed": transport.speed,
    }


def sim_controls_payload(controls: SimControls) -> dict[str, Any]:
    """The simulator's commanded controls (so the UI seeds its inputs)."""
    return {
        "turnRateDps": controls.turn_rate_dps,
        "airspeedKn": controls.airspeed_kn,
        "verticalSpeedFpm": controls.vertical_speed_fpm,
        "windDirDeg": controls.wind_dir_deg,
        "windSpeedKn": controls.wind_speed_kn,
    }


def mode_payload(mode: ModeStatus) -> dict[str, Any]:
    """The operating-mode block: mode name + the active mode's readout."""
    return {
        "mode": mode.mode,
        "sim": sim_readout_payload(mode.sim) if mode.sim is not None else None,
        "transport": transport_payload(mode.transport) if mode.transport is not None else None,
    }
