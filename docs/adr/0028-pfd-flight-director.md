# ADR-0028 · PFD flight director: advisory command bars, mode panel + round knobs

**Status:** Accepted · **Date:** 2026-07-05
**Builds on:** ADR-0010 (flight-plan navigation), ADR-0008 (attitude honesty),
ADR-0017 (VNAV standards), ADR-0023 (copilot tool catalog), ADR-0004 (web off the data path).
**Later extended by:** ADR-0029 (`compute_fd` is consumed read-only by the simulator
autopilot servo; the FD remains advisory-only for live flight).

## Context

The PFD tab showed heading/course/altitude as a wide row of −/+ steppers under the EHSI, a
NAV|FMS toggle, and a VNAV show/hide button. It read like a debug panel, not a glass cockpit,
and there was no flight-director guidance — the pilot had raw needles but nothing telling them
*how to fly* to capture a course, an altitude, or a vertical path.

We want a real flight director with standard aviation conventions, while keeping the whole
nav/PFD subsystem **display/advisory only** — it must never control the aircraft (the recording
path is sacred; ADR-0004/0010). And, like every other nav "bug", the FD must be reachable by the
on-device copilot, not just the human UI.

## Decision

**Add an advisory flight director (single-cue V-bar + FMA), a mode-control panel, and round-knob
controls to the PFD. The command law is pure Python; mode/reference state is server-authoritative;
the copilot senses and drives it through the existing command path.**

1. **Pure command law — `flight_director.py`.** `compute_fd(...)` is a pure function (no I/O, no
   globals; hard rule #4, `mypy --strict`, unit-tested) returning an immutable `FdCommand`
   (`roll_cmd_deg`, `pitch_cmd_deg`, `on`, `lateral`, `vertical`, `vertical_armed`, `valid`).
   Standard advisory laws: HDG steers the heading bug; NAV/FMS fly a cross-track intercept of the
   active course; **ALT holds the present (captured) altitude**; **VS flies the selected vertical
   speed and arms ALT — the preselect is a *stop guard***, so VS levels off smoothly on it and
   `AppState` hands the mode off VS→ALT (holding that altitude); VNAV nulls the vertical deviation.
   Bank is limited to 25°, the intercept to 45°, and pitch to +15°/−10°. Inputs are
   primitives (fed from the already-serialised imu + nav blocks), so there is no second
   `compute_nav` pass and the law is trivially testable.

2. **Server-authoritative state.** `AppState` gains `fd_on`, `fd_lateral` (`hdg|nav|fms|None` ⇒
   wings level), `fd_vertical` (`alt|vs|vnav`), and `selected_vs_fpm` (the new VS knob). The
   snapshot's `vnav_enabled` becomes **derived** (`fd_vertical == "vnav"`) so the copilot's existing
   VNAV alerting gate is unchanged; `set_vnav_enabled` maps to the vertical mode. New REST endpoints
   `/api/nav/fd`, `/api/nav/lateral-mode`, `/api/nav/vertical-mode`, `/api/nav/selected-vs` mirror
   the existing `selects` pattern, and telemetry carries a new `fd` block + extended `selects`.

3. **Copilot wiring (ADR-0023 contract).** Four new tools — `set_flight_director`,
   `set_lateral_mode`, `set_vertical_mode`, `set_selected_vs` — plus FD/mode/VS fields in the nav +
   status senses and two low-noise proactive monitor triggers (an armed lateral mode with no route;
   VS mode with no reference). One command path: the tools call the same `AppState` mutators the UI
   posts to.

4. **Frontend.** The steppers become round **knobs** overlaid in the instrument corners (ALT + VS
   on the EADI, HDG + CRS on the EHSI); the EADI draws the **FMA** mode strip and the single-cue
   **magenta V-bar** the pilot flies the boresight into; a **mode panel** (HDG · NAV · FMS / VNAV ·
   ALT · VS / FD) sits under the EHSI; the active-nav data block moves onto the EADI. The client
   renders from telemetry (`fd` + `selects`) and never computes the law.

## Consequences

- The pilot gets standard flight-director guidance; the copilot can annunciate and set every mode.
- HDG is a real lateral mode (steer the bug); with no lateral mode the FD commands wings level.
- The FD is advisory only: `valid=false` (FD off or no attitude) hides the V-bar. It cannot affect
  logging or broadcast — a rendering or law bug only blanks the bars.
- `vnav_enabled` is now a view of the vertical mode, not an independent flag; selecting ALT or VS
  disarms VNAV, selecting VNAV (or the legacy `/api/nav/vnav`) re-arms it.
