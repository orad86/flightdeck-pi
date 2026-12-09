# ADR-0007 · ADS-B traffic via HTTP-polled dump1090 (display-only)

**Status:** Accepted · **Date:** 2026-06-28
**Builds on:** ADR-0001 (threads, not asyncio), ADR-0004 (web off the data path).

## Context

The unit grows from two sensors to three: GPS (ZED-F9P), IMU (RSX-UM7), and now
**ADS-B** from an RTL-SDR dongle (RTL2832U) running `dump1090`. The Status tab
should show a per-sensor box (shown only while that sensor is connected) and the
Map should plot surrounding traffic TCAS-style alongside the ownship GPS fix.

Two questions had to be settled:

1. **How to ingest ADS-B.** dump1090 exposes a raw Beast stream (:30005), an
   SBS-1 BaseStation CSV stream (:30003), and a periodically-written
   `aircraft.json` snapshot (dump1090-fa / readsb). Decoding Beast or assembling
   aircraft state from SBS rows is real work; `aircraft.json` is already a
   decoded, deduplicated snapshot (lat/lon, callsign, altitude, track, speed).
2. **Where ADS-B sits relative to the recording data path.** Recording integrity
   is the project's top priority (ADR-0001): the logger must never block or drop.

## Decision

**Poll dump1090's `aircraft.json` over HTTP, and keep ADS-B strictly
display-only — off the recording data path and never logged.**

- `adsb_model.py` is a **pure** parser: `parse_aircraft_json()` turns a snapshot
  into immutable `Aircraft` records. It tolerates both dump1090-fa
  (`alt_baro`/`gs`/`track`/`baro_rate`) and mutability (`altitude`/`speed`/
  `vert_rate`) field names, drops entries without a position, and never raises.
- `adsb_reader.py` is one `StoppableThread` that polls at `adsb.poll_interval_s`
  using the **stdlib `urllib`** (no new runtime dependency; ADR keeps deps lean)
  and folds the result into `AppState.update_adsb()`. On any error it counts a
  rate-limited event and lets the state age out.
- ADS-B is **optional** (`adsb.enabled`, default false) and **never writes to a
  log queue**. A dump1090 outage, a slow poll, or malformed JSON can only blank
  the ADS-B box — it cannot affect logging or broadcast.
- The web layer derives `connection.adsb` from poll freshness (same liveness
  model now used for GPS bytes and IMU `$PCHRA`); the UI hides the ADS-B box and
  the map traffic when stale.

## Alternatives considered

- **SBS-1 (:30003) or Beast (:30005) TCP stream.** Fits the existing reader
  pattern, but requires assembling per-aircraft state (or Mode-S decoding) in the
  app. `aircraft.json` is already decoded and deduplicated; polling it is far
  simpler and robust to restarts. Rejected for the appliance.
- **Logging raw ADS-B like NMEA/PCHRA.** Considered for parity with the
  record-everything principle, but ADS-B is situational awareness, not survey
  data, and adding it to the log path raises the stakes of an SDR/dump1090 fault.
  Deferred — display-only for now; a future ADR can add optional capture.

## Consequences

- No new runtime dependency; dump1090 runs as a separate process (on the Pi or a
  networked host via `adsb.host`/`port`).
- A failure in the ADS-B path is contained: worst case the ADS-B box disappears;
  recording and broadcast are untouched.
- The ADS-B reader reuses the existing `EVT_PORT_RECONNECT` event with
  `device="adsb"` on poll failure — no new event codes.
