# Flight Plan & navigation

The **FPL** pane turns the datalogger into an active navigation source: build a
route from the aviation database, activate it, and the PFD needles + Map route come
alive. It follows real-FMS conventions (CDU LEGS page + Garmin GTN/G1000), rendered
in the EFB-hybrid theme. The dashboard shows it beside the PFD/Map (ADR-0017). See
**ADR-0010** for the rationale and isolation guarantees.

## The aviation database

`scripts/build-navdata.py` (standard library only) converts the raw KML under
`temp/` into committed JSON under `flightdeck_pi/web/static/navdata/`:

| file             | contents                                  | `kind`              |
|------------------|-------------------------------------------|---------------------|
| `airports.json`  | airports                                  | `airport`           |
| `navaids.json`   | basic navaids                             | `navaid`            |
| `waypoints.json` | VFR + IFR waypoints (deduped by ident)    | `vfr` / `ifr`       |

Each record has a stable shape (absent fields are `null`):
`{ ident, lat, lon, elevFt, type, freqMhz, country, kind }`. Re-run the builder when
the source changes; the generated JSON is committed so the field device needs no
build step. Provenance and schema are documented in `navdata/README.md`.

The browser loads these files to power search; the backend (`navdb.py`) indexes the
same files to resolve identifiers to coordinates.

## Using the FPL pane

- **Add** — type an identifier in the search box (airports, navaids, waypoints, and
  your own Map-tab waypoints) and pick a result, or tap a row to **insert before** it.
- **ALT (adjustable flight level)** — each row's `ALT` cell takes feet (`5000`), a
  flight level (`FL090`), with an optional `A` (at-or-above) or `B` (at-or-below)
  suffix. Blank means no VNAV on that leg.
- **Activate** — any edit is a pending draft; the active plan keeps flying
  until you press **Activate**, which activates the edited route. (This
  replaced the old MOD/EXEC/ERASE banner — same offline-edit-then-commit behaviour,
  clearer wording.) Note: *loading* a saved/bundled route (LIBRARY load, or the
  saved-plan / bundled-route **activate** paths) flies **Direct-To the first waypoint**
  from the present position — it prepends a `PPOS` anchor so you track *to* the route
  start rather than sitting on the leg between waypoints 1 and 2 (ADR-0010). Editing an
  already-active plan and pressing **Activate** (`PUT`) does not re-anchor.
- **Per-row actions** — each leg has **D→** (Direct-To that waypoint) and **✕**
  (remove). Direct-To flies from the present position straight to the chosen waypoint.
- **Table columns** — **Waypoint · DTK · DIS · ALT** (leg desired track, distance, and the
  adjustable altitude). The **active leg's DIS** counts down live to the waypoint.
- **APPR ▾ (approach — destination only)** — only the **destination** airport row carries
  an `APPR ▾` control (never a departure airport) listing that airport's bundled
  approaches (ADR-0013). Selecting one **replaces** the destination-airport waypoint with
  the procedure's fixes (IAF … runway threshold); picking another swaps them. Deleting the
  approach fixes (individually or *remove approach*) **restores** the original destination
  airport. On **Activate** the route flies in **approach mode** (ILS-grade
  localizer + glideslope, below).
- **NRST** — nearest airports / navaids / waypoints to the present position.
- **LIBRARY** — the single persistence surface: **save** the current plan, **load** a
  bundled route or a saved plan, and **import/export** route files (`.json`) — all from
  one panel (no separate SAVE / LOAD / IMPORT / EXPORT keys). One format serves the
  bundled database, the library, and import/export (see *Route files*).
- **CLEAR** — remove all navigation.
- **Per-leg VNAV rate** — each **altitude-change** row carries an inline rate selector:
  a **descent glidepath** angle (default 3°, range 2.5–4°) on a descent, or a **climb
  rate** (default 750 fpm, range 200–3000) on a climb. Blank uses the default. It applies
  to the leg *into* that waypoint and drives that leg's glidepath, VNAV needle, and
  TOC/TOD marker. A descent holds level until the computed top-of-descent, then follows
  the angle down to the constraint; a climb paces at the rate (via ground speed).
- **T/C · T/D markers** — read-only **top-of-climb / top-of-descent** rows are interleaved
  in the table, surfaced from the same VNAV geometry the PFD flies (never editable).

All pop-overs (NRST / LIBRARY / approach) are **dismissible** — a ✕, the Escape key, an
outside click, or re-pressing the key that opened them all close the panel.

While a route is active it stays editable; auto-sequencing advances the active leg as
each waypoint is passed.

## What drives the needles

The backend pushes a `nav` block on the `/ws` status feed (null when no route is
active). The PFD reads it: the EHSI course pointer slews to the desired track and
shows the lateral **CDI** (auto-scaled ±2.0/1.0/0.3 nm by phase) and **TO/FROM**; the
**EADI** also carries the **VNAV** vertical-deviation diamond (drawn in the active
guidance-mode colour — magenta FMS / green OBS — with a white outline for visibility;
the bar alone conveys the deviation, so there is no numeric readout) when the active
legs carry altitude constraints — in approach mode it becomes the angular ILS
**glideslope** ("GS"). The bar shows while **VNAV** is the
active vertical mode on the mode panel (below). VNAV honours the constraint
qualifier: `at` flags any deviation, while `above` (a floor) and `below` (a ceiling)
read centred while the altitude satisfies them. The Map pane draws the route (magenta,
active leg highlighted). Needles appear only with a live nav source — never synthetic
(ADR-0009 honesty, ADR-0010).

The PFD carries a **NAV | FMS** selector (whenever a plan is active; ADR-0017). **FMS**
is the flight-plan needles above — magenta, the course bug slaved to the active leg.
**NAV** engages VOR-style **OBS** to the active waypoint (seeding the radial with the
current desired track so the green needle starts aligned): the same needle turns
**green** and tracks the dialed radial (the course bug, whose steppers are now live)
instead of a flight-plan leg, with **angular** CDI scaling (full-scale =
`distance * tan(angle)`, VOR ±10° by default — `nav.*_fullscale_deg` in config).
Switching back to **FMS** resumes the route. The `nav` block carries `mode`
(`normal`/`obs`) and `obsCourseDeg` so the UI recolours rather than forking (ADR-0012).

In **approach** mode (ADR-0013) the lateral CDI uses the angular **localizer** scale
(ILS ±5° by default) and the EADI VNAV needle becomes an angular **glideslope** ("GS",
±0.7°, from `nav.vnavScaleFt`), both referenced to the runway threshold so they tighten
on final; the map draws the approach in **cyan**. Phase is forced `APPR` and legs
auto-sequence.

## Flight director & PFD controls (ADR-0028)

The PFD is **display/advisory only** — it draws command bars the pilot hand-flies and never
controls the aircraft. Controls are round **knobs** overlaid on the instruments: **ALT** (ALT SEL)
and **VS** on the EADI, **HDG** and **CRS** on the EHSI (tap = one step, press-and-hold accelerates).

A **mode-control panel** under the EHSI carries the flight-director modes:

- **Lateral** (one of): **HDG** steers the heading bug; **NAV** flies the green OBS radial; **FMS**
  flies the magenta flight-plan course. Deselecting all ⇒ **wings level**. (NAV/FMS need an active
  route; NAV/FMS also switch the needle source via `flightplan/obs` / `flightplan/resume`.)
- **Vertical** (one of): **ALT** holds the *present* altitude (altitude hold, captured on
  engagement); **VS** flies the selected vertical speed (the VS knob) and **arms ALT** — the ALT SEL
  preselect is its **stop guard**, so VS levels off on it and hands off VS→ALT (holding that
  altitude); **VNAV** flies the vertical path (and shows the glideslope bar). The armed sub-mode
  ("ALT" under VS) is annunciated small in the FMA.
- **FD** is the master. When engaged, the EADI draws a single-cue magenta **V-bar** the pilot flies
  the orange boresight into, and the **FMA** strip on top annunciates the active lateral/vertical
  modes in green. When off, the V-bar is hidden.

The command law is pure (`flight_director.py` → `compute_fd`, unit-tested) and serialised as an `fd`
block on `/ws`. All FD state (`fd_on`, lateral/vertical mode, the VS reference) is
server-authoritative in `AppState`, so the human UI, a second browser, and any API client stay in
sync. `vnav_enabled` is derived from the vertical mode.

## Route files

Routes and approaches share one **general JSON route document** — the format used by
the bundled database, the saved-plan library, and import/export (ADR-0013):

```json
{ "schemaVersion": 1, "name": "LLBG ILS 08", "type": "approach",
  "airport": "LLBG", "runway": "08",
  "points": [ { "ident": "AF1", "lat": 31.9928, "lon": 34.7303, "altFt": 2400 },
              { "ident": "RW08", "lat": 32.0136, "lon": 34.8652, "altFt": 97 } ] }
```

`type` is `"route"` (standard) or `"approach"` (adds ILS guidance). A point may give
full `lat`/`lon` (a custom waypoint) or just `ident` (resolved from the navdata), an
optional `altFt`/`altType` constraint, and an optional `vnavRate` (per-leg VNAV
override for the leg into it — descent angle in ° or climb rate in fpm).
The maintainable database is one file per route under
`flightdeck_pi/web/static/routes/`; edit those JSON files directly, or author a
route in the UI and **EXPORT** it. The bundled approaches were converted once from the
old `temp/*.kml` by `scripts/kml-to-route.py` (re-run it to regenerate).

## AI-agent / API access

The Flight Plan tab and an AI agent use the **same** REST surface — there is one
command path, so agent behaviour can never drift from the UI. All of it is the
web-layer command path, isolated from the recording data path (ADR-0004): activating
a route can never affect logging or broadcast. FastAPI documents it live at `/docs`.

| method & path                              | purpose                                   |
|--------------------------------------------|-------------------------------------------|
| `GET /api/navdb?q=&kind=&limit=`           | identifier search                         |
| `GET /api/flightplan`                      | the active plan                           |
| `PUT /api/flightplan`                      | replace + activate; `{approach}` → appr mode |
| `POST /api/flightplan/direct-to`           | Direct-To `{ident}` (needs a fix → 409)   |
| `POST /api/flightplan/obs`                 | OBS radial `{ident?, course}`; no ident → active waypoint |
| `POST /api/flightplan/resume`              | leave OBS (NAV→FMS), restore the route (409 if none) |
| `GET/POST /api/nav/vprofile`               | VNAV standards `{descentAngleDeg, climbRateFpm}` (422 out of range) |
| `GET /api/nav/selects`                     | the mode-control selects (ALT SEL / HDG / CRS bugs, VNAV, FD modes, VS) |
| `POST /api/nav/selected-altitude` · `/heading-bug` · `/course-bug` | set the ALT SEL / heading / course bugs |
| `POST /api/nav/fd`                         | arm/disarm the flight-director master `{on}` (ADR-0028) |
| `POST /api/nav/lateral-mode`               | FD lateral mode `{mode: hdg\|nav\|fms\|null}` (null ⇒ wings level) |
| `POST /api/nav/vertical-mode`              | FD vertical mode `{mode: alt\|vs\|vnav}` |
| `POST /api/nav/selected-vs`                | the VS knob `{vsFpm}` — the FD's VS-mode reference |
| `POST /api/flightplan/load-route`          | load a bundled route/approach `{id}` (→ Direct-To the first waypoint) |
| `POST /api/flightplan/approach`            | splice a bundled approach onto the route in place of the destination `{airport, id?, runway?}` → approach mode (ADR-0013) |
| `DELETE /api/flightplan`                   | clear all navigation                      |
| `GET /api/routes` · `GET /api/routes/{id}` | list / fetch the bundled route database   |
| `GET /api/flightplans`                     | list saved plans (with `type`)            |
| `GET/PUT/DELETE /api/flightplans/{name}`   | fetch / save / delete a named plan        |
| `POST /api/flightplans/{name}/activate`    | load a saved plan + activate (load + EXEC; → Direct-To the first waypoint) |
| `POST /api/flightplans/{name}/import`      | import a route document into the library  |
| `GET /api/flightplans/{name}/export`       | export a saved plan as a route document   |

Loading/activating a route (the `load-route` and saved-plan `activate` paths) engages a
**Direct-To the first waypoint** from the present position when a fix is available (a `PPOS`
anchor leads the plan, `directTo: true`), so the aircraft tracks *to* the route start; with no fix yet it activates as a plain route (ADR-0010).

Points may be posted as **bare identifiers** — the backend resolves coordinates from
the navdata; an unknown identifier returns **HTTP 422** naming the offender.
`targetAltFt` and `altType` (`at` / `above` / `below`) set the per-waypoint flight
level.

**Validation / limits (HTTP 422 unless noted).** A plan accepts at most 1000 points;
`lat`/`lon` must be finite and in range (`-90..90` / `-180..180`); `activeLeg` must be
within the leg count (no silent clamp); a plan name that sanitises to empty (only
special characters) is rejected. Overlay uploads are byte-capped (**413**) and refused
when free disk space is below a reserved floor (**507**), so an upload can never fill
the logging volume.

Typical agent flow:

```bash
# 1. (optional) verify waypoints exist
curl 'http://<pi>:8080/api/navdb?q=BGN'

# 2. save a named plan by ident only (coordinates resolved server-side)
curl -X PUT http://<pi>:8080/api/flightplans/my-route \
  -H 'Content-Type: application/json' \
  -d '{"points":[{"ident":"LLBG","targetAltFt":1200},
                 {"ident":"BGN","targetAltFt":5000,"altType":"above"},
                 {"ident":"MZD","targetAltFt":9000}]}'

# 3. activate it (load + EXEC)
curl -X POST http://<pi>:8080/api/flightplans/my-route/activate

# 4. observe guidance — read the `nav` block from GET /api/status (or the /ws feed)
curl http://<pi>:8080/api/status | jq .nav
```

The `nav` block fields: `active`, `directTo`, `activeLeg`, `toWaypoint`,
`desiredTrackDeg`, `bearingDeg`, `distanceNm`, `crossTrackNm`, `cdiScaleNm`, `phase`
(`ENR`/`TERM`/`APPR`), `toFrom`, `vnavTargetFt`, `verticalDeviationFt`, `vnavActive`,
`eteSec`, and `route` (each leg `{ident,lat,lon,altFt,altType,kind,dtkDeg,disNm}`).
