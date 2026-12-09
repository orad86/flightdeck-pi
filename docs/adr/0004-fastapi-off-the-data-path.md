# ADR-0004 · FastAPI web layer, strictly off the data path

**Status:** Accepted · **Date:** 2026-06-07

## Context

The appliance serves a web UI (live GNSS + logging status) and accepts control
actions (logging on/off, device selection). We need a web framework, and we must
guarantee that nothing the web layer does can harm recording or broadcast.

## Decision

Use **FastAPI on Uvicorn** for the web layer, kept **strictly off the data
path**:

- The web layer reads state only through `AppState.snapshot()`, which returns an
  immutable, internally-consistent copy taken under a single lock. A slow or
  crashing web request cannot block the serial reader, logger, or broadcaster.
- Control actions (on/off, device) are applied through a small thread-safe
  command path, not by mutating data-path internals directly.
- asyncio lives here and **only** here; the data path stays threads + queues
  ([ADR-0001](0001-threads-not-asyncio.md)).

### Queue sizing (recording integrity)

- `raw_log_queue` is **unbounded** — recording integrity is the top priority; a
  slow disk grows memory (and raises `EVT_LOGGER_BACKLOG`/`EVT_DISK_*`) rather
  than dropping data.
- `broadcast_queue` / per-client buffers are **bounded, drop-oldest** — nav apps
  need fresh fixes, and every drop is counted.

## Alternatives considered

- **Flask + Flask-SocketIO:** no asyncio, but a heavier realtime story and a
  clunkier WebSocket path.
- **Node.js backend:** would discard the Python NMEA/state core.

## Consequences

- One asyncio event loop (Uvicorn) coexists with the data-path threads, started
  and stopped by the app lifecycle.
- The web API is testable with FastAPI's `TestClient` (hence the `httpx` dev
  dependency).
