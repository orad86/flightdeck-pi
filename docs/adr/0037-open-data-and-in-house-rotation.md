# ADR-0037 · Openly licensed bundled data and in-house map rotation

**Status:** Accepted · **Date:** 2026-12-08
**Amends:** ADR-0010 and ADR-0013 (source of the navigation database), ADR-0018
(source of the terrain model).

## Context

Before the open-source release (MIT), a licence review of everything the repo ships found:

- **leaflet-rotate** (track-up) is GPL-3.0. Shipping it would make the web UI GPL.
- The **basemap tiles** are CARTO/OpenStreetMap raster tiles, whose terms limit bulk
  downloading and redistribution.
- The **navigation database** came from KML exports of unclear origin and licence.
- The **terrain model** was built from SRTM tiles kept in a private predecessor project.
  SRTM is public domain, but the repo didn't say so.
- The **alert WAVs** were made with macOS `say`, whose voices may not be redistributed.
- `scripts/fetch-tiles.sh` sent a fake `Referer` to a tile server.

## Decision

Replace what clearly can't be shipped, keep the rest, and record each bundled file's source
and licence in `DATA-SOURCES.md`, including where the licence is not recorded.

1. **Track-up rotation is done in-house** (`static/map-rotate.js`, a small
   module, no plugin). The map container is grown to a square the size of the visible area's
   diagonal, centred on it, and turned with a CSS `transform: rotate()`. The Leaflet
   controls move to an upright host outside it. Mouse and touch positions are rotated back
   before Leaflet sees them, so clicks and zoom land correctly. Labels are turned upright
   through a `--map-bearing` CSS variable. Panning by drag is turned off while the map is
   turned (the map is usually following the ownship then).
2. **Basemap: the CARTO raster tiles stay (ADR-0003), but are no longer committed.** A
   Natural Earth vector basemap was tried and rejected: it lacks the detail pilots expect.
   Since CARTO's terms don't allow re-sharing its tiles, `web/static/tiles/` is gitignored
   and each device fetches its own at setup with `fetch-tiles.sh`. That script no longer
   sends a fake `Referer`, requires a contact (`TILE_CONTACT`) in its User-Agent, and warns
   about the provider's terms.
3. **Navigation database: kept as is** (built from the regional KML exports). Its licence
   is not recorded; `DATA-SOURCES.md` says so.
4. **Terrain: the existing SRTM-based file stays** (NASA, public domain; 3 arc-seconds over
   34–37°E, 29–34°N). It is now credited, and `build-terrain.sh` documents SRTM or NASADEM
   as its input.
5. **Alert audio: kept as is** (macOS `say`). Its licence is not recorded;
   `DATA-SOURCES.md` says so.
6. The **bundled routes** stay, labelled "illustrative, not AIP" in the UI and in
   `routes/README.md`.
7. "EGPWS" (a Honeywell product name) becomes "TAWS-style" in the UI and docs.

`DATA-SOURCES.md` lists every bundled data file with its source and licence.

## Consequences

- The code can be MIT-licensed; third-party code keeps its own permissive licence
  (`THIRD_PARTY_NOTICES.md`). The navigation database and alert audio have no recorded
  licence.
- A fresh clone shows a blank map background until `fetch-tiles.sh` has run; setup needs
  internet once. Everything else on the Map pane works without tiles.
- Track-up keeps labels upright but disables panning by drag; north-up is unchanged.
  Traffic symbols now turn with the map, so their track vectors are correct in track-up
  (with leaflet-rotate they were held upright and pointed the wrong way).
- Terrain covers only Israel and its surroundings. Users build their own region with
  `scripts/build-terrain.sh`.
