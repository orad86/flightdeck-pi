# ADR-0009 · Split the graphical attitude into a dedicated PFD tab (EADI + EHSI)

**Status:** Accepted · **Date:** 2026-06-29
**Builds on:** ADR-0004 (web is read-only, off the data path), ADR-0007 (the IMU
is display-only), ADR-0008 (GPS-aided fusion + the FUSED/DEGRADED/UNAIDED honesty
pill).

## Context

The Status tab mixed two kinds of presentation: textual/tabular sensor data
(GPS, ADS-B, recording) and one graphical instrument — the Canvas artificial
horizon embedded in the IMU box. As the IMU display grew (GPS-aided fusion, track
/ magnetic heading / vertical speed), a single horizon tile was no longer enough
to present attitude *and* navigation, and it sat awkwardly among the data tables.

We want the Status tab to be purely tables / functional text, and a separate,
purpose-built **Primary Flight Display** for the graphical instruments, laid out
like a real glass cockpit: an **EADI** (attitude director) above an **EHSI**
(horizontal situation indicator).

A constraint runs through ADR-0007/0008: the system must never present
**synthetic or misleading** flight data. We have IMU attitude and GPS motion, but
**no air data** (no pitot/static) and **no navigation guidance source** (no
ILS/LPV, no active-leg cross-track plumbed into the display).

## Decision

1. **New PFD tab** (`pfd-tab.js`, `window.PfdTab`) following the existing tab
   lifecycle (`init/onShow/onHide/onTelemetry`). It owns two Canvas instruments
   and draws **only from live telemetry** — when `t.imu` is null it blanks to
   "NO IMU" (no mock), exactly like the old horizon.

2. **Tab is shown only while the IMU is connected** (mirrors the per-sensor
   Status boxes). If the IMU drops while the PFD is the active tab, the UI falls
   back to the Status tab so the operator is never stranded.

3. **EADI** = attitude ball (GPS-aided fused roll/pitch) + GPS **ground-speed**
   tape + GPS **altitude** tape + a **VSI bar** + the fusion honesty pill. Speed
   and altitude are labelled **GS** / **GPS ALT** so they are never mistaken for
   airspeed or barometric altitude.

4. **EHSI** = heading-up compass rose + live GPS-**track** bug + pilot-set
   **heading** and **course** bugs (the −/+ steppers; values persist in
   `localStorage`). The bugs are pilot references, not derived data.

5. **No deviation needles yet.** The lateral CDI and glideslope show *deviation*,
   which requires a real navigation target. Until such a source exists, they are
   **omitted** rather than driven by synthetic values. They are additive later.

6. **Corrected attitude sense.** Moving the horizon into the PFD also fixed a
   latent sign inversion in the old rendering: nose-up now lowers the horizon
   (more sky) and bank tilts it the correct way.

7. **Status tab keeps the IMU box as text** — the same six values plus the fusion
   pill, as a readout table.

This stays within ADR-0004: the PFD is pure presentation over `AppState.snapshot()`
telemetry and cannot affect logging or broadcast.

## Consequences

- The graphical attitude is now a first-class flight display, and Status is clean
  tables/text.
- Honest by construction: GPS-derived labels, fusion pill carried onto the EADI,
  and deviation needles withheld until there is real guidance to show.
- A future ADR can add the CDI/glideslope once a navigation source (e.g. the Map
  tab's active route) is wired into the display.
- The single WebSocket push now also paces the PFD/Map animation; `web.refresh_hz`
  was raised 4 → 10 Hz for smoothness (still a small payload, still off the data
  path).
