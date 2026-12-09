# Data sources

Every data file bundled with this project is listed here with its source and
licence. Each one can be rebuilt with the script named, so nothing depends on
data only the author has.

> **Demo data, not for navigation.** The bundled navigation database, routes
> and terrain cover a demo region (Israel and its neighbours). They may be
> incomplete, outdated or wrong. See [NOTICE](NOTICE).

| Data | Files | Source | Licence | Rebuild with |
| --- | --- | --- | --- | --- |
| Navigation database (airports, navaids, VFR/IFR waypoints) | `flightdeck_pi/web/static/navdata/*.json` | KML exports of the region (see `navdata/README.md`) | Not recorded | `scripts/build-navdata.py` |
| Terrain model | `flightdeck_pi/web/static/terrain/terrain.tif` | [SRTM](https://www.earthdata.nasa.gov/data/instruments/srtm) (NASA/NGA), resampled to 3 arc-seconds, 34–37°E, 29–34°N | Public domain (NASA data) | `scripts/build-terrain.sh` |
| Alert audio | `flightdeck_pi/web/static/audio/*.wav` | Synthesized with macOS `say`, processed by the script | Not recorded (Apple system voice) | `scripts/build-alert-audio.py` |
| Approach routes | `flightdeck_pi/web/static/routes/*.json` | The author's own KML drawings, converted by `scripts/kml-to-route.py`. **Illustrative, not AIP**: see `routes/README.md` | MIT (as the code) | `scripts/kml-to-route.py` |

## Notes

- **Basemap tiles are not bundled.** CARTO's terms don't allow re-sharing its
  tiles, so each device fetches its own with `scripts/fetch-tiles.sh` (map data
  © OpenStreetMap contributors, ODbL; tiles © CARTO). Follow the provider's
  terms when you do.
- **SRTM** data from NASA carries no copyright restrictions; NASA asks to be
  credited as the source. Its reprocessed successor, NASADEM, works with the same
  build script.
- Your own charts (`scripts/build-chart-tiles.sh`) are not bundled. Respect the
  licence of any chart you convert.
