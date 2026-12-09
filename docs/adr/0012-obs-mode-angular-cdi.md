# ADR-0012 · OBS mode (VOR-style radial) + angular CDI scaling

**Status:** Accepted · **Date:** 2026-06-29
**Builds on:** ADR-0001 (threads, not asyncio, on the data path), ADR-0004 (the
web layer is read-only and off the recording data path), ADR-0009 (the PFD tab and
its honesty rule), ADR-0010 (flight-plan navigation source that drives the needles).

## Context

The old field FMS this project modernises (a private predecessor project) let the pilot
select an arbitrary **radial** to/from a waypoint and fly it like a VOR, with a
**green** course-deviation needle distinct from the magenta flight-plan course.
It also scaled the CDI **angularly** — full-scale deflection = `distance ×
tan(angle)` — so the needle tightened as the station neared, the way a real
VOR/ILS behaves (the legacy values were VOR ±10°, ILS localizer ±5°, glideslope
±0.7°).

ADR-0010 gave us flight-plan guidance with **fixed nautical-mile** CDI auto-scaling
(ENR ±2.0 / TERM ±1.0 / APPR ±0.3 nm). That is correct for RNAV enroute/terminal
flying, but it is not the VOR "OBS" experience the operator asked to port, and it
has no angular model. This ADR adds OBS as a first-class guidance **mode** and the
angular CDI scaling it needs. (A companion ADR adds approach mode + glideslope and
reuses the same angular model — `CdiTuning.ils_loc_deg` / `ils_gs_deg`.)

## Decision

1. **OBS is a `FlightPlan` mode, not a new subsystem.** `FlightPlan` gains
   `mode: "normal" | "obs" | "approach"` and `obs_course_deg`. An OBS plan is a
   **single station point** plus the dialed course. `make_obs(station, course)`
   builds it; `compute_nav` branches to `_compute_obs`, which measures cross-track
   off the great circle through the station on `obs_course_deg`, sets TO/FROM by
   the standard VOR rule (station ahead within ±90° of the dialed course → TO),
   and emits `phase="OBS"`. There is no VNAV and no leg sequencing for OBS.

2. **Angular CDI scaling lives in the pure math.** `CdiTuning` (a frozen dataclass,
   defaults = the legacy angles) + `angular_scale_nm(dist, angle, tuning)` compute
   `distance × tan(angle)` clamped to `[min_nm, max_nm]` so the needle neither
   collapses over the station nor grows absurd far out. OBS uses the VOR angle.
   The web layer builds one `CdiTuning` from `config.nav` and passes it into
   `compute_nav`, so the model stays tunable without code edits and the pure path
   stays clock/IO-free.

3. **Engaged from the FPL tab, dialed with the existing EHSI course bug.** A new
   per-row `OBS→` action engages OBS to that station via `POST /api/flightplan/obs`
   using the PFD course bug (shared through `localStorage.pfdCrsBug`) as the radial.
   The course bug becomes the live radial selector: while OBS is engaged its
   steppers re-dial the course via the same endpoint (ident omitted ⇒ keep the
   current station). The EHSI then draws the course pointer + CDI in **green**
   (`#2fd07a`); the map draws the green radial line through the station.

4. **Honesty rule preserved (ADR-0009/0010).** OBS guidance is produced only with a
   real position fix; without one the needle stays blank — never synthetic. OBS
   engagement itself needs no fix (a VOR radial to a known station is meaningful
   before you have a position), so the endpoint does not require one.

5. **Off the data path (ADR-0001/0004).** Everything here is pure math plus
   web-layer command/serialisation. No serial reader, logger, or broadcaster code
   is touched; an operator *or an AI agent* engaging OBS can never disturb recording.

## Consequences

- One guidance model now covers normal RNAV legs and VOR-style radials; the same
  `nav` telemetry block carries `mode` so the UI recolours rather than forking.
- The angular `CdiTuning` is the groundwork the approach/ILS ADR builds on
  (localizer + glideslope) — no second scaling mechanism.
- A single-point plan is now valid (OBS); persistence (`flightplan.json`) and
  `_nav_payload` special-case `mode == "obs"` so a field reboot restores the radial.
- `config.nav.obs_enabled` gates the feature; with it false the endpoint returns 403.

## Alternatives considered

- **Fixed nautical-mile OBS sensitivity** (e.g. a constant ±2 nm). Simpler, but it
  does not feel like a VOR and discards the legacy behaviour the operator explicitly
  wanted; angular scaling is the faithful port and reused by approach mode.
- **Frontend-only OBS** (compute deviation in JS). Rejected: it would duplicate the
  great-circle math, bypass the single source of truth, and risk drifting from the
  backend the iOS nav clients and AI agents see. Guidance stays in `navigation.py`.
