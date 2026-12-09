# ADR-0010 · Flight-plan navigation source: wire the PFD needles (CDI + VNAV)

**Status:** Accepted (data source amended by ADR-0037) · **Date:** 2026-06-29
**Supersedes:** ADR-0009 §5 (the lateral-CDI and glideslope needles were withheld
"until a real navigation source exists").
**Builds on:** ADR-0001 (threads, not asyncio, on the data path), ADR-0004 (the
web layer is read-only and off the recording data path), ADR-0009 (the PFD tab and
its honesty rule).

## Context

ADR-0009 deliberately left the EHSI lateral CDI and the EADI vertical-deviation
needle undrawn, because deviation requires a real navigation target and we never
show synthetic flight data. This ADR creates that target: an **active flight plan**
the operator (or an AI agent) builds from an aviation database, with an optional
altitude per waypoint for 3-D navigation.

The reference for "how navigation should behave" is a real flight management
system (Boeing/Airbus CDU LEGS page + Garmin GTN/G1000 FPL page; FAA AIP ENR 1.17
for CDI scaling), so the model — an ordered leg list with DTK/DIS/ALT, a magenta
active leg, Direct-To, Nearest, MOD→EXEC, auto-sequencing, phase-based CDI scaling,
and VNAV from altitude constraints — is adopted rather than invented.

Two hard constraints carry over: **recording integrity is paramount** (the
navigation feature must never touch the serial reader, logger, or broadcaster), and
**no synthetic data** (needles appear only when guidance is real).

## Decision

1. **The aviation database is built offline into static JSON.** `scripts/build-navdata.py`
   (stdlib only) converts the supplied `temp/*.kml` into committed
   `web/static/navdata/{airports,navaids,waypoints}.json` with a stable, documented,
   AI-friendly schema. No new runtime dependency; the field device needs no build
   step. `navdb.py` indexes the same JSON in-memory for ident→coordinate resolution.

2. **Navigation is computed in the backend and pushed as telemetry.** All geodesy
   lives in a **pure** module (`navigation.py`): bearing/distance, signed cross-track,
   along-track, VNAV interpolation, phase-based CDI scale, and immutable leg
   sequencing. The web layer reads the GNSS snapshot each `/ws` tick and emits a
   `nav` block; the PFD consumes `t.nav` exactly as it consumes `t.imu`. `nav` is
   `null` when no route is active (same null-means-hidden convention as `imu`).

3. **The active plan lives in `AppState`, off the recording path.** It is
   web/nav-owned state mutated only by the web layer (REST handlers + the tick's
   auto-sequence), through the same thread-safe command path as `start_recording()`.
   It is persisted to `flightplan.json` so it survives a reboot. A failure here can
   never block or corrupt recording (ADR-0004 preserved).

4. **The PFD draws the needles only from a live `nav` source.** The EHSI course
   pointer slews to the desired track and shows the lateral **CDI** (deviation bar +
   five dots) scaled by the telemetry-driven full-scale (**±2.0 / 1.0 / 0.3 nm**,
   auto by phase) with a **TO/FROM** flag; the EADI shows a **VNAV** vertical-deviation
   needle (±700 ft) when the active legs carry altitude constraints. When `nav` is
   inactive or a value is null, the needle is not drawn — the ADR-0009 honesty rule is
   intact, just now satisfiable.

5. **One REST surface for humans and AI agents.** The Flight Plan tab and an AI agent
   use the identical endpoints (`/api/navdb`, `/api/flightplan`,
   `/api/flightplan/direct-to`, `/api/flightplans/{name}` + `/activate`). Routes may be
   posted as **bare identifiers** (resolved server-side); unknown idents return HTTP
   422 naming the offender. There is no agent-only shortcut that could drift from the
   UI's behaviour.

## Consequences

- The EHSI/EADI now present real lateral and vertical guidance — the datalogger is a
  usable navigation display, not just a monitor.
- Because guidance is backend-computed and telemetry-pushed, the Map and PFD always
  agree, and a browser reload or a second client sees the same active route.
- The navigation feature is provably isolated from recording: it is pure math plus a
  web-layer command path, exercised headless in the test suite (an agent builds,
  saves, activates, and reads back a route with no browser).
- Speed/altitude remain GPS-derived and labelled as such; VNAV deviation is advisory
  (no air data, no certified approach guidance). This is situational awareness, not a
  certified instrument.

## Alternatives considered

- **Compute navigation in the browser.** Rejected: the route would not be a single
  source of truth across tabs/clients, would not persist server-side, and an AI agent
  would need to re-implement the math. Backend computation keeps one model.
- **A heavyweight nav-data dependency / SQLite.** Rejected for ~2k records: static
  JSON keeps the dependency list lean (ADR rule) and works offline with no build step
  on the Pi.
- **Classic monochrome CDU UI.** Rejected in favour of an EFB-hybrid look that fits
  the existing touch-first daylight-EFB theme; the FMS *navigation model* is adopted
  regardless of skin.
