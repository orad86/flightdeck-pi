# Third-party notices

The project's own code is MIT-licensed (see [LICENSE](LICENSE)). It vendors the following
components, served to the browser as-is. Each keeps its own licence; the full texts sit
next to the files.

| Component | Version | Licence | Files | Licence text |
| --- | --- | --- | --- | --- |
| [Leaflet](https://leafletjs.com) | 1.9.4 | BSD-2-Clause | `flightdeck_pi/web/static/vendor/leaflet/` | `vendor/leaflet/LICENSE` |
| [georaster-layer-for-leaflet](https://github.com/GeoTIFF/georaster-layer-for-leaflet) | 4.1.2 | Apache-2.0 | `vendor/georaster/georaster-layer-for-leaflet.min.js` | `vendor/georaster/LICENSE-Apache-2.0.txt`; bundled sub-dependency notices (buffer MIT, ieee754 BSD-3-Clause, punycode MIT, regenerator-runtime MIT, and the geotiff.js / proj4 / LERC code it bundles) in `vendor/georaster/georaster-layer-for-leaflet.min.js.LICENSE.txt` and the file's inline `@license` comments |
| [georaster](https://github.com/GeoTIFF/georaster) | 1.6.0 | Apache-2.0 | `vendor/georaster/georaster.browser.bundle.min.js` | `vendor/georaster/LICENSE-Apache-2.0.txt` |
| [Saira / Saira Semi Condensed](https://github.com/Omnibus-Type/Saira) | Latin subset | SIL OFL 1.1 | `vendor/fonts/saira*.woff2` | `vendor/fonts/OFL.txt` |
| [Spline Sans Mono](https://github.com/SorkinType/SplineSansMono) | Latin subset | SIL OFL 1.1 | `vendor/fonts/spline-sans-mono.woff2` | `vendor/fonts/OFL.txt` |

Python runtime dependencies are installed by pip and not redistributed here: pyserial
(BSD-3-Clause), PyYAML (MIT), FastAPI (MIT, with Starlette BSD-3-Clause and Pydantic MIT)
and Uvicorn (BSD-3-Clause).

Optional system tools the deployment scripts install or call (not redistributed):
`dump1090-fa` / `dump1090-mutability` (GPL-2.0-or-later) and GDAL (MIT, build time only).

Bundled **data** (navigation database, terrain, approach routes, sample flight,
alert audio) is listed with its sources and licences in [DATA-SOURCES.md](DATA-SOURCES.md).
