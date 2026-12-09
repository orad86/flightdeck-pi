# ADR-0046 · IMU log mode is a runtime setting; `.pchr` twins share the `.nmea` name

**Status:** Accepted · **Date:** 2026-12-08
**Builds on:** ADR-0005 (recording sessions), ADR-0007 (IMU is secondary data),
ADR-0016 (playback), ADR-0039 (data-path recovery).

## Context

`imu_logging.mode` chose between writing the IMU's `$PCHR` sentences into the session's
`.nmea` file (`unified`) or into a parallel `.pchr` file (`separate`). The live test on the
Pi found three faults:

1. The Status pane's **IMU log** selector only saved to browser localStorage. The server
   wired the IMU queue once at boot from the config, so the selector changed nothing and
   both choices wrote two files on a unit configured `separate`.
2. The `.pchr` file was named from its own first line, so it could be a second off from the
   `.nmea` and the pair didn't match by name (the delete guard and the export both pair by
   stem).
3. Playback only read the `.nmea`, so a separate-mode recording replayed without the IMU.

## Decision

- **One owner for the setting.** `LoggingStatus.imu_log_mode` holds it, starting from the
  persisted value in `logging.state_file` (key `imuLogMode`), else the config default.
  `POST /api/logging {"imuLogMode": ...}` changes it, it's persisted with the device and
  recording choices, and the status payload carries it, so every connected device shows
  the same value.
- **The IMU logger routes every line.** With the IMU enabled, its sentences always go to
  the `ImuLogger`, which reads the mode for each line: `unified` hands the line to the GNSS
  logger's queue; `separate` writes it to the `.pchr` file. The mode can change mid-session.
  At shutdown the IMU logger stops before the GNSS logger so forwarded lines are written.
- **The `.pchr` takes the `.nmea`'s name.** In separate mode, IMU lines wait (bounded, about
  30 s of output) until the GNSS logger reports the session's file name. With no GNSS file
  after 3 s (no GPS attached), the `.pchr` takes its own timestamp name for that session.
- **Playback merges the twin.** Loading `X.nmea` also loads `X.pchr` if present, or, for
  older recordings, the nearest `.pchr` whose timestamp name is within 5 s, shifted by the
  difference. `$PCHR` sentences carry the IMU's own clock (seconds since power-up), so the
  twin is paced by that clock from its start and merged into the GNSS timeline by offset.
  A backwards clock step (IMU restart) or a long gap is clamped like a GNSS gap.

## Consequences

- The selector does what it says, and the choice survives a reboot.
- In unified mode IMU lines pass through one extra thread hop before the `.nmea` file. Each
  line still lands in arrival order; the GNSS logger's no-drop guarantees apply to it.
- The IMU and GNSS clocks are aligned only at the start of the session, so in a separate-mode
  replay the IMU can drift from GPS by the IMU clock's error over the flight. That's
  acceptable for a display replay; a unified recording has no such drift.
