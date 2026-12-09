# ADR-0030 · Suppress forward-looking terrain warnings while established on an approach

**Status:** Superseded by [ADR-0035](0035-copilot-not-in-public-release.md) (feature removed) · **Date:** 2026-07-07
**Builds on:** ADR-0024 (proactive copilot heartbeat / situation monitor), ADR-0025 (on-Pi terrain
awareness), ADR-0010 (nav guidance), ADR-0004 (web off the data path).

## Context

The `SituationMonitor._terrain` monitor runs Forward-Looking Terrain Avoidance (FLTA): it scans the
DEM grid ahead along the ground track (`gnss.course_deg`) and flags terrain that penetrates
`altitude − clearance_buffer` as a `TERRAIN` caution/warning. That scan has **no awareness of the
intended vertical path**. On a normal instrument approach the aircraft is *deliberately* descending
a glidepath toward the runway, so the runway environment / rising ground ahead sits inside the
buffer and the FLTA branch nuisance-fires "rising terrain ahead" on essentially every stabilized
approach — training the crew to ignore the one system that must not be ignored.

The monitor already knows when the aircraft is flying an approach: `FlightPlan.mode == "approach"`
(the same signal `_deviation` uses to tighten the CDI), and `compute_nav` yields the live
cross-track and vertical deviation against the approach's localizer/glidepath scales.

## Decision

**Suppress the FLTA (`terrain_ahead`) branch — and only that branch — while the aircraft is
established on an approach and on track.** "Established" (`_established_on_approach`) means:

- `flight_plan.active` and `flight_plan.mode == "approach"`, **and**
- laterally within one full-scale localizer deflection: `abs(cross_track_nm) <= cdi_scale_nm`, **and**
- vertically within one full-scale glidepath deflection: `abs(vertical_deviation_ft) <= vnav_scale_ft`
  (when the approach carries vertical guidance; a lateral-only approach qualifies on lateral
  establishment alone — there is no glideslope to be off).

Off course or high/low, the approach is not stabilized and FLTA stays fully armed.

**The reactive low-AGL branch is never suppressed by this rule.** On-track suppression removes the
*predictive* nuisance alert but must never blind the crew to a genuine impending impact, so the
height-above-ground floor remains armed at all times.

Gated by config `copilot.terrain_suppress_on_approach` (default `true`); set it `false` to keep
raw FLTA everywhere.

## Consequences

- No behavior change outside approach mode, and none when off the localizer/glidepath — the alert
  the crew needs when they are *not* stabilized still fires.
- Pure, deterministic, hardware-free: `_established_on_approach` reuses `compute_nav`; covered by
  `tests/test_copilot_terrain.py` (established → silent; off-track → fires; flag off → fires).
- Off the data path (ADR-0004): a monitor bug can only add or drop an advisory, never touch the
  raw `.nmea` or the broadcast.
