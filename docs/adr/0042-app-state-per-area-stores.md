# ADR-0042 · AppState split into per-area stores behind one lock

**Status:** Accepted · **Date:** 2026-12-08
**Keeps:** ADR-0004 (one lock, `snapshot()` as the only read API).

## Context

`AppState` had grown to a 676-line class with 44 methods covering GNSS, serial counters,
broadcast, recording, IMU/ADS-B, flight plan and flight director, and operating modes. It
was safe but hard for a junior maintainer to find their way around or change: unrelated
areas sat side by side, and the method names had to carry their area (`record_broadcast_drop`,
`start_recording`).

## Decision

- Six small stores in `flightdeck_pi/state/`, one per area: `gnss`, `broadcast`,
  `recording`, `sensors`, `nav`, `modes`. Each owns its fields and the mutators for them.
- **One shared lock.** `AppState` creates a single `threading.Lock` and hands it to every
  store, so `snapshot()` still copies everything in one consistent step and its shape is
  unchanged. No web, JSON or UI change.
- `AppState` becomes a thin facade: the six stores as attributes, plus `snapshot()` and
  `gnss_snapshot()`. Writers call their area's store: `state.recording.start()`,
  `state.nav.set_obs(...)`, `state.broadcast.record_drop()`.
- Where the area is now in the attribute, the redundant part of the name is dropped:
  `start_recording` → `recording.start`, `record_broadcast_sent` → `broadcast.record_sent`.
  All other method names are unchanged.
- The value types (`LoggingStatus`, `ModeStatus`, …) live with their store and are
  re-exported from `flightdeck_pi.app_state`, so imports don't change.
- The nav store reads the GNSS store's fix (under the shared lock) to capture the present
  altitude for ALT hold; no store writes another store's fields.

## Consequences

- Each area fits on a screen (the largest store is under 200 lines) and is discoverable
  from the attribute name.
- Still one lock, so there is no new deadlock or consistency risk; critical sections are
  as small as before.
- Older ADRs mention the previous method names (e.g. `AppState.start_recording()`).
  ADRs aren't edited after the fact, so read those as `state.recording.start()`.
