"""FlightDeck Pi + WiFi hotspot for the Raspberry Pi 5.

This package reads NMEA from a USB-connected u-blox ZED-F9P, logs it to daily
files, broadcasts it over TCP to nav apps, and serves a web UI showing live
GNSS and logging status.

Architecture (see docs/01-architecture.md):
  * The **data path** is plain threads + ``queue.Queue`` — no asyncio. Its top
    priority is recording integrity: the logger never blocks and never drops.
  * The **web layer** (FastAPI/Uvicorn) is asyncio, but it lives strictly off
    the data path and is read-only against shared state.

This top-level module deliberately holds no logic beyond the package version,
so importing it is cheap and side-effect free.
"""

from __future__ import annotations

__all__ = ["__version__"]

# Keep in sync with the ``version`` field in pyproject.toml.
__version__ = "0.2.0"
