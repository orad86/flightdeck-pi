# ADR-0008 · GPS-aided AHRS fusion for the RSX-UM7 (display-only)

**Status:** Accepted · **Date:** 2026-06-28
**Builds on:** ADR-0001 (threads, not asyncio), ADR-0004 (web off the data path).
**Refines:** ADR-0007 (the IMU is display-only) — still display-only, but the
fusion now *reads* GPS state. This ADR documents that new, read-only dependency.

## Context

The RSX-UM7 is an **unaided MEMS AHRS**: its onboard filter references gravity
from the accelerometer. That is fine at rest, but in flight the accelerometer
measures *specific force* (gravity + kinematic acceleration), so under sustained
acceleration the attitude estimate is wrong:

- **Coordinated turns** tilt the apparent-gravity vector, so accel-referenced
  roll **under-reads** the true bank.
- **Takeoff / longitudinal acceleration** is read as a **false nose-up** pitch.
- Heading is **uncorrected magnetic** (a static `heading_offset_deg` only), and
  swings during banked turns.

So the artificial horizon, while perfectly fine as a Status display at rest, is
untrustworthy as an attitude reference during airborne maneuvers — and nothing
warned the operator of that envelope.

The receiver already parses drift-free **true course-over-ground** and **ground
speed** (RMC/VTG) plus **GGA altitude**. That GPS motion is exactly what is
needed to estimate, and cancel, the kinematic-acceleration error.

## Decision

**Add an optional, display-only GPS-aided complementary filter that corrects the
UM7 attitude during maneuvers, and make its trust level a first-class UI output.
It stays off the GNSS data/log path and only ever reads GPS state.**

- **Two pure modules, `math`-only (no new dependency):**
  - `gps_kinematics.py` — turns successive `GnssState` fixes into NED velocity
    and (differentiated, low-passed) horizontal acceleration, plus an **advisory**
    vertical speed from GGA altitude.
  - `ahrs_fusion.py` — `step(ahrs, sample, kinematics, params) -> AhrsState`
    folds one UM7 sample + GPS kinematics into an immutable `AhrsState`, exactly
    like `imu_model.apply_pchra` folds a sentence. It integrates body gyro rates
    (`$PCHRR`) and corrects toward a reference attitude. Heading blends the gyro
    toward GPS course when moving; below a speed threshold it falls back to
    magnetic.
- **Two attitude strategies (the reference the gyro is corrected toward):**
  - **Strategy B (default).** Correct toward the UM7's own accel-referenced
    attitude, but **only when GPS shows the platform is not accelerating**; mid-
    maneuver the trust falls to zero and the filter rides the gyro. Needs gyro
    rates only — no accelerometer.
  - **Strategy A (opt-in, `gravity_recovery_enabled`) — the intended *in-flight*
    mode.** The accelerometer measures specific force `f = a - g`; subtract the
    GPS kinematic acceleration (rotated into the body frame via the current
    attitude) to recover the gravity direction, and read roll/pitch from it. The
    deployment target is an **aircraft**, where a coordinated turn makes the
    accelerometer under-read bank and acceleration fakes pitch; Strategy A
    re-references attitude *through* the maneuver and corrects exactly those
    errors, without accruing gyro drift. The rest-state math is exact (it
    reproduces the UM7 attitude to 0.02°, confirmed on real data) and the code is
    bounded with a `|g|`-magnitude sanity gate that rejects high-jerk / bad-sync
    samples and falls back to Strategy B. It is **opt-in and off by default**
    until validated against a real *flight* capture — the only data on hand was a
    **car**, which cannot validate a banking-turn correction (a car corners flat).
    That replay is still instructive as a counter-example: a non-banking ground
    vehicle has no hidden bank, so the GPS-vs-accelerometer lateral mismatch
    becomes *injected* false bank (cornering mean |roll| 3.7° raw UM7 → 10.8°
    Strategy A). **Strategy A must not be enabled on ground vehicles.**
- **Honesty is an output, not a footnote.** `AhrsState.mode` is `FUSED`
  (GPS-aided this step), `DEGRADED` (running, but GPS/maneuver outside the modeled
  envelope — leaning on gyro/UM7 alone), or `UNAIDED` (no gyro rates — raw UM7
  pass-through). The UI pill shows it (green / amber / green) so the operator
  never over-trusts an unaided horizon mid-maneuver.
- **Isolation preserved (refines ADR-0007).** The IMU thread reads GPS through a
  new narrow accessor `AppState.gnss_snapshot()` — **read-only**, cached, and
  refreshed a few times a second. The IMU path observes GPS but never mutates it;
  GPS logging and TCP broadcast cannot be affected by anything in the fusion.
  Fusion is **off by default** (`imu_fusion.enabled = false`): the display then
  behaves exactly as before.
- **Vertical motion from altitude.** Standard NMEA has no vertical-velocity
  field, but vertical speed is simply GGA altitude differentiated over time, and
  the fuser computes it (`gps_kinematics`) — surfaced as the **V/S** and
  flight-path-angle readouts. On the reference capture this is ~0.3 m/s (≈60 fpm)
  RMS at 1 Hz — clean enough to display directly. Its derivative, **vertical
  acceleration** (load factor), is folded into the maneuver-trust magnitude (next
  point) so pull-ups, push-overs, and turbulence trigger gyro-riding even with no
  horizontal acceleration. Being a second derivative of altitude it is the
  noisiest signal, so it gets the heaviest low-pass (`vaccel_lowpass_tau_s`) — and
  its only effect is to *lower* trust (flag DEGRADED), which is the safe direction:
  noise can cause a spurious DEGRADED, never a spurious over-trust.
- **Why vertical feeds the trust gate, not a pitch correction.** A pure vertical
  acceleration scales apparent gravity along the same axis — it changes the
  *magnitude* of measured specific force (so `|f| ≠ g`, i.e. the accelerometer is
  an unreliable gravity reference) but does **not tilt** its direction, so it
  carries no attitude-*angle* information. Hence it gates *whether to ride the
  gyro*, not roll/pitch. (Replaying the reference flight, adding the vertical term
  left the FUSED/DEGRADED split unchanged — it is a conservative safety net, not a
  behaviour change on benign data.) Replacing attitude pitch with GPS flight-path
  angle is intentionally avoided: they differ by angle of attack, so it would bias
  the horizon. Auto-learned magnetic declination and measured-accelerometer
  gravity recovery (Strategy A) remain deferred to a later (Phase C) ADR.

## Alternatives considered

- **GNSS dual-antenna attitude (moving-baseline RTK).** The aviation-grade answer
  for drift-free true heading/attitude, but needs a second antenna + receiver.
  Out of scope: the decision was to stay on current single-antenna hardware.
- **Full GPS/INS EKF with numpy/scipy.** More capable, but adds heavy
  dependencies (needs its own ADR) and complexity for a display-only aid. A
  pure-`math` complementary filter is enough for situational awareness.
- **Leaving the UM7 unaided and only documenting the limitation.** Honest but
  unhelpful in flight; the GPS data to do better was already on hand.

## Consequences

- **Not a certified instrument.** This is a situational-awareness aid. The mode
  pill and this ADR keep that explicit; gains are conservative and configurable.
- **Hardware dependency (Phase 0 — confirmed).** Fusion needs the UM7 emitting
  body gyro rates as `$PCHRR`. The layout is now **confirmed from a real UM7
  capture**: `$PCHRR,<time>,<proc x,y,z>,<raw x,y,z>` — the processed triple reads
  a constant `0.00` (unpopulated) so `imu_model.parse_pchrr` uses the **raw gyro
  triple** (deg/s; ±55°/s seen in turns). The stream also carries `$PCHRS,<idx>`
  packets (idx 0 = gyro, 1 = accel in g, 2 = mag), so a measured-accelerometer
  gravity recovery (Strategy A) is available for Phase C; v1 does not need it.
  Raw `$PCHRR` is logged like every other sentence (ADR-0001), so recorded flights
  are a free offline tuning corpus. Gyro bias (~0.2–0.5°/s) is washed out by the
  complementary correction toward the UM7 attitude during calm flight.
- **No new runtime dependency, no new event codes.** Reconnect/stale events are
  reused with `device="imu"`.
- A fusion fault degrades gracefully: bad/again-stale GPS → `DEGRADED` and the
  raw UM7 attitude; missing rates → `UNAIDED`. Worst case the horizon shows what
  it shows today.
