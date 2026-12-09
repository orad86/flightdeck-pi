# ADR-0011 · Web trust model: single-user device, no in-app authentication

**Status:** Accepted · §1 (no CSRF protection) superseded by [ADR-0036](0036-same-origin-request-guard.md) · **Date:** 2026-06-29
**Builds on:** ADR-0004 (the web layer is read-only and off the recording data path).

## Context

A code review flagged that every state-changing web endpoint — stop recording
(`POST /api/logging`), delete a log (`DELETE /api/files/{name}`), delete charts /
overlays / flight plans, and overlay upload — is unauthenticated, while the device
hosts its own WiFi access point. On a shared/public network that would be a
serious exposure: any client on the AP could erase recordings or stop logging.

The deployed reality is narrower. This is a **single-user field appliance**: one
operator, the operator's own device, the operator's own access point. There is no
multi-tenant access and no untrusted client on the subnet. The REST surface is also
deliberately shared by the human UI **and** AI agents (ADR-0010), so any auth
scheme would have to be carried by both.

## Decision

1. **No in-app authentication, authorization, or CSRF protection.** For the
   single-user trust model, the access-point boundary *is* the security boundary.
   Adding tokens/sessions would add friction (and a second code path for agents)
   without changing the actual threat surface.
2. **The network is the control.** Operators who need to harden a deployment do so
   at the AP layer — enable WPA2 on the hotspot (already provisioned by
   `scripts/setup-hotspot.sh`) and keep the device off shared networks. This is an
   operational control, documented, not an application feature.
3. **Recording integrity is still defended in depth regardless of auth.** Even
   without a malicious client, an *accidental* over-large or runaway upload could
   fill the logging volume and stop recording — so the overlay upload is byte-capped
   and refuses to write when free space is below a reserved floor, and all
   client-supplied collections (route points, map objects) are length-bounded.
   These protections hold independent of the trust model.

## Consequences

- The web layer stays simple and the agent + human command path stays unified.
- If the product ever moves to a shared-network or multi-user deployment, this ADR
  must be superseded by one that adds authentication on the mutating endpoints
  (`POST/PUT/DELETE`), and the threat model re-evaluated.
- This decision is intentional and reviewed — it is **not** an oversight. The
  defence-in-depth limits on uploads and input sizes mean "no auth" never implies
  "recording can be trivially disrupted."
