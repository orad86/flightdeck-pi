# ADR-0027 · Online ops-agent consult: escalate deep questions to the cloud

**Status:** Superseded by [ADR-0035](0035-copilot-not-in-public-release.md) (feature removed) · **Date:** 2026-07-05
**Builds on:** ADR-0022 (on-device copilot), ADR-0023 (the tool catalog), ADR-0026 (the offline
aero sidecar), ADR-0004 (web off the data path).

## Context

Some questions the field stack simply can't answer offline: live weather / METAR / TAF, NOTAMs,
full dispatch briefings, multi-criteria diversion analysis. An online
OpsAgent-style service (a cloud aviation assistant exposing a `POST /api/gpt` endpoint) can answer
them. We want the copilot to consult it
for those deep questions — while staying honest about the field reality that the Pi is usually
offline.

## Decision

**Add one online tool, `consult_ops_agent`, that POSTs a query to the cloud agent over stdlib HTTP
and hands back its answer — degrading cleanly to "offline" when there's no link. Off by default
(`ops_agent.enabled`); zero new deps.**

1. **`OpsAgentClient.consult(query)`** (`copilot/ops_agent.py`): stdlib `urllib` `POST
   {base_url}/api/gpt` (no default URL) with an `x-api-key` header and a
   bounded timeout, returning `{"answer": result}`. Every failure mode — no base URL, no
   connectivity, a non-2xx status, a malformed body — returns `{"error": "ops agent offline"}` (or a
   specific error), never raises. The `consult_ops_agent` tool wraps it in the ADR-0023 contract.

2. **Online-only, graceful fallback.** In the field the Pi is offline, so a consult returns "offline"
   and the copilot falls back to its **local, offline brains** — the navdb and the ai-aero-tools
   sidecar (ADR-0026). The result is a **layered brain**: local reflexes + offline aviation tools
   always available; the cloud agent as a deeper consultant only when connected.

3. **The key stays out of committed config.** `ops_agent.api_key` is set via `OPS_AGENT_API_KEY`
   (env / a git-ignored `.env`, per `.env.example`), with `OPS_AGENT_ENABLED` / `OPS_AGENT_BASE_URL`
   overrides — mirroring the copilot's own key handling (ADR-0022).

4. **Off the data path (ADR-0004).** It's a web-layer tool on the shared command path; a slow or
   unreachable cloud can't affect logging or broadcast, and the timeout bounds the wait.

## Consequences

- The copilot can pull live weather / NOTAMs / briefings / diversions when there's a link, and says
  so plainly when there isn't — no pretending, no hang.
- No new Python dependency (stdlib HTTP); the online/offline split is explicit — this ADR owns the
  *online* tools, ADR-0026 owns the *offline* ones.
- Testable without network by stubbing `urllib`: the result path, offline, HTTP error, and missing
  result are all covered.

## Alternatives considered

- **Use the ops agent's streaming `/api/gpt/stream` (SSE).** Nicer for a chat UI, but the copilot's
  tool contract is one request→one result; the non-streaming endpoint fits and is simpler. Revisit if
  we surface streamed consults in the UI.
- **Let the heartbeat auto-consult the ops agent on a serious event.** More proactive but spends
  cloud calls without the operator asking, and assumes connectivity the field rarely has. Deferred —
  the consult is operator/agent-initiated for now.
- **Run the ops agent locally on the Pi.** It's cloud-dependent (Bedrock/DynamoDB/Polly) and can't run
  offline; the offline role is filled by the local model + the aero sidecar instead.
