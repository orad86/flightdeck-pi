"""The ImuSerialReader thread: read $PCHRA sentences from the RSX-UM7 IMU.

Threading role: one thread, the source of the IMU data path. Mirrors
serial_reader.py but without a broadcaster and with $PCHRA-specific state
updates. It owns the IMU serial connection and the read buffer.

Flow per sentence (order matters for recording integrity):
  1. Put the raw line on the log queue *before* parsing — a bad parse can
     never cause data loss (same principle as GPS logging, ADR-0001).
  2. If the line starts with ``$PCHRA``, decode and fold into ``AppState``.

Reconnect: a serial error or stale stream closes and reconnects with
exponential backoff, identical to SerialReader.

Failure mode: never raises out of ``run``; serial errors become reconnects.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from queue import Queue
from typing import Protocol

from flightdeck_pi._util import RateLimiter
from flightdeck_pi.ahrs_fusion import AhrsState, FusionParams, ImuSample
from flightdeck_pi.ahrs_fusion import step as ahrs_step
from flightdeck_pi.app_state import AppState
from flightdeck_pi.config import ImuFusionConfig, ImuSerialConfig
from flightdeck_pi.events import EventCode, emit_event
from flightdeck_pi.gps_kinematics import KinematicsState, update_kinematics
from flightdeck_pi.imu_model import ImuRates, ImuState, parse_pchrr, parse_pchrs
from flightdeck_pi.imu_model import apply_pchra as _parse_pchra
from flightdeck_pi.nmea_model import GnssState
from flightdeck_pi.threads import StoppableThread

# Standard gravity, to convert the UM7 accelerometer ($PCHRS,1) from g to m/s².
_G_MPS2 = 9.80665
# Ceiling for a newline-free tail in the read buffer. A $PCHR sentence is under
# 100 bytes, but a wrong baud rate or electrical noise can stream bytes with no
# newline forever. Without a cap the buffer would grow until the Pi runs out of
# memory. Same defensive ceiling as the GNSS reader (serial_reader.py).
_MAX_BUFFER_BYTES = 65536


class ImuPort(Protocol):
    """Minimal serial interface the IMU reader needs — pyserial Serial satisfies it."""

    def read(self, size: int) -> bytes: ...
    def close(self) -> None: ...


ImuPortFactory = Callable[[], ImuPort]


class ImuSerialReader(StoppableThread):
    def __init__(
        self,
        config: ImuSerialConfig,
        state: AppState,
        raw_log_queue: Queue[bytes],
        *,
        open_port: ImuPortFactory,
        clock: Callable[[], float] = time.monotonic,
        fusion: ImuFusionConfig | None = None,
    ) -> None:
        super().__init__(name="imu-serial-reader")
        self._config = config
        self._state = state
        self._log_queue = raw_log_queue
        self._open_port = open_port
        self._clock = clock
        self._buffer = b""
        # Rate-limit parse-failure events so a noisy stream doesn't flood the log.
        self._bad_line_limiter = RateLimiter(1.0, clock=clock)

        # --- GPS-aided fusion (display-only, ADR-0008) ---
        # Off by default: with no fusion config the reader behaves exactly as
        # before (raw UM7 attitude via apply_pchra). When enabled we additionally
        # combine $PCHRA attitude with the latest $PCHRR gyro rates and a cached,
        # read-only GPS snapshot to produce a fused AhrsState.
        self._fusion = fusion
        self._fusion_enabled = fusion is not None and fusion.enabled
        self._fusion_params = _build_params(fusion) if fusion is not None else FusionParams()
        self._ahrs = AhrsState()
        self._kin = KinematicsState()
        self._last_rates: ImuRates | None = None
        self._last_accel: tuple[float, float, float] | None = None  # body accel, m/s² (Strategy A)
        self._gnss = GnssState()  # cached GPS, refreshed at fusion.gnss_refresh_interval_s
        self._gnss_refreshed_at = 0.0

    def run(self) -> None:
        """Connect, read, and reconnect until asked to stop."""
        backoff = self._config.reconnect_backoff.initial_s
        while not self.stopping:
            # Park while paused so Simulator/Playback owns the IMU stream (ADR-0014).
            if self.paused:
                self._wait_while_paused()
                continue
            try:
                self._run_one_connection()
                backoff = self._config.reconnect_backoff.initial_s  # clean exit: reset
            except OSError as exc:
                emit_event(
                    EventCode.PORT_RECONNECT, device="imu", error=str(exc), backoff_s=backoff
                )
                if self._sleep_or_stop(backoff):
                    break
                backoff = min(backoff * 2, self._config.reconnect_backoff.max_s)

    def _run_one_connection(self) -> None:
        """Open the IMU port and read until stop, pause, stale stream, or an error."""
        port = self._open_port()
        emit_event(EventCode.PORT_OPEN, device="imu")
        last_rx = self._clock()
        try:
            while not self.stopping and not self.paused:
                data = port.read(self._config.read_chunk_bytes)
                if not data:
                    # A deliberate stop/pause is a clean exit, not a stale stream.
                    if self._should_pause_or_stop():
                        break
                    if self._clock() - last_rx > self._config.stale_timeout_s:
                        emit_event(EventCode.STALE_STREAM, device="imu")
                        raise OSError("IMU stale stream: no data within stale_timeout_s")
                    continue
                last_rx = self._clock()
                self._consume(data)
        finally:
            port.close()
            emit_event(EventCode.PORT_CLOSED, device="imu")

    def _consume(self, data: bytes) -> None:
        """Append bytes and process every complete line in the buffer."""
        self._buffer += data
        while b"\n" in self._buffer:
            line, _, self._buffer = self._buffer.partition(b"\n")
            self._handle_line(line.rstrip(b"\r"))
        # Defensive: a tail this long is not framed $PCHR data. Drop it and say so
        # (rate-limited) so a misconfigured IMU is diagnosable in the field.
        if len(self._buffer) > _MAX_BUFFER_BYTES:
            self._buffer = b""
            if self._bad_line_limiter.allow():
                emit_event(EventCode.PARSER_MALFORMED, device="imu", reason="no line ending")

    def _handle_line(self, line: bytes) -> None:
        """Log the raw line, then update IMU state from $PCHR* sentences."""
        if not line:
            return
        # 1. Log first — recording integrity before parsing (ADR-0001).
        self._log_queue.put(line)
        # 2. Only $PCHR* sentences carry IMU data; everything else is logged only.
        if not line.startswith(b"$PCHR"):
            return
        try:
            text = line.decode("ascii", errors="replace")
        except Exception:
            if self._bad_line_limiter.allow():
                emit_event(EventCode.PARSER_MALFORMED, device="imu")
            return

        now = self._clock()
        if line.startswith(b"$PCHRA"):
            # Stamp last-rx so the UI's IMU "connected" check reverts when the
            # stream stops; only a valid $PCHRA advances it (state.sensors.apply_pchra).
            self._state.sensors.apply_pchra(text, ts_monotonic=now)
            if self._fusion_enabled:
                self._fuse_attitude(text, now)
        elif line.startswith(b"$PCHRR") and self._fusion_enabled:
            # Cache the latest body rates; the next $PCHRA folds them in.
            rates = parse_pchrr(text)
            if rates is not None:
                self._last_rates = rates
        elif line.startswith(b"$PCHRS") and self._fusion_enabled:
            # Cache the latest accelerometer (index 1, in g) for gravity recovery.
            sensor = parse_pchrs(text)
            if sensor is not None and sensor[0] == 1:
                _, ax, ay, az = sensor
                self._last_accel = (ax * _G_MPS2, ay * _G_MPS2, az * _G_MPS2)

    def _fuse_attitude(self, pchra_text: str, now: float) -> None:
        """Combine $PCHRA + cached rates + GPS into a fused AhrsState (ADR-0008).

        Strictly display-only: a failure here can never touch logging/broadcast,
        and we read GPS state read-only (never mutate it). If the $PCHRA can't be
        parsed we simply skip this step — the unaided ImuState already updated.
        """
        parsed = _parse_pchra(ImuState(), pchra_text)
        if parsed.roll_deg is None or parsed.pitch_deg is None or parsed.heading_deg is None:
            return
        self._refresh_gnss(now)
        assert self._fusion is not None  # _fusion_enabled implies a config
        self._kin = update_kinematics(
            self._kin,
            self._gnss,
            now,
            accel_tau_s=self._fusion.accel_lowpass_tau_s,
            vspeed_tau_s=self._fusion.vspeed_lowpass_tau_s,
            vaccel_tau_s=self._fusion.vaccel_lowpass_tau_s,
            dt_max_s=self._fusion.kin_dt_max_s,
        )
        rates = self._last_rates
        accel = self._last_accel
        sample = ImuSample(
            roll_deg=parsed.roll_deg,
            pitch_deg=parsed.pitch_deg,
            mag_heading_deg=parsed.heading_deg,
            p_dps=rates.p_dps if rates is not None else None,
            q_dps=rates.q_dps if rates is not None else None,
            r_dps=rates.r_dps if rates is not None else None,
            ax_mps2=accel[0] if accel is not None else None,
            ay_mps2=accel[1] if accel is not None else None,
            az_mps2=accel[2] if accel is not None else None,
            t_monotonic=now,
        )
        self._ahrs = ahrs_step(self._ahrs, sample, self._kin.kinematics, self._fusion_params)
        self._state.sensors.apply_ahrs(self._ahrs, ts_monotonic=now)

    def _refresh_gnss(self, now: float) -> None:
        """Re-read the cached GPS snapshot at most every gnss_refresh_interval_s.

        Reading per IMU sample (tens of Hz) would needlessly contend the data-path
        lock; the receiver only emits fixes a few times a second, so a low refresh
        rate loses nothing. Read-only — the IMU path never writes GPS state.
        """
        assert self._fusion is not None
        if now - self._gnss_refreshed_at >= self._fusion.gnss_refresh_interval_s:
            self._gnss = self._state.gnss_snapshot()
            self._gnss_refreshed_at = now


def _build_params(fusion: ImuFusionConfig) -> FusionParams:
    """Map the config section onto the pure filter's tuning struct."""
    return FusionParams(
        attitude_tau_s=fusion.attitude_tau_s,
        heading_tau_s=fusion.heading_tau_s,
        heading_min_speed_mps=fusion.heading_min_speed_mps,
        maneuver_accel_threshold_mps2=fusion.maneuver_accel_threshold_mps2,
        maneuver_accel_max_envelope_mps2=fusion.maneuver_accel_max_envelope_mps2,
        max_dt_s=fusion.max_dt_s,
        gravity_recovery_enabled=fusion.gravity_recovery_enabled,
        gravity_recovery_max_g_dev=fusion.gravity_recovery_max_g_dev,
    )
