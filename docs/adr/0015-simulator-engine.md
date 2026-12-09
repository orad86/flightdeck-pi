# ADR-0015 · Simulator engine + NMEA/$PCHRA synthesis

**Status:** Accepted · **Date:** 2026-07-01
**Builds on:** ADR-0014 (operating modes: pause readers + direct-to-AppState
engines), ADR-0007 (ADS-B display-only), ADR-0010 (the `navigation` math reused
to step the aircraft).
**Later extended by:** ADR-0029 (the engine optionally closes the loop through an
autopilot servo when the copilot has the controls — still off the data path, still
no logger/broadcaster).

## Context

ADR-0014 established that Simulator mode pauses the live readers and lets an
engine write straight into `AppState` (UI-only — no logging, no broadcast). This
ADR records *how* the synthetic aircraft is flown and turned into sensor data.

The private predecessor project had this in `os100.py → aircraft_sim`: heading
integrated a commanded turn rate, a wind triangle separated track from heading,
and altitude/speed were commanded directly. The user wants the same **manual**
control model (keyboard + sliders — no auto-fly), modernized onto this repo's
pure nav math and clean threading, and explicitly as the app's full end-to-end
**test** harness with no hardware.

## Decision

1. **Pure, deterministic kinematics.** `sim/kinematics.py` is a pure
   `step(SimState, SimControls, dt) -> SimState` — no clock, no randomness.
   Heading integrates `turn_rate_dps`; a **wind triangle** yields track + ground
   speed (so GPS course can differ from IMU heading); the aircraft advances along
   its track via the shared great-circle `navigation.project`; bank is the
   coordinated-turn angle and pitch the flight-path angle. Determinism is what
   makes the engine usable as a reproducible test fixture.

2. **NMEA/$PCHRA encoders, the repo's first.** `sim/nmea_encode.py` is the exact
   inverse of each field reader in `nmea_model` / `imu_model`: GGA/RMC/VTG/GSA/GSV
   + `$PCHRA`, XOR-checksummed like `parser.validate`. A round-trip test pins
   encode → parse → state. GGA advertises **fix quality 8 ("Simulated")** so the
   UI badge is honest rather than impersonating a real fix.

3. **One thread, writing only to AppState.** `sim/engine.py:SimEngine` is a
   `StoppableThread` that, each tick, folds the commanded controls into the
   kinematics, encodes the state, and ingests it via the shared
   `ingest.py` helpers (`validate → apply` + liveness, **no** log/broadcast),
   plus synthetic ADS-B traffic and a live `SimReadout`. It holds no logger queue
   and no broadcaster, so it *structurally* cannot record or broadcast. `_tick`
   is callable without the thread, so tests fly a fixed scenario on a fake clock.

4. **`ingest.py` is shared, not reader-coupled.** The validate→apply+liveness
   path is factored out of `SerialReader._handle_line` (minus log/broadcast) so
   both the Simulator and (later) Playback engines reuse it. The live readers,
   which *do* log and broadcast, are untouched.

5. **Reuse, don't duplicate, the nav math.** `_project` was promoted to a public
   `navigation.project` rather than copied, so the simulator's positions and the
   guidance math agree to the metre.

## Consequences

- The whole display/nav stack (parser → GnssState/ImuState → `compute_nav` →
  telemetry) can be exercised end-to-end with zero hardware; `tests/
  test_sim_engine.py` is that headline test, and the app boots into Simulator via
  `modes.default: simulator`.
- Synthetic data cannot leak to disk or TCP: the engine has no path there, and
  the readers that do are paused (ADR-0014).
- Runtime keyboard/slider control (the web command path) and the `mode` telemetry
  block are deliberately deferred to later PRs; here the aircraft flies the
  configured start state and is driven programmatically (tests / `set_controls`).

## Alternatives considered

- **Build `ParsedSentence`/`GnssState` directly, skip NMEA encoding.** Faster, but
  it would bypass the real parser (losing test fidelity) and leave nothing to
  broadcast/log should that ever be wanted. Rejected: the encode→parse round-trip
  is cheap and exercises more of the stack.
- **Auto-fly the active flight plan.** A natural extension (the old FMS could be
  driven this way), but the user chose manual-only control; auto-fly can be added
  later behind a control flag without touching the kinematics.
