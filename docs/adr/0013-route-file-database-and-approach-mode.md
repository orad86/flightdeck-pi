# ADR-0013 · Route-file database (one JSON format) + approach mode (ILS)

**Status:** Accepted (data source amended by ADR-0037) · **Date:** 2026-06-30
**Builds on:** ADR-0010 (flight-plan navigation source), ADR-0012 (OBS mode +
angular CDI scaling — this reuses `CdiTuning.ils_loc_deg`/`ils_gs_deg`).

## Context

The old field FMS shipped airport **approaches** as Google-Earth KML
(`temp/LLBG_ILS_08.kml` …) and loaded them as multi-leg "missions" for instrument
approaches. We want three things the modern stack lacked:

1. A **maintainable database** of routes/approaches — not an opaque generated blob
   and not runtime KML parsing, but one **file per route**, hand-editable and
   diffable, in a **single general format** that also serves user import/export.
2. **Approach mode** — load such a procedure and get ILS-grade guidance: an angular
   **localizer** CDI and a real **glideslope** needle driven by the per-waypoint
   altitudes the KML already encodes.
3. Load/import/export that **reuses the existing SAVE/LOAD library**, not a parallel
   store.

## Decision

1. **One general route-document format (JSON).** A route document is
   `{ schemaVersion, name, type: "route"|"approach", airport?, runway?, points:[ {ident, lat?, lon?, altFt?, altType?} ] }`.
   `type` is the only thing that distinguishes a standard route from an approach.
   A point gives full `lat`/`lon` (a custom waypoint) **or** just `ident`, resolved
   from `navdb` — so user routes can be authored from known identifiers. This one
   shape is used **everywhere**: the bundled `routes/` database, the saved-plan
   library, and file import/export. (`flightdeck_pi/routes.py` is the single
   parser/validator + bundled index, mirroring `navdb`.)

2. **The approaches are converted once, then maintained as JSON.** A build-time
   script `scripts/kml-to-route.py` (stdlib only) converts each `temp/*.kml` into
   `flightdeck_pi/web/static/routes/<stem>.json`. The KMLs remain only as
   historical source; the committed JSON files are the maintainable database (edit
   the JSON, not the KML). A test asserts every bundled file parses.

3. **Approach mode is a `FlightPlan` mode.** `make_route(points, approach=...)`
   builds a normal or approach plan. In approach mode `compute_nav` forces
   `phase="APPR"`, scales the CDI with the **angular localizer** (`ils_loc_deg`,
   default ±5°) referenced to the runway threshold, and emits an angular
   **glideslope** vertical full-scale `vnav_scale_ft = dist × tan(ils_gs_deg)`
   (default ±0.7°, floored so it stays readable on short final). The PFD's existing
   VNAV needle renders it as a **GS** needle; the map draws the approach route in
   cyan. Legs auto-sequence as normal.

4. **Load/import/export ride the existing library.** `GET /api/routes` lists the
   bundled database; `POST /api/flightplan/load-route {id}` activates one (approach
   → ILS, route → normal). Import (`POST /api/flightplans/{name}/import`) validates a
   posted route document and **saves it into the same library**; export
   (`GET /api/flightplans/{name}/export`) returns a saved plan as a route document.
   The saved-plan library is itself stored in the route-document schema (carrying
   `type`/`airport`/`runway`), so a saved approach re-activates with ILS guidance.
   The UI surfaces one shared picker behind two buttons — **LOAD** (`type:"route"`)
   and **APPROACH** (`type:"approach"`) — plus IMPORT/EXPORT.

5. **Off the data path (ADR-0001/0004), honesty preserved (ADR-0009/0010/0012).**
   Everything here is pure parsing/math + the web-layer command path. No serial
   reader, logger, or broadcaster code is touched. Guidance (localizer + glideslope)
   appears only with a real fix; needles are otherwise blank, never synthetic.

## Consequences

- The bundled `routes/` directory is the hand-maintainable database; adding an
  approach/route is dropping in a JSON file (or EXPORT-ing one from the UI).
- Approach reuses ADR-0012's angular model — no second scaling mechanism.
- A single-point OBS plan (ADR-0012) and a multi-point approach plan coexist in the
  same `FlightPlan`/`nav` telemetry; the UI recolours by `mode`.
- The canonical interchange/bundled format uses `altFt`; the saved-library on-disk
  representation keeps the web layer's `targetAltFt` field, bridged by
  `parse_route_document`/`build_document` — one format on the wire and on disk for
  the database, with a documented translation at the library boundary.

## Alternatives considered

- **One generated `approaches.json` blob.** Rejected: not hand-maintainable, and it
  couples all approaches into one file. One file per route is the database.
- **GeoJSON or GPX as the canonical format.** Rejected for the *canonical* shape:
  altitude-in-coordinate-array (GeoJSON) and verbose XML (GPX) are clumsy to
  hand-edit. JSON route documents match the existing `navdata/*.json` style; GPX/KML
  are accepted on import as conveniences (converted client-side).
- **Runtime KML parsing on the Pi.** Rejected: `temp/` is build input, not shipped;
  parsing per-load is slower and ties the field device to the raw source format.
