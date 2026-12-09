# Design invariants

The rules every change must keep. They exist because the device records for
days unattended and **recording integrity is the top priority**: the data path
must never deadlock, drop a valid sentence, or crash on malformed input. A
change that needs to break one of these needs an ADR first (`docs/adr/`).

## The data path

1. **No asyncio in the data path.** Threads and `queue.Queue` only: predictable
   scheduling and simple failure isolation matter more than ergonomics. asyncio
   is allowed only in the web layer (FastAPI/Uvicorn), which sits strictly off
   the data path. (ADR-0001, ADR-0004)
2. **The logger never blocks and never drops.** `raw_log_queue` is unbounded;
   the logger is the last thread to stop on shutdown; raw NMEA reaches disk
   *before* any parsing or filtering touches it. A disk error never ends the
   thread or discards a line: lines wait in a bounded retry buffer, a failed USB
   drive falls back to the internal SD, and any overflow is counted, never
   silent. (ADR-0039)
3. **Broadcast may drop, but every drop is counted.** Each client has a bounded
   queue with drop-oldest, a counter and a rate-limited event. Nav apps need
   fresh fixes, not a backlog. (ADR-0002, ADR-0004)
4. **The parser is pure:** no I/O, no globals, behind a function call.
5. **The web layer is read-only on the data path.** A web failure must never
   affect logging or broadcast. `AppState.snapshot()` is the only way the web
   layer reads state; control actions go through a thread-safe command path.
6. **Optional sensors are display-only.** The IMU and ADS-B can only blank
   their own UI box; they never affect logging or broadcast. (ADR-0007)

## Code

7. **Linux first, import-clean on macOS.** The target is Raspberry Pi OS, but
   the package must import and the tests must run on macOS with no hardware.
8. **Type everything.** `from __future__ import annotations` in every module;
   `mypy --strict` clean.
9. **Document the why.** Comments explain non-obvious operational choices
   (timeouts, backoffs, drop policies) and cite ADRs by number. Every module
   starts with a short docstring: purpose, threading role, what state it owns,
   how it fails.
10. **Keep dependencies lean.** Runtime dependencies are pyserial, PyYAML,
    FastAPI and Uvicorn. Adding one needs an ADR.
11. **Readable for a newcomer.** Small single-purpose modules and functions,
    explicit names, readable over terse. Each thread worker is one small class
    with a `run()` loop; no clever metaprogramming.

## Tests

12. Tests run on macOS and Linux with no hardware. Serial tests use
    `pty.openpty()`, not external tools.
13. Tests write only inside `tmp_path`.
14. Tests are documentation: a descriptive name and a one-line docstring
    stating the behaviour each test pins down.

## Documentation

15. Every config key has a comment in `config/config.example.yaml`.
16. Every `EVT_*` event code has a row in `docs/10-event-codes.md`.
17. Every architectural decision is an ADR. ADRs are not rewritten: a new ADR
    supersedes an old one and links back.
