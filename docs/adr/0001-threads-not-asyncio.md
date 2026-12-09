# ADR-0001 · Threads, not asyncio, for the data path

**Status:** Accepted · **Date:** 2026-06-07

## Context

The core job is to read NMEA from a USB serial device and get it to disk and to
TCP clients without ever losing a recorded sentence. We need a concurrency model
for the serial reader, the logger, and the broadcaster.

## Decision

The **data path uses OS threads and `queue.Queue`**, not asyncio.

- `pyserial` is a synchronous library; threads are its natural fit.
- Queue backpressure (unbounded for logging, bounded for broadcast) is trivial
  to reason about and to test deterministically.
- A crash in one worker thread is isolated and does not wedge the others.
- The behavior is easy for a junior developer to follow: each worker is a small
  class with a `run()` loop.

asyncio is **allowed in the web layer only** (FastAPI/Uvicorn), which is off the
data path — see [ADR-0004](0004-fastapi-off-the-data-path.md).

## Consequences

- We hand-manage threads and shutdown ordering (the logger stops last).
- Shared state needs a lock; we centralize it behind `AppState` with a
  `snapshot()` read API.
- No `async`/`await` in serial/log/broadcast code, by rule.
