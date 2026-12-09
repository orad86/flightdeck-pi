# ADR-0039 · Failure recovery on the data path

**Status:** Accepted · **Date:** 2026-12-08
**Amends:** ADR-0004 (threading and queues), ADR-0005 (recording sessions).
**Keeps:** ADR-0007 (optional sensors never affect GNSS logging).

## Context

The appliance runs for days unattended on an SD card, often with a USB stick that can be
pulled or can fail. A pre-release review found that the data path assumed I/O never fails
and threads never die:

- an `OSError` from `fsync` escaped the logger's loop and ended the thread;
- a failed write discarded the line;
- the watchdog ignored threads that had died, so the app looked healthy while recording nothing;
- "USB drive present" only checked that `/media/usb` existed. The empty mount-point folder
  stays after the stick is pulled, so logs could land on the SD root filesystem;
- the file being recorded could be deleted from the UI (on Linux the logger keeps writing into
  the deleted inode, so the rest of the recording was lost);
- the logging-state file was rewritten in place (a power cut could tear it);
- the IMU read buffer had no size limit;
- a nav app that left WiFi range kept its broadcast slot.

## Decision

1. **The logger never loses a line silently.** Every line passes through a bounded in-memory
   retry buffer (`logging.retry_buffer_lines`, default 50 000 ≈ 4 MB ≈ 1.5 h at 5 Hz) and
   leaves it only once written. A write, open or fsync error closes the file and retries about
   once a second (`EVT_LOG_WRITE_ERROR`). Lines past the buffer are counted in `lines_lost`
   (status payload, `EVT_LOG_LINES_LOST`, red alert in the UI). When the buffer is full the
   older lines are kept, so the file has one gap rather than many.
2. **Automatic fallback to the internal SD.** If the external device keeps failing for 5 s,
   recording moves to `internal` through AppState (persisted, `EVT_LOG_DEVICE_FALLBACK`, amber
   notice in the UI) and the held lines go to the same session filename there. The operator
   switches back by hand; there is no automatic return, which could flap on a bad stick. If the
   internal SD fails too, lines stay in memory up to the limit and the UI shows NOT RECORDING;
   the process does not exit, because a restart can't fix a dead disk.
3. **Watchdog liveness, then exit.** The watchdog also checks that workers are alive. If an
   integrity-critical worker dies without being asked to stop (the GNSS serial reader, the
   logger or the broadcaster), it emits `EVT_WORKER_DIED` and the process shuts down
   gracefully and exits with code 70. systemd's `Restart=on-failure` restarts it about 3 s later.
   A 30 s timer forces the exit if the graceful shutdown hangs. Restarting the process is simpler
   and more reliable than rebuilding one thread in place. A dead IMU, ADS-B, simulator or
   playback thread is only reported (ADR-0007).
4. **A real mount check.** The external device counts only when `os.path.ismount` is true
   (`logging.external_require_mount`, default true; dev/test turn it off). The loggers never
   `mkdir` an unmounted mount point.
5. **The active recording can't be deleted** (HTTP 409, button disabled), nor its `.pchr` twin.
6. **Small hardening:**
   - the logging-state file is written atomically (`storage.atomic_write_text`, now shared with
     the flight log and the web stores);
   - the IMU read buffer is capped like the GNSS one;
   - broadcast sockets use TCP keepalive (10 s idle, 5 s interval, 3 probes on Linux) and a
     10 s send timeout, so a vanished client frees its slot in about 25 s.

## Consequences

- Recording survives a pulled or failing USB stick with no gap, provided the internal SD works.
- Every loss is visible: a counter that never resets, an event and a UI alert.
- A crashed critical thread costs a few seconds of downtime instead of silent failure.
- Up to about 4 MB of extra memory while the disk is failing (negligible on a Pi 5).
- Dev and test configs that use a plain folder as the "USB drive" must set
  `external_require_mount: false` (`scripts/run_dev.py` does).
