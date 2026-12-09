# ADR-0033 · Standard holding patterns (geometry + ICAO entry)

**Status:** Superseded by [ADR-0035](0035-copilot-not-in-public-release.md) (feature removed) · **Date:** 2026-07-08
**Builds on:** ADR-0010 (pure nav math + shared command path), ADR-0011 (one command path),
ADR-0004 (off the recording path).

## Context

`navigation.py` modelled only linear legs — no holding pattern. A pilot (or the copilot) needs
to fly a standard racetrack hold at a fix, with the correct ICAO entry for the direction of
arrival. The great-circle primitives to build one already exist (`project`, `initial_bearing`,
`distance_nm`); what was missing was the holding geometry and the entry-sector logic.

## Decision

**Add pure holding geometry and entry-sector logic to `navigation.py`, and let the copilot build
and fly a hold through the same shared command path as any other route.**

1. **Geometry (`make_hold`).** A racetrack at a fix from three inputs — the inbound course, the
   turn direction (right = standard), and the leg length (holding speed × leg time). The
   straight-leg length is `speed × leg_time`; the turn radius is the **standard-rate (3°/s)**
   radius at that speed; the outbound leg is offset from the inbound leg by the turn diameter to
   the **holding side** (right of the inbound course for right turns). It returns a
   `HoldingPattern` whose `points` trace the racetrack (fix → outbound → inbound) for drawing and
   flying. Pure — no I/O, unit-tested.

2. **Entry (`hold_entry`).** The recommended ICAO entry from the aircraft's arrival heading — the
   standard **70° / 110° / 180°** sectors: **direct** over the 180° on the holding side of the
   inbound course, **teardrop** in the 70° wedge by the outbound course on the holding side, and
   **parallel** in the 110° on the non-holding side. Left-hand holds are the mirror image.

3. **Copilot tool (`enter_hold`).** Resolves the fix (navdb ident / explicit lat-lon / present
   position via the same `resolve_point` the UI uses), reads the holding speed and arrival heading
   from the live snapshot, builds the pattern, and activates the racetrack as a route
   (`make_route` → `AppState.set_flight_plan` → `write_flightplan`) — the identical command path
   every other route uses (ADR-0010/0011). Off the recording path (ADR-0004). The hold's fixes are
   tagged `kind="hold"`.

## Consequences

- The copilot can enter and fly a standard hold at any fix, with the correct entry, and the Map
  draws the racetrack (as a route today; a distinct hold rendering is a follow-on).
- Fully testable with no model, network, or hardware (`tests/test_navigation.py`,
  `tests/test_copilot_hold.py`).

## Alternatives considered

- **A dedicated `mode="hold"` in `compute_nav`** with continuous racetrack guidance and automatic
  turn anticipation. More faithful, but a large change to the guidance core; deferred. Flying the
  racetrack as a route delivers the geometry + entry now without touching `compute_nav`.
