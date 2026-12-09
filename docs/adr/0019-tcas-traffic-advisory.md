# ADR-0019 · TCAS-style traffic advisory (TA-only)

**Status:** Accepted · **Date:** 2026-07-01
**Builds on:** ADR-0007 (ADS-B display-only), ADR-0018 (shared annunciator + aural),
ADR-0004 (web off the data path).

## Context

ADS-B traffic already renders on the map (ADR-0007) — but as plain chevrons with a
single co-altitude colour, no threat model and no alerting. The original FMS had a
`traffic_advisory`/TCAS layer that flagged close traffic. We want the same here:
standard TCAS symbology plus an actual **Traffic Advisory** with a voice callout,
reusing the `alerts.js` annunciator built in ADR-0018.

Two things had to be settled:

1. **How far to take the alerting.** A full TCAS II issues **Resolution Advisories**
   (RAs) — "CLIMB/DESCEND" escape guidance — which require coordinated
   transponder interrogation and are acted on by the crew/autopilot.
2. **What logic to use.** Ad-hoc range/altitude gates (as the FMS used) are easy
   but not standard.

## Decision

**Escalate the ADS-B layer to standard TCAS symbology with a tau-based Traffic
Advisory — TA-only. This app never issues a Resolution Advisory.**

- **TA-only (no RA).** The unit has **no transponder coordination and no control
  authority**; issuing escape guidance would be dishonest and unsafe. So there is
  **no red RA square and no CLIMB/DESCEND** — only Traffic Advisories. This is the
  honest scope for an ADS-B traffic display and keeps faith with the honesty rule
  (ADR-0009).
- **Symbology follows TCAS II** (`traffic.js`): a **hollow cyan diamond** for other
  traffic, a **filled cyan diamond** for proximate traffic (within ~6 NM and
  ±1200 ft), and a **filled amber circle** for a TA. A short vector shows the ADS-B
  ground track; the data block gives relative altitude (hundreds of feet vs the
  ownship GPS altitude) and a climb/descend arrow above 500 fpm.
- **TA logic follows the FAA "Introduction to TCAS II v7.1" sensitivity levels:** a
  **tau** (time-to-CPA) test with a **DMOD** range floor and a **ZTHR** altitude
  threshold, selected by own altitude (TA tau 20–48 s, DMOD 0.30–1.30 NM, ZTHR
  850/1200 ft). Horizontal closure rate is computed analytically from the two ADS-B
  velocity vectors; vertical closure from the reported vertical rates. A TA needs
  both the horizontal and the vertical test to trip.
- **Alerting reuses `alerts.js`.** A TA sets the shared annunciator to amber
  **"TRAFFIC"** and plays **"TRAFFIC, TRAFFIC"** once (`audio/traffic.wav`). Traffic
  never rises to the red/warning level — there is deliberately no `traffic:warning`
  clip. A co-incident terrain warning takes priority (terrain outranks traffic in
  the annunciator).
- **Off the data path.** Purely client-side, computed from the existing `/ws`
  `adsb` + `status` blocks. No backend change, **no new `EVT_*` codes, no config
  keys**. An ADS-B/compute fault can only affect the traffic symbols.

## Alternatives considered

- **Full TCAS II with RAs.** Out of scope and dishonest without transponder
  coordination/authority. Rejected — TA-only.
- **Keep the FMS's simple range/altitude gate.** Simple but non-standard and prone
  to nuisance alerts on non-converging traffic. Rejected in favour of the tau +
  DMOD + ZTHR model.
- **Server-side (pure-Python, unit-tested) classification.** Reasonable, but the
  traffic rendering is already client-side and this keeps the whole feature off the
  backend. Deferred; the thresholds live as documented JS constants citing this ADR.

## Consequences

- Recognisable TCAS symbology + a standards-based TA with a voice callout, entirely
  additive and off the data path. `audio/traffic.wav` is the only new asset.
- **Advisory-grade only:** single-GPS ownship state, ADS-B-only traffic (non-ADS-B
  aircraft are invisible), own vertical rate assumed level (the ZTHR test still
  catches co-altitude threats). Not a certified TCAS. Stated in the UI docs.
