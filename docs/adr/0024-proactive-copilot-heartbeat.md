# ADR-0024 · Proactive copilot heartbeat: two-tier candidate→triage advisories

**Status:** Superseded by [ADR-0035](0035-copilot-not-in-public-release.md) (feature removed) · **Date:** 2026-07-05
**Builds on:** ADR-0022 (the on-device copilot), ADR-0023 (tool-calling over the shared
command path), ADR-0021 (the flight-log detector's candidate→triage pattern), ADR-0019
(TCAS TA-only traffic), ADR-0009 (honesty), ADR-0004 (web off the data path).

## Context

The copilot as first shipped (ADR-0022/0023) only acted when asked — a chat/route-builder.
The operator wants a copilot that is *involved in the flight*: it should look outside, comment,
and warn on its own, safety-first, on a **heartbeat**. Two constraints shape the design: the
local model is small and slow (a call costs seconds on the Pi), and nothing the copilot does may
ever affect logging or broadcast (ADR-0004).

The codebase already has the right pattern. The flight-log `AnomalyDetector` (ADR-0021) emits
deterministic *candidates* and its docstring notes "the LLM later triages whether it was
actually unusual." We extend that split to the whole copilot.

## Decision

**A two-tier heartbeat, gated off by default (`copilot.heartbeat_enabled`).**

1. **Tier 1 — a deterministic `SituationMonitor`** (`copilot/monitor.py`) runs every
   `heartbeat_interval_s` (~1 s, microseconds of work) reading only `AppState.snapshot()`. It
   emits **edge-triggered** `Trigger` candidates — `TRAFFIC` (a *new* TCAS TA, keyed per
   intruder so a persisting conflict doesn't flood), `XTK_DEVIATION` / `VNAV_DEVIATION`,
   `GPS_DEGRADED` (fusion downgrade / fix loss / weak PDOP+sats), `LOGGING_HEALTH` (recording
   stopped / disk low / drops climbing), and a throttled `PHASE_CHANGE` situational remark —
   using the same `_fire` rising-edge helper as `AnomalyDetector`.

2. **Tier 2 — one bounded model call** (`HeartbeatController.consider`) runs **only when Tier 1
   fires**. It triages the facts into at most one short, priority-tagged advisory (INFO /
   CAUTION / WARNING) or the **silent sentinel** `{"silent": true}` (suppressed). This keeps the
   expensive call off the per-second path.

3. **Balanced by construction.** Safety triggers are always allowed; INFO situational remarks are
   throttled by `situational_cadence_s`. Edge-triggering prevents floods.

4. **Advise + auto-annotate only — autonomy capped in code.** The controller can push a text
   advisory to an in-memory `AdvisoryBuffer` and call `FlightLogSession.mark`; it has **no
   reference** to the flight-plan / mode / recording mutators, so it cannot fly the aircraft.
   Traffic stays **TA-only** (ADR-0019/0009): advise that traffic is a factor, never a "climb/
   descend" resolution.

5. **Delivery is a poll, not a socket.** `GET /api/copilot/advisories?since=N` returns new
   advisories; the Copilot pane polls it like the flight-log timeline and renders priority-tagged
   messages (and, with voice, speaks them — ADR-0025).

6. **Chat always wins; the loop is bounded.** One `asyncio.Lock` is shared by the chat/voice
   endpoints and the heartbeat task. The heartbeat **skips** a cycle when the lock is held (never
   blocks a turn). Each model call is offloaded via `asyncio.to_thread`, bounded by
   `asyncio.wait_for(heartbeat_timeout_s)`, and wrapped in `contextlib.suppress(Exception)`.

## Consequences

- The copilot is proactive without a per-second model cost: Tier 1 is nearly free, Tier 2 runs
  only on an event. Worst case is one serialised inference per cycle, shared with chat.
- A copilot/model failure blanks advisories and nothing more (ADR-0004): the loop suppresses
  exceptions, reads only the snapshot, and uses only the existing thread-safe command path.
- Fully testable offline with a stub model (scripted advisories) and a seeded snapshot; the live
  loop is covered end-to-end by a seeded-traffic advisory.

## Alternatives considered

- **Call the model every tick.** Infeasible on the Pi and needlessly chatty. Rejected for the
  candidate→triage split.
- **Push advisories over the status `/ws`.** Lower latency but couples the copilot to the status
  serializer; a poll matches the existing timeline pattern and keeps the copilot self-contained.
  (May revisit for time-critical traffic.)
- **Let the heartbeat act (auto-divert, auto-mode).** Rejected on the honesty rule — the unit has
  no control authority; it advises, the pilot acts.
