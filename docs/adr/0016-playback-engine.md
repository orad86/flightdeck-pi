# ADR-0016 · Playback by embedded-NMEA-UTC pacing + unified-log classification

**Status:** Accepted · **Date:** 2026-07-01
**Builds on:** ADR-0014 (operating modes: pause readers + direct-to-AppState
engines), ADR-0015 (the `ingest.py` helpers reused here).

## Context

ADR-0014 established that Playback pauses the live readers and replays a recording
straight into `AppState` (UI-only — no re-logging, no broadcast). This ADR records
*how* a recorded `.nmea` is paced and routed.

The hard constraint: recorded logs carry **no per-line wall-clock timestamp**. A
line is just raw NMEA terminated `\r\n`; the only time information is the UTC
inside GGA/RMC. The predecessor FMS `player.py` solved this by making GPS time the
master clock and slaving everything else to it. The user chose the same approach
("pace by NMEA UTC", no log-format change). A second wrinkle: in the default
*unified* log, the IMU `$PCHRA` lines are interleaved with the GPS NMEA in one
file, but the live pipeline has two readers on two ports — so a single playback
source must classify each line and route it to the right ingest path.

## Decision

1. **Pace by embedded GGA/RMC UTC; un-timed lines inherit their neighbour.**
   `playback/index.py:build_index` scans the file once: each GGA/RMC fixes a wall
   offset (seconds from the first fix); every other line (GSV/GSA/VTG and the
   interleaved `$PCHRA`) inherits the most recent offset, so it replays adjacent
   to its GPS neighbour. A long inter-fix gap (a recording pause) is **clamped to
   `max_gap_s`**, and a UTC **midnight wrap** (time decreasing) is treated as
   `+24 h`, so playback never stalls or jumps backwards.

2. **Classify each line GNSS vs IMU in the index.** `$PCHR*` → IMU, everything
   else → GNSS. The engine dispatches GNSS lines to `ingest_gnss_line` and IMU
   lines to `ingest_imu_line` (ADR-0015's shared helpers), so one file with two
   interleaved streams replays into the two state slices exactly as two live
   readers would — without re-logging or broadcasting.

3. **A pure transport state machine + one thread.** `playback/transport.py` is a
   pure, immutable `Transport` with `play/pause/stop/seek/set_speed/advance`
   transitions (unit-tested without threads). `playback/engine.py:PlaybackEngine`
   is a `StoppableThread` that holds the index + transport behind one lock; each
   tick it advances the clock by `dt × speed` while playing, emits the now-due
   lines, and publishes a `TransportStatus` (elapsed/total/state) for the play
   bar. `seek` binary-searches the index for the new cursor; EOF parks `stopped`
   at the end; `load` indexes off the tick loop. `_tick` is callable thread-free,
   so a recording replays deterministically on a fake clock in tests.

4. **First cut = a single unified `.nmea`.** That is the default logging mode, so
   it covers the common case. Separate-mode logs (`.nmea` + `.pchr`) and the old
   FMS folder layout (`gps.log` + `imu.log` merged by timestamp) are a documented
   follow-on. The whole index is held in memory; streaming very large logs is a
   later optimisation.

## Consequences

- Any existing recording replays with **no format change** — the timing is
  reconstructed from the UTC already in the file.
- The record-then-replay round-trip is exercised end-to-end in tests by
  generating a log with ADR-0015's encoders and replaying it.
- Re-logging is impossible by construction (the engine has no logger queue; the
  readers that do are paused), matching the user's "playback never re-logs".
- *Which* file to replay is a web concern (file picker), deferred to a later PR;
  here the engine is reachable and fully tested, and the app boots into an idle
  Playback when configured.

## Alternatives considered

- **Add a wall-clock timestamp to each logged line.** Exact pacing (incl. the
  IMU), but it changes the log format going forward and bloats every line. The
  user chose UTC pacing; rejected.
- **Fixed-rate replay (ignore embedded time).** Simplest, but it loses the
  original cadence and any pauses. Rejected.
- **A second source per reader behind the `open_port` seam.** Would route replayed
  data through the logger/broadcaster (unwanted) — the same reason ADR-0014 chose
  pause + direct-to-AppState. Rejected.
