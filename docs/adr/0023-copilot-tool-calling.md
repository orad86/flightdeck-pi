# ADR-0023 · Copilot tool-calling: one JSON action over the shared command path

**Status:** Superseded by [ADR-0035](0035-copilot-not-in-public-release.md) (feature removed) · **Date:** 2026-07-02
**Builds on:** ADR-0022 (the on-device copilot), ADR-0010 / ADR-0011 (one command path +
trust model shared by humans and agents).

## Context

Given the on-device model (ADR-0022), we need a way for it to *act* — build a flight plan,
read status — that is reliable on a small local model and that can never drift from what the
human UI does. Two known pitfalls: small models' **native** tool-calling (function-call
tokens) is unreliable, and any agent-only command path risks diverging from the REST surface.

## Decision

1. **A single-JSON action protocol.** Each turn the model returns exactly one JSON object:
   `{"tool": "<name>", "args": {...}}` to call a tool, or `{"final": "<message>"}` to answer.
   Parsing is lenient — plain (non-JSON) prose is treated as a final answer — so a chatty
   model still works. JSON-object response mode is requested from the server; GBNF/`json_schema`
   constrained decoding is the hardening path.

2. **The tool catalog is thin wrappers over the existing command path.** Handlers call the
   *same* helpers the REST flight-plan router uses (`resolve_point(s)`, `FlightPlan`,
   `AppState` mutators, `write_flightplan`, `navdb.search`) — there is **no second command
   path**, so copilot behaviour and the human UI can never diverge (ADR-0010/0011), and the
   catalog structurally contains **no** data-path tool (ADR-0004). First tools: `get_status`,
   `search_navdb`, `build_flightplan`, `direct_to`, `clear_flightplan`.

3. **Errors are data, fed back for self-correction.** A handler returns `{"error": <message>}`
   (never raises) — including the resolver's actionable 422 text (e.g. `unknown waypoint
   ident: 'XXX'`) — appended as the next observation, so the model can fix a bad ident (search,
   then retry) rather than failing the turn.

4. **The loop is bounded.** `max_turns` caps tool calls; combined with ADR-0022's single-flight
   lock and per-call timeout, worst-case work is bounded and one turn runs at a time.

5. **Safety.** Read tools run freely; act tools reuse the existing validation/guards (bounds,
   safe-name, the 409 that already blocks recording outside Live). A recording-stop / mode-away
   **confirmation** guard is added when those act tools are (a later slice); this PR's catalog
   is flight-plan + status only.

## Consequences

- Reliable on a small model (constrained JSON + a flat, five-tool catalog) and fully
  deterministic under a stub (each turn's reply is scripted), so it is unit-testable offline.
- One command path: a route the copilot builds is identical to one the UI builds, and both
  persist the same way (a reboot keeps navigating).
- The trace of `{tool, args, result}` is returned to the caller, so the UI/tests can show
  exactly what the copilot did.

## Alternatives considered

- **Native OpenAI-style `tools`/function-calling.** Unreliable on small local models (missed
  or malformed calls). Rejected in favour of a constrained single-JSON action + prompt; native
  calling can be revisited if a model proves reliable.
- **A separate agent command path / bespoke endpoints.** Would risk drift from the human UI and
  duplicate validation. Rejected — reuse the one shared path (ADR-0010/0011).
