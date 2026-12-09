# ADR-0031 · Synthetic (GPS-derived) attitude for playback of GPS-only recordings

**Status:** Accepted · **Date:** 2026-07-07
**Builds on:** ADR-0016 (playback engine), ADR-0015 (simulator kinematics), ADR-0008/0009
(instrument honesty), ADR-0004 (web/display off the recording path).

## Context

A recording is one raw `.nmea` stream. If it was captured **without** the optional UM7 IMU,
it carries no `$PCHRA`, so replaying it drives the GPS panes but leaves the PFD blank —
"NO IMU" — even though the aircraft was clearly manoeuvring. The information needed to *show*
an attitude is latent in the GPS track: a coordinated turn banks by a known amount, and a
climb pitches by the flight-path angle. The simulator already models exactly this forward
(`sim/kinematics.py`: `bank_for_turn` = `atan(ω·V/g)`, `pitch_for_climb` = `asin(VS/TAS)`).

## Decision

**When replaying a GPS-only recording, synthesize a display-only attitude from successive GPS
fixes by running the coordinated-turn model in reverse, and tag it synthetic end-to-end so the
PFD never presents it as a measurement.**

1. **Pure estimator (`playback/synth_imu.py`).** `SyntheticImu.update(...)` folds one fix
   (course, ground speed, altitude, playback time) and returns a `SyntheticAttitude`
   (heading ≈ GPS track, roll from the observed heading-change rate via `bank_for_turn`, pitch
   from the observed vertical speed via `pitch_for_climb`). It low-pass-smooths the derived turn
   rate / vertical speed so one noisy fix can't snap the horizon, holds wings level below taxi
   speed (GPS course is meaningless when nearly stationary), and returns `None` until it has two
   spaced fixes. Stateful; `reset()` on a seek (a jump is a discontinuity, not motion).

2. **Engine wiring (`playback/engine.py`).** The index now records `has_imu`. On load, the engine
   creates a `SyntheticImu` **only** when `playback.synth_imu` is on **and** the recording has no
   IMU. Each tick that advances a GPS fix, after all due lines are applied, it feeds the fix to
   the estimator and writes the result via a new `AppState.apply_synthetic_attitude`. A recording
   that already has `$PCHRA` is replayed verbatim — real IMU always wins.

3. **Honesty (ADR-0008/0009).** `ImuState.source` is `"imu"` for a real sentence and
   `"synthetic"` for the derived attitude. The serializer sets `fusionMode: "SYNTHETIC"` and a
   `synthetic: true` flag, and the PFD draws a **SYNTHETIC** pill on the attitude ball. The
   estimate is blind to wind (track ≠ heading in a crosswind), slips/skids, and motion between
   fixes — the label makes that visible.

## Consequences

- A GPS-only replay animates the horizon instead of reading "NO IMU"; stamping the IMU liveness
  clock also makes the PFD pane available during such a replay.
- Structurally off the recording path (ADR-0016/0004): the engine holds no logger queue or
  broadcaster, so this can only drive the display.
- Pure and hardware-free: `SyntheticImu` and the engine wiring are unit-tested with no model,
  network, or serial (`tests/test_playback_synth_imu.py`, `tests/test_playback_engine.py`).

## Alternatives considered

- **Format a fake `$PCHRA` and re-parse it.** Rejected — round-tripping through the parser buys
  nothing and would obscure the synthetic origin; a dedicated mutator carries the `source` tag.
- **Full GPS-aided AHRS fusion (ADR-0008) in playback.** Overkill and misleading: fusion implies a
  real inertial sensor. A transparent kinematic estimate is the honest tool for a GPS-only log.
