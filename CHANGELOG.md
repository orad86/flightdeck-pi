# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.0] - 2026-12-09

First public release.

### Added
- **Recording.** Raw NMEA from a u-blox ZED-F9P is written unchanged to the SD card or a USB
  drive, one file per session. Write errors are retried from a bounded buffer. A failing USB
  drive falls back to the SD card automatically. Lost lines are counted and shown, never
  dropped silently.
- **IMU recording.** RSX-UM7 `$PCHR` lines are recorded either in the same file as the NMEA
  or in a separate `.pchr` file. This is a runtime setting.
- **NMEA over WiFi.** TCP server on port 10110 for iPad navigation apps. A slow client never
  slows the others or the logger.
- **Watchdog.** If the serial reader, logger or broadcaster thread dies, the process exits
  with code 70 so systemd restarts it.
- **Web UI** on port 8080, fully offline: Status, Map, PFD and flight plan panes, each
  resizable and reorderable, all fed by one WebSocket.
- **Moving map.** Ownship with trend vector and flown track (GPX/KML/CSV export), north-up or
  track-up, waypoints, imported GPX, pre-tiled chart basemaps and GeoTIFF overlays.
- **PFD.** Attitude, GPS speed and altitude tapes, HSI with CDI and VNAV, bugs, and an
  advisory flight director.
- **Flight plan.** Identifier-based routes against an offline database, Direct-To, OBS,
  ILS-style approaches, per-leg altitudes, top-of-climb/descent, and saved routes.
- **Traffic and terrain.** TCAS-style ADS-B traffic through dump1090, and a TAWS-style terrain
  layer with look-ahead advisories and aural callouts.
- **Simulator and Playback.** Playback replays recordings with their IMU data, including a
  synthetic 29-minute demo flight in `samples/` (CC0). Neither mode records or broadcasts.
- **Deployment.** `install.sh` installs a hardened systemd service that runs as an
  unprivileged user. Helper scripts set up the WiFi hotspot, ADS-B and offline map tiles.
- **Security.** A same-origin guard on state-changing requests, host checking, and a strict
  Content-Security-Policy. See [SECURITY.md](SECURITY.md).

[Unreleased]: https://github.com/orad86/flightdeck-pi/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/orad86/flightdeck-pi/releases/tag/v0.2.0
