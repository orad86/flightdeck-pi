# FlightDeck Pi

**A GNSS logger, NMEA-over-WiFi source and offline glass-cockpit display for the Raspberry Pi 5.**

[![CI](https://github.com/orad86/flightdeck-pi/actions/workflows/ci.yml/badge.svg)](https://github.com/orad86/flightdeck-pi/actions/workflows/ci.yml)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE)
![Python 3.11–3.13](https://img.shields.io/badge/python-3.11%E2%80%933.13-blue.svg)

![Map, PFD and flight plan side by side, driven by the built-in simulator](docs/images/dashboard.png)

> [!WARNING]
> **Not for primary navigation.** FlightDeck Pi is a situational-awareness and training
> aid, not certified avionics. Its navigation data, terrain model and alerts may be
> incomplete, outdated or wrong. Always use certified instruments and current official
> publications. See [NOTICE](NOTICE).

## What it is

A small box for the cockpit. A u-blox ZED-F9P receiver plugs into a Raspberry Pi 5, which:

- **records** the raw NMEA stream to the SD card or a USB drive, one file per session;
- **broadcasts** NMEA over TCP on port 10110, so iPad navigation apps can use the position;
- **runs its own WiFi network** and serves a web UI that works with no internet: moving map,
  primary flight display (PFD) and an FMS-style flight plan.

Optional sensors add attitude (an RSX-UM7 IMU) and ADS-B traffic (an RTL-SDR running dump1090).

**What it isn't:** certified, or a replacement for your primary instruments or EFB. The
bundled navigation data, routes and terrain cover Israel only, as a working example. Bring
your own data for other regions; see [DATA-SOURCES.md](DATA-SOURCES.md).

## Features

- **Recording you can trust.** Raw NMEA goes to disk unchanged and is flushed regularly. See
  [Reliability](#reliability).
- **NMEA over WiFi.** TCP server on `:10110` for any number of nav apps. A slow client never
  slows the others or the logger.
- **Split-pane dashboard.** Status, Map, PFD and flight plan panes side by side,
  each resizable and reorderable, all fed by one WebSocket.
- **Moving map.** Ownship with trend vector and flown track (GPX/KML/CSV export), north-up or
  track-up, waypoints and imported GPX, pre-tiled chart basemaps and GeoTIFF overlays.
- **PFD.** Attitude, GPS speed and altitude tapes, HSI with CDI and VNAV, heading, course,
  altitude and VS bugs, and an advisory flight director.
- **Flight plan.** Build a route from identifiers against an offline database. Includes
  Direct-To, OBS, ILS-style approaches, per-leg altitudes, top-of-climb and top-of-descent, and
  saved routes.
- **Traffic and terrain.** TCAS-style ADS-B symbols with relative altitude. A TAWS-style
  terrain layer with look-ahead advisories and aural callouts.
- **Simulator and playback.** Fly a synthetic aircraft, or replay a recorded log (IMU
  included), to drive the whole UI without hardware. Neither mode records or broadcasts.

## Hardware

| Part | Notes |
| --- | --- |
| Raspberry Pi 5 | Raspberry Pi OS Bookworm, 64-bit |
| u-blox ZED-F9P + active antenna | USB, NMEA output (`/dev/ttyACM*`) |
| microSD card | An A2 or "endurance" card; see the SD-wear notes in [docs/20-deployment.md](docs/20-deployment.md) |
| USB drive (optional) | Recording target; the app falls back to the SD card if it fails |
| RSX-UM7 IMU (optional) | Over an FTDI USB adapter (`/dev/ttyUSB*`), for the PFD |
| RTL-SDR + 1090 MHz antenna (optional) | ADS-B traffic through dump1090 |

## How it works

```mermaid
flowchart LR
    F9P["u-blox F9P<br/>(USB serial)"] --> SR[Serial reader]
    SR -->|raw lines| LOG["Logger<br/>(never drops)"]
    SR -->|raw lines| BC["Broadcaster<br/>TCP :10110"]
    SR -->|parsed| ST[(Shared state)]
    LOG --> DISK[("SD card / USB drive")]
    BC --> APPS["iPad nav apps"]
    IMU["UM7 IMU<br/>(optional)"] --> ST
    ADSB["dump1090<br/>(optional)"] --> ST
    ST -->|snapshot| WEB["Web UI<br/>REST + WebSocket :8080"]
```

The serial → logger → broadcaster path uses plain threads and queues. The web server only
reads snapshots of the shared state, so nothing in the UI can block recording. Read
[docs/01-architecture.md](docs/01-architecture.md) for a full walk-through.

## Reliability

These rules hold for every change ([docs/DESIGN-INVARIANTS.md](docs/DESIGN-INVARIANTS.md)):

- **No line is dropped.** If a write fails, lines wait in a bounded retry buffer. If a USB
  drive keeps failing, recording moves to the SD card with no gap, and the UI shows a notice.
  If no disk takes writes, a red NOT RECORDING alert appears and every lost line is counted.
- **Dead threads restart the service.** If the GNSS reader, logger or broadcaster dies, the
  process exits and systemd restarts it within seconds.
- **No frozen display.** After 2 s without valid data, every instrument pane shows a red NO DATA
  flag instead of the last value.
- **Recovers from an unplug.** The receiver reconnects on its own after a USB unplug.

## Quick start

### On a laptop (no hardware)

Needs Python 3.11 or newer. Works on macOS and Linux.

```bash
git clone https://github.com/orad86/flightdeck-pi.git
cd flightdeck-pi
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
python scripts/run_dev.py            # simulator mode on http://127.0.0.1:8099
pytest -q                            # the test suite needs no hardware
```

To see a whole flight, switch the Status pane to **Playback** and play
`demo-flight.nmea`: a synthetic 29-minute hop from Herzliya to Haifa with GPS and IMU
([samples/](samples/README.md)). On the Pi, load it with **Import recording**.

### On the Pi

```bash
git clone https://github.com/orad86/flightdeck-pi.git
cd flightdeck-pi
sudo scripts/install.sh              # service user, /opt install, sandboxed systemd unit
sudo scripts/setup-hotspot.sh        # WiFi access point at 192.168.4.1 (prompts for a password)
sudo scripts/setup-adsb.sh           # optional: RTL-SDR + dump1090
```

Join the Pi's WiFi network, then open `http://192.168.4.1:8080/`. Point your nav app at
TCP `192.168.4.1:10110`.

The repo ships no street-map tiles, because the provider's terms don't allow re-sharing them.
Fetch tiles for your area once, while the Pi has internet:
`TILE_CONTACT=you@example.org scripts/fetch-tiles.sh MIN_LON MIN_LAT MAX_LON MAX_LAT MIN_ZOOM MAX_ZOOM`.
The full setup, including USB recording drives and chart tiles, is in
[docs/20-deployment.md](docs/20-deployment.md).

## Screenshots

All taken in simulator mode. The map shows the terrain layer; no street basemap is loaded.

| Status | Map |
| --- | --- |
| ![Status pane with the mode switch and the GPS, IMU and ADS-B boxes, next to the map](docs/images/status.png) | ![Map with the flight plan, ADS-B traffic and the terrain layer](docs/images/map.png) |

![PFD and flight plan](docs/images/pfd-fpl.png)

## Documentation

| Doc | What it covers |
| --- | --- |
| [01 · Architecture](docs/01-architecture.md) | Threads, queues, and how one NMEA sentence flows end to end |
| [02 · Development](docs/02-development.md) | Local setup, tests, module map, change flow |
| [03 · Config reference](docs/03-config-reference.md) | Every config key |
| [10 · Event codes](docs/10-event-codes.md) | Every `EVT_*` event and what to do about it |
| [20 · Deployment](docs/20-deployment.md) | Pi setup, hotspot, systemd, USB drive, tiles, SD wear |
| [30 · Map and charts](docs/30-map-and-charts.md) | Basemaps, chart tiles, GeoTIFF overlays, layers |
| [40 · Flight plan](docs/40-flight-plan.md) | FPL pane, navigation database, CDI/VNAV, OBS, approaches |
| [50 · Operating modes](docs/50-operating-modes.md) | Live, Simulator, Playback |
| [60 · Terrain and traffic](docs/60-terrain-and-tcas.md) | Terrain awareness and the traffic display |
| [Design invariants](docs/DESIGN-INVARIANTS.md) | The rules every change must keep |
| [ADRs](docs/adr/) | Architecture Decision Records |

## Roadmap

- Holding patterns and more procedure types in the flight plan
- An optional admin token for the web UI on shared networks
- ES-module frontend (today it's plain scripts, no build step)

Ideas and bug reports are welcome in the issue tracker.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for setup, checks and naming conventions. Report
vulnerabilities privately as described in [SECURITY.md](SECURITY.md). This project follows
the [Code of Conduct](CODE_OF_CONDUCT.md).

## Licence and credits

[MIT](LICENSE). Bundled third-party code and data keep their own licences; see
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) and [DATA-SOURCES.md](DATA-SOURCES.md).
Terrain from SRTM (NASA/USGS). Map rendering by [Leaflet](https://leafletjs.com/). Basemap
tiles, when you fetch them, are © OpenStreetMap contributors and © CARTO.
