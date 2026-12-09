# ADR-0003 · Offline Leaflet map with bundled tiles

**Status:** Accepted · **Date:** 2026-06-07

## Context

The UI shows a world map with a position cross. In the field the Pi is its own
WiFi access point with **no internet**, so the map cannot fetch tiles from
OpenStreetMap or any online provider at runtime.

## Decision

Use **Leaflet** with **raster tiles served locally by the Pi**. A low-zoom world
basemap (a few MB) ships with the app; optional higher-zoom regional tile packs
can be dropped in later. Leaflet renders them and we overlay a red position
cross.

- Tiles are served from the app's static directory, not the internet.
- The frontend is plain HTML/CSS/JS (no build step) so it is trivial to serve
  offline and easy to maintain.

## Alternatives considered

- **Online OSM tiles:** best-looking and simplest, but the map is blank wherever
  the Pi has no WAN — which is the normal field case. Rejected.
- **Tiny vector/canvas world outline:** always offline and tiny, but too coarse
  (coastlines only). Kept as a possible fallback, not the primary.

## Consequences

- We ship a small bundled tile set and document how to add regional packs.
- (The early UI mock that used online tiles has since been removed.)
