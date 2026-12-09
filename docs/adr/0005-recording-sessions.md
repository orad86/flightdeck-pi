# ADR-0005 · Recording sessions (autostart + new file per Start)

**Status:** Accepted · **Date:** 2026-06-08
**Supersedes:** the daily-file + midnight-rollover behaviour of the Logger.

## Context

The appliance is a field datalogger that **runs for days unattended**, and
recording integrity is the top priority (ADR-0002): the logger never blocks,
never drops, and is the last thread to stop. The original logger wrote one
**daily file** per calendar day with a midnight rollover, and logging on/off was
a simple flag.

The new Map tab UI exposes a **Start / Stop** recording control where each Start
should begin a **new file** (a "session"), and a Start while already recording —
or after a UI crash that left a recording running — should close the previous
file and open a fresh one. We must reconcile that with the unattended-field
requirement (the unit must record even if nobody opens the UI).

## Decision

Model recording as **sessions**, one file per session, named by the session's
**UTC start time** (`YYYY-MM-DDTHH-MM-SSZ.nmea`):

- **Autostart on boot.** A new config key `logging.autostart` (default **true**)
  starts a recording session at startup, so an unattended unit logs without any
  interaction. `AppState` boots with `session = 1` when autostart is on.
- **Start = new session.** `AppState.start_recording()` increments
  `LoggingStatus.session`; the Logger reacts by closing the current file and
  opening a fresh one. Because Start *always* bumps the session, it also recovers
  an **orphaned** file after a UI crash (close-then-open).
- **Stop** closes the current file; the queue is still drained (and discarded)
  so the reader never blocks.
- **No midnight rollover.** A session is one file from Start to Stop. A device
  change within a session reopens the *same* filename under the new directory.

The session counter + filename live in `AppState` (the thread-safe command
path); the Logger reads them live from `snapshot()` and reports the opened
basename back via `record_log_file()`. The web layer's `POST /api/logging`
maps `enabled:true → start_recording`, `enabled:false → stop_recording`,
`device → set_device`.

## Alternatives considered

- **Keep continuous daily files; Start/Stop just toggles the flag.** Safest for
  integrity but does not deliver new-file-per-Start, and conflates "one logical
  flight/session" with calendar days. Rejected per the product requirement.
- **Boot idle (record only between Start/Stop).** Matches the UI exactly but an
  unattended unit would record *nothing* until someone pressed Start — a
  regression against the field mission. Rejected.

## Consequences

- `logging.autostart` replaces `logging.default_enabled`; the `logging.rollover`
  key is removed (no midnight split). Persisted state keeps the **device**
  selection; recording-on-boot is governed by `autostart`, not the last on/off.
- Filenames change from `YYYY-MM-DD.nmea` to per-session UTC timestamps.
- The data-path guarantees of ADR-0002 are unchanged: unbounded raw queue, the
  logger drains on shutdown, and control changes never block the reader.
