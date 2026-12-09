# ADR-0032 · Copilot builds standard approaches (and departures) on the fly

**Status:** Superseded by [ADR-0035](0035-copilot-not-in-public-release.md) (feature removed) · **Date:** 2026-07-07
**Builds on:** ADR-0013 (approaches as route documents), ADR-0027 (online ops-agent consult),
ADR-0025 (on-device terrain), ADR-0010/0011 (one shared nav command path), ADR-0004 (off the
recording path), ADR-0009 (instrument honesty).

## Context

The bundled approach database (ADR-0013) covers a handful of runways. A pilot will ask for an
approach to a runway that isn't in it — "give me an approach for runway 28 at LLHZ". The two
things needed to build one are (a) the runway facts — threshold position, final approach course,
field/threshold elevation — and (b) standard procedure geometry. The appliance has no runway/
threshold database (navdb airports are single ARP points), and no obstacle dataset — only a
terrain DEM.

## Decision

**Let the copilot construct a standardized RNAV-style procedure locally from runway facts it
looks up online, terrain-cleared against the on-device DEM, and activate it through the same
shared nav command path — presented as a computed, unofficial procedure.**

1. **Facts from the ops-agent (the accepted offline caveat).** The runway threshold lat/lon, the
   final approach course, and the elevation come from the online ops-agent (`consult_ops_agent`,
   ADR-0027). This is the only source of that data on the appliance; it therefore **needs
   connectivity** — accepted, and surfaced to the pilot. The copilot looks the facts up, then
   passes explicit numbers to the builder, so the geometry never depends on the model parsing.

2. **Pure geometry (`copilot/procedure.py`).** `build_approach_fixes(spec, …)` builds the fix
   chain from the `navigation` primitives (`project`, `initial_bearing`, `distance_nm`):
   **IAF → FAF → RW** on a constant glidepath (default 3°, clamped 2.5–4°; FAF 5 NM, IAF 10 NM
   from the threshold, TCH 50 ft). A **T-approach** (`kind="t"`) adds an intermediate fix on the
   final and offsets the IAF onto a base leg — three candidate IAFs (left / right / centre) with
   the entry sector chosen by the aircraft's present position. Pure, deterministic, unit-tested.

3. **Terrain, not obstacles.** Each pre-threshold fix is checked against the DEM
   (`TerrainModel.scan_ahead` + `elevation_ft`) along its leg and raised to clear terrain by the
   clearance buffer; the runway threshold is never raised. There is no obstacle dataset, so the
   result clears **terrain only** — the tool labels every procedure **COMPUTED / unofficial,
   terrain-cleared, not obstacle-checked or certified**; verify before use (ADR-0009 honesty).

4. **One command path.** The built fixes activate via `make_route(fixes, approach=True)` →
   `AppState.set_flight_plan` → `write_flightplan` — the identical surface every other route uses
   (ADR-0010/0011). Off the recording path (ADR-0004).

Departures (ADR-0032, F4) reuse the same module and facts with a standard climb-gradient
geometry and the same terrain check.

## Consequences

- The copilot can fly an approach to a runway not in the bundled database, while connected.
- The geometry is a standard template, not a state-surveyed procedure — the COMPUTED label and
  the terrain-only clearance are the honesty guardrails.
- Fully testable with no model, network, or hardware (`tests/test_copilot_procedure.py`).

## Alternatives considered

- **Ship a full runway/obstacle database.** The correct long-term source, but a large offline
  data pipeline; deferred. The ops-agent lookup gets the capability now (online).
- **Let the model emit the fixes directly.** Rejected — non-deterministic and unverifiable; the
  model supplies only facts, the geometry is pure code.
