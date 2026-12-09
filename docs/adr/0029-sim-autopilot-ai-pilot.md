# ADR-0029 · Simulator autopilot servo + AI sim-pilot (the copilot flies)

**Status:** Superseded by [ADR-0035](0035-copilot-not-in-public-release.md) (feature removed) · **Date:** 2026-07-06
**Builds on:** ADR-0015 (simulator engine), ADR-0028 (PFD flight director), ADR-0023 (copilot
tool catalog), ADR-0024 (proactive heartbeat), ADR-0014 (operating modes), ADR-0004 (web off the
data path).

## Context

Two subsystems sat one wire apart. The **simulator** (ADR-0015) flew a synthetic aircraft, but
only by hand — `SimControls` (turn rate / airspeed / vertical speed) set from the sliders and
keyboard; it had no autopilot and did not follow the flight plan. The **copilot** (ADR-0022/0023)
could already set every autopilot-style target (heading bug, selected altitude/VS, FD lateral/
vertical mode, build/activate a route, Direct-To) through the same `AppState` mutators the human
UI uses — but it had **no way to move the aircraft**. And the **flight director** (ADR-0028)
computed exactly the guidance an autopilot needs (a commanded bank + pitch) yet was, by design,
advisory-only: nothing actuated it.

We want, in **Simulator mode**, to let the copilot *fly* the aircraft — make pilot decisions and
control it like a human working a flight-management system + autopilot — without weakening the
invariant that makes the whole nav/PFD stack safe: the flight director never controls a real
aircraft, and nothing the copilot does can touch recording or broadcast (ADR-0004).

## Decision

**Add a pure autopilot servo that flies the flight-director command bars onto `SimControls`, gated
to Simulator mode + a "copilot has the controls" authority flag; let the copilot manage that
autopilot through its existing target/mode tools plus a small sim-pilot decision loop; and switch
authority with the aviation positive-exchange-of-controls phrases.**

1. **Inner loop — pure servo (`sim/autopilot.py`).** `servo_step(servo, fd, …)` is a pure function
   (no I/O, no globals; `mypy --strict`, unit-tested) that *inverts the kinematics the FD targets*:
   commanded bank → turn rate (`turn_rate = deg(g·tan(bank)/V)`, the inverse of
   `kinematics._bank_for_turn`), commanded pitch → vertical speed (`VS = gs·tan(pitch)`, the inverse
   of `flight_director._vs_to_pitch`, recovering the FD's own ALT-capture/VNAV-limited VS), and a
   target-speed → airspeed channel the FD lacks. The sim has no roll/pitch/thrust inertia, so the
   servo supplies it — it slews its own bank/VS/speed toward the targets (roll ≤6°/s, VS ≤500 fpm/s,
   speed ≤2 kn/s) so a step command rolls in smoothly instead of snapping. There is **no second
   guidance law**: `compute_fd` (and its tuning/limits) is the single source of what to fly.

2. **The servo runs only inside `SimEngine`, only in Simulator, only for the copilot.**
   `SimEngine._tick` reads `AppState.snapshot()` and, iff `controls_authority == "copilot"` **and**
   `mode == "simulator"`, builds the FD from the sim's own truth (deterministic, self-consistent)
   and folds the servo command into the controls — then writes them back via `set_controls` so a
   later hand-back holds the current attitude with **no jerk**. Otherwise the manual controls fly
   exactly as before. The engine still owns no logger queue and no broadcaster, so it *structurally*
   cannot record or broadcast; the new work is a snapshot read + pure math on the sim thread.
   `compute_fd`/`fd_payload`/the serializers are **unchanged**, so the live PFD stays advisory-only.

3. **Positive exchange of controls (`controls_authority`).** `AppState` gains
   `controls_authority: "human" | "copilot"` (and `selected_speed_kn`, the servo's speed target).
   `"copilot"` also arms `fd_on` (an autopilot follows the FD). The copilot recognizes the spoken/
   typed phrases in a normal turn and calls `assume_controls` ("you have the controls" → reads back
   *"I have the controls"*) / `release_controls` ("I have the controls" → *"you have the controls"*)
   — reusing the agentic loop rather than string-matching in Python. REST parity:
   `POST /api/sim/authority` and `/api/sim/target-speed` (both sim-gated); the sim panel annunciates
   MANUAL vs CPLT FLYING and locks the manual inputs (and `/api/sim/controls` 409s) while the
   copilot flies. Leaving Simulator (`ModeController`) forces authority back to `"human"` — a safety
   belt on top of the servo's own mode gate.

4. **Outer loop — sim-pilot decision cadence (`copilot/sim_pilot.py`).** A `SimPilotController` wraps
   a `CopilotAgent` built with a third persona, `build_sim_pilot_prompt` (fly by managing targets/
   modes; airmanship + terrain/traffic rules reused), over the existing command tools. A web-layer
   loop (`config.copilot.sim_pilot_enabled`, default off) ticks every `sim_pilot_interval_s`, gated
   on Simulator + copilot authority, spends one bounded, time-limited, exception-suppressed model
   call, and shares the copilot lock so chat/voice/heartbeat always win. We deliberately did **not**
   extend `HeartbeatController` — its advisory-only, no-mutator cap (ADR-0024) is a live-safety
   invariant and stays. Between decisions the inner servo keeps flying the last targets, so a slow or
   skipped cycle just holds the plan.

## Consequences

- The copilot can fly a whole leg in the simulator: turn onto a heading, capture a selected
  altitude, intercept and track a course, sequence waypoints, and respond to traffic/terrain — all
  through the same tools and command path the human UI uses (no second command path; ADR-0010/0011).
- **Recording integrity is untouched.** Every actuation path is triple-gated (engine only ticks in
  Simulator; `_tick` checks authority + mode; tools/endpoints/loop all sim-gate) and the sim engine
  still has no logger/broadcaster. Live flight gains no new authority; the FD stays advisory.
- Servo capture can overshoot on a large step command, bounded by the FD's own clamps — acceptable
  for a simulator. The sim thread now takes the `AppState` lock once per tick for a read.
- Off by default: the servo only engages when a user (or the copilot) takes the controls, and the
  autonomous loop only runs when `sim_pilot_enabled`. Existing behaviour is unchanged for everyone
  who doesn't opt in.

## Alternatives considered

- **A raw "stick" tool** (the copilot sets turn rate / VS / airspeed directly each decision).
  Rejected: the model would hand-fly through slow LLM turns — jittery and unrealistic — and ignore
  the flight director we already built. The servo lets the copilot *manage an autopilot*, which is
  both smoother and how a real crew flies.
- **A UI toggle for authority.** Kept as REST/buttons for parity, but the primary interface is the
  spoken exchange of controls, matching real cockpit discipline.
