"""ADR-0007 isolation: the optional sensors are display-only.

The IMU and ADS-B sensors feed only their own ``AppState`` fields. This pins the
invariant at the state boundary: no IMU/ADS-B activity — valid, garbage, or a
poll — may ever move a GNSS logging or broadcast counter. A future refactor that
accidentally wired a sensor into the recording path would fail here.
"""

from __future__ import annotations

from flightdeck_pi.adsb_model import Aircraft
from flightdeck_pi.app_state import AppState


def test_imu_and_adsb_activity_never_touch_logging_or_broadcast() -> None:
    """IMU $PCHRA (valid + garbage) and an ADS-B poll leave recording counters intact."""
    state = AppState()
    before = state.snapshot()

    state.sensors.apply_pchra("$PCHRA,10.0,1.0,2.0,180.0,*5F", ts_monotonic=1.0)  # valid
    state.sensors.apply_pchra("garbage-not-a-pchra", ts_monotonic=2.0)  # rejected
    state.sensors.update_adsb(
        (Aircraft(hex="abc123", flight="TST", lat=1.0, lon=2.0, alt_ft=1000.0),),
        ts_monotonic=3.0,
    )

    after = state.snapshot()
    # The recording/broadcast/GNSS-serial counters are untouched by sensor activity.
    assert after.broadcast == before.broadcast
    assert after.logging == before.logging
    assert after.serial == before.serial
    assert after.gnss == before.gnss

    # And the sensors DID update their own state — proving isolation, not inaction.
    assert after.imu.roll_deg == 1.0
    assert after.imu_last_rx_monotonic == 1.0  # the garbage line did not re-stamp it
    assert len(after.adsb.aircraft) == 1
