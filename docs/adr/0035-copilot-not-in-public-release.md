# ADR-0035 · The copilot is not part of the public release

**Status:** Accepted · **Date:** 2026-12-08
**Supersedes:** ADR-0022 (on-device copilot), ADR-0023 (tool calling), ADR-0024 (proactive
heartbeat), ADR-0025 (voice), ADR-0026 (aero-tools sidecar), ADR-0027 (ops-agent consult),
ADR-0029 (sim autopilot / AI pilot), ADR-0030 (FLTA suppression in the copilot monitor),
ADR-0032 (on-the-fly procedures), ADR-0033 (holding patterns).
**Amends:** ADR-0021 (flight-log sidecar).

## Context

The project is being prepared for an open-source release. The LLM copilot was the least mature
and the most deployment-specific part of the codebase: it depended on a locally provisioned model,
optional voice sidecars and two integrations with external services. It was also the largest attack
surface: model-chosen tool calls could change navigation, and untrusted text (callsigns, plan names,
remote answers) could reach the prompt. Several deterministic features (the procedure builder, holding
patterns, the rule-based situation monitor, the sim autopilot servo and the server-side terrain grid)
were reachable *only* through the copilot. Without it, they would be dead code.

## Decision

**Remove the copilot and every feature reachable only through it from this codebase.** No plugin
seam is kept for it; the code remains only in the project's private history.

Removed:
- `flightdeck_pi/copilot/` (agent, model client, tools, heartbeat, situation monitor, procedure
  builder, terrain model, traffic classifier, voice, sim pilot, ops-agent client, aero-tools client)
  and the `copilot` / `voice` routers, the Copilot pane and its voice script.
- The sim autopilot (`sim/autopilot.py`, the engine's servo path, `POST /api/sim/authority`,
  `POST /api/sim/target-speed`, and the `controlsAuthority` / `targetSpeedKn` telemetry fields). The
  simulator is hand-flown.
- `navigation.make_hold` / `hold_entry` (only the copilot called them).
- The server-side `terrain.grid` and `scripts/build-terrain-grid.py` (only the copilot read them).
  The browser's terrain layer and FLTA advisory keep using `terrain.tif` (ADR-0018).
- The `copilot`, `aero_tools`, `ops_agent` and `voice` config sections, the `.env` loader and
  `.env.example`.

Kept (they never needed the copilot): the PFD flight director (ADR-0028), approach selection from
the bundled route database (ADR-0013), Direct-To on activation (ADR-0034), OBS, the map's REST
waypoint store, and the deterministic flight log.

**Amendment to ADR-0021:** the `.flight.md` sidecar now holds a title and only the machine-owned
`## Timeline` section. The model-owned `## Briefing` and `## Log` sections, their markers and the
`/api/briefing` endpoints are removed. The flight log moves from the Copilot pane to a new **Log**
pane (timeline, *Mark* button, saved logs).

## Consequences

- A smaller public surface: no model-driven state changes, no outbound calls to external services, and no
  secrets in config.
- The REST API is unchanged for the human UI and any external client (ADR-0010/0011). An AI agent can
  still drive the app through the same endpoints from outside.
- Bringing procedures or holds back would mean real FPL features with their own UI, not a copilot
  restore. They are tracked as roadmap items.
