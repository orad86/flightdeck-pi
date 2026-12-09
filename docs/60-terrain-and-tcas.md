# 60 · Terrain awareness & traffic advisory

The Map pane can overlay **terrain awareness** (TAWS-style) and **TCAS-style
traffic advisories**. Both are **advisory and display-only**: they
read the live telemetry the web UI already receives and **never touch recording
or broadcast** (ADR-0018, ADR-0004). Neither is a certified system — position and
altitude come from a single GPS and the terrain model is downsampled. Treat them
as situational awareness, not guidance.

> Modules: [`terrain.js`](../flightdeck_pi/web/static/terrain.js) (terrain layer +
> alerting), [`alerts.js`](../flightdeck_pi/web/static/alerts.js) (shared
> annunciator + aural), [`traffic.js`](../flightdeck_pi/web/static/traffic.js)
> (ADS-B traffic + TCAS traffic advisory).

## Terrain awareness (Phase 1)

Turn it on in the Map toolbar → **Basemap** flyout → **Terrain** (present
only when a DEM is bundled). Opacity and on/off persist across reloads.

### Display colours — height relative to your altitude

The layer shades the ground by terrain elevation **relative to the ownship GPS
altitude**, following the Honeywell EGPWS terrain-awareness display (TAD). It
recolours as you climb or descend.

| Terrain vs your altitude | Colour |
| --- | --- |
| more than 2000 ft **above** | red |
| 1000–2000 ft above | amber |
| −500 to +1000 ft (around you) | light amber |
| 500–1000 ft below | green |
| 1000–2000 ft below | light green |
| more than 2000 ft below | transparent (no significant terrain) |

Before the first GPS fix (no ownship altitude yet) the layer shows a muted
absolute tint so you can see the terrain is loaded.

An auxiliary **AGL** (height above terrain) readout appears on the HUD while the
layer is active: green > 1000 ft, amber > 500 ft, red below.

### Alerting — Forward-Looking Terrain Avoidance (FLTA)

The projected ground track is scanned ahead. If terrain rises to within the
required-terrain-clearance floor of the (level-projected) flight path:

- within **~30 s** → **warning**: red banner **"TERRAIN — PULL UP"** + the
  whoop-whoop aural.
- within **~60 s** → **caution**: amber banner **"CAUTION TERRAIN"** + the caution
  aural.

Banner colours follow the master-warning convention (amber caution / red,
blinking warning). Phraseology follows the accepted TAWS standard.

### Aural callouts (offline)

Callouts are pre-recorded WAVs under `web/static/audio/` so they work with no
network and no browser text-to-speech:

- `terrain.wav` — "Caution terrain, caution terrain"
- `pullup.wav` — *whoop-whoop* + "Terrain, terrain, pull up, pull up"

Browsers block audio until the first user gesture, so tap anywhere once to arm
it; the banner always shows regardless. If a clip can't play, `alerts.js` falls
back to a synthesized beep.

## Building the terrain DEM

The elevation model is bundled, built **off-device** (no GDAL on the Pi), from
**SRTM** (NASA, public domain; ADR-0037). The repo ships Israel and its
surroundings (34–37°E, 29–34°N) at 3 arc-seconds (~90 m), about 11 MB.

```sh
# SRC_DIR holds SRTM or NASADEM 1-arc-second *.tif tiles for the region.
scripts/build-terrain.sh SRC_DIR [ARC_SECONDS] [WEST SOUTH EAST NORTH]
# e.g. the bundled file:
scripts/build-terrain.sh ~/srtm 3 34 29 37 34
```

SRTM and its reprocessed successor NASADEM are free to download, for example
from NASA Earthdata or as Cloud-Optimized GeoTIFFs from the Microsoft Planetary
Computer (`nasadem` collection).

The script merges the tiles, resamples, and writes a Cloud-Optimized GeoTIFF
with overviews. **Resolution and box size are the size/detail knobs:** 3
arc-seconds over a region decodes comfortably in a browser; 1 arc-second is
sharper but about 9× larger, so keep the box small. If a COG is ever too heavy on the tablet, the
fallback is to pre-tile a hypsometric basemap under `charts/`.

## Building the aural clips

```sh
python3 scripts/build-alert-audio.py    # needs macOS `say` (or Linux espeak-ng)
```

Stdlib-only: it renders a clear **male** voice, band-limits and compresses it to a
flight-deck-speaker character, synthesizes the **whoop-whoop** siren, and writes
the WAVs. Re-run to re-voice or localise.

## Traffic advisory — TCAS (Phase 2)

ADS-B traffic ([`traffic.js`](../flightdeck_pi/web/static/traffic.js), ADR-0007)
is drawn with standard **TCAS symbology** and raises a **Traffic Advisory (TA)**
(ADR-0019). This app is **TA-only and never issues a Resolution Advisory (RA)** —
it has no transponder coordination and no control authority, so there is **no
climb/descend guidance and no red RA square**.

### Symbology

| Target | Symbol |
| --- | --- |
| other traffic | hollow cyan diamond |
| proximate (~6 NM & ±1200 ft) | filled cyan diamond |
| **traffic advisory (TA)** | **filled amber circle** (with a ring) |

A short vector shows the ADS-B ground track. The data block gives relative
altitude (hundreds of feet vs your GPS altitude, `+`/`−` above/below) and a
climb/descend arrow when the target's vertical rate exceeds 500 fpm.

### TA logic

Follows the FAA *Introduction to TCAS II v7.1* sensitivity levels: a **tau**
(time-to-closest-approach) test with a **DMOD** range floor and a **ZTHR** altitude
threshold, selected by own altitude (TA tau 20–48 s, DMOD 0.30–1.30 NM, ZTHR
850/1200 ft). Horizontal closure is computed from both ADS-B velocity vectors;
vertical closure from the reported vertical rates. Both tests must trip. A TA sets
the amber **"TRAFFIC"** banner and calls **"TRAFFIC, TRAFFIC"** once
(`audio/traffic.wav`), through the same `alerts.js` annunciator (a co-incident
terrain warning takes priority).

Limitations: ADS-B-only (non-ADS-B aircraft are invisible), single-GPS ownship,
own vertical rate assumed level. Advisory only — not a certified TCAS.

## Standards followed

- Terrain display colours: Honeywell EGPWS terrain-awareness display (TAD).
- Terrain alerting: Forward-Looking Terrain Avoidance (FLTA), TSO-C151 concept —
  caution ~60 s / warning ~30 s to a predicted conflict.
- Aural phraseology & character: TAWS/GPWS ("CAUTION TERRAIN"; "TERRAIN, TERRAIN,
  PULL UP" with the whoop-whoop siren), synthesized male voice.
- Traffic: TCAS II symbology, sensitivity-level TA logic, and the "TRAFFIC,
  TRAFFIC" TA aural — TA-only (no RA).
