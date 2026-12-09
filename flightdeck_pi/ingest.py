"""Fold synthetic/replayed sentences into AppState — UI only (ADR-0014).

Threading role: helper called from the Simulator and Playback engine threads. It
is the data path's :meth:`SerialReader._handle_line` **minus** the log queue and
the broadcaster: synthetic and replayed data must reach the UI (parse → state +
liveness) but must never be written to disk or pushed to TCP clients. The live
readers — which *do* log and broadcast — are paused while these engines run, so
the isolation is structural.

Pure-ish: no I/O, no globals; the only effect is the thread-safe ``AppState``
mutators (the same ones the real readers call).
"""

from __future__ import annotations

from flightdeck_pi.app_state import AppState
from flightdeck_pi.parser import validate


def ingest_gnss_line(state: AppState, line: bytes, *, ts: float) -> None:
    """Mark GPS live and fold one NMEA line into the GNSS state (no log/broadcast).

    Sets ``connected`` and stamps the last-rx time so the UI's GPS tile lights up
    (it needs *both* connected and fresh bytes), then validates and applies — the
    same validate→apply the serial reader does, without the log/broadcast steps.
    """
    state.gnss.set_connected(connected=True)
    state.gnss.record_serial_bytes(len(line), ts_monotonic=ts)
    parsed = validate(line)
    if parsed is None:
        state.gnss.record_invalid_sentence()
        return
    state.gnss.record_valid_sentence()
    state.gnss.apply_nmea(parsed)


def ingest_imu_line(state: AppState, line: bytes | str, *, ts: float) -> None:
    """Fold one $PCHRA line into the IMU state (display-only, no log/broadcast).

    A valid $PCHRA stamps the IMU last-rx time, which drives the UI's IMU tile
    freshness — exactly as the live IMU reader's ``apply_pchra`` path does.
    """
    text = line.decode("ascii", errors="replace") if isinstance(line, bytes) else line
    state.sensors.apply_pchra(text, ts_monotonic=ts)
