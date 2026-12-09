# ADR-0026 · Offline aviation tools via the ai-aero-tools MCP sidecar

**Status:** Superseded by [ADR-0035](0035-copilot-not-in-public-release.md) (feature removed) · **Date:** 2026-07-05
**Builds on:** ADR-0022 (on-device copilot — sidecar-over-a-text-protocol, zero new deps),
ADR-0023 (the tool catalog), ADR-0004 (web off the data path), ADR-0027 (the online ops agent,
which owns the *online* aviation tools).

## Context

Beyond the bundled navdb, the local copilot has no aviation knowledge — it can't compute a glide
range, find the nearest suitable field, or plan an airway route. The open-source
[`ai-aero-tools`](https://github.com/orad86/ai-aero-tools) is a TypeScript package exposing 99 aviation tools as an **MCP server**, with large
**offline** datasets (30k airports, 50k waypoints, an 11 MB airway graph) and pure calculators
(routing, glide, E6B, weight-balance). We want that offline power in the copilot without adding a
Python dependency and without letting it near the data path.

## Decision

**Bridge to ai-aero-tools by spawning its MCP server as a Node sidecar and speaking MCP
(JSON-RPC 2.0 over stdio) with only the standard library. Zero new Python deps (a system dep:
Node + the built server). Off by default (`aero_tools.enabled` + a `server_path`).**

1. **A minimal MCP stdio client** (`copilot/aero.py` `AeroToolsClient`): `subprocess` + `json` + one
   background reader thread. Lazy start + `initialize` handshake, a bounded per-call timeout, and a
   sticky-unavailable flag so a missing Node / build / crash yields `{"error": ...}` rather than
   raising. The sidecar is closed on app shutdown.

2. **A curated, offline-safe subset** exposed as copilot tools: `airport_info`, `find_waypoint`,
   `plan_route` (airway routing), `glide_range`. These are the high-value, no-connectivity tools.
   The **online** tools (weather, NOTAMs) are deliberately **not** exposed here — those belong to
   the ops-agent consult (ADR-0027), keeping the offline/online split clean.

3. **Same tool contract as ADR-0023.** Handlers forward validated args to the MCP tool and return a
   JSON-able dict; an unknown ident / bad arg comes back as `{"error": ...}` the model reads and
   retries. Only the chat agent gets these tools; the heartbeat's single-call triage (ADR-0024)
   does not.

4. **Off the data path (ADR-0004).** The sidecar is a *separate OS process*; a hang or crash can't
   take the app down or affect logging/broadcast — it only makes those tools return an error.

## Consequences

- The copilot gains real, **offline** aviation reasoning — e.g. on an integrity/engine event it can
  compute a glide range and find the nearest field with no link.
- No new Python dependency; the tool names/args are a thin, easily-extended mapping, so widening the
  curated set later is trivial.
- Testable without Node: a tiny stub MCP server (Python over stdio) drives the client, result
  parsing, the error path, and graceful-unavailable.

## Alternatives considered

- **Reimplement routing/E6B/datasets in Python.** Duplicates a large, maintained codebase and its
  AIRAC data. Rejected — bridge, don't fork.
- **Consume the tools only via the online ops agent (ADR-0027).** Leaves the offline copilot
  aviation-dumb in the field. Rejected — the offline subset is the point.
- **Import ai-aero-tools as a library.** It's TypeScript; there's no Python import. The MCP server is
  its supported cross-language interface.
- **A single generic `aero_tool(name, args)` pass-through.** Exposes all 99 tools but the small
  model can't reliably pick names/schemas; a curated, documented subset is more reliable.
