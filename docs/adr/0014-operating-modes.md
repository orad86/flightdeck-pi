# ADR-0014 · Operating modes (Live / Simulator / Playback) via reader-pause + direct-to-AppState engines

**Status:** Accepted · **Date:** 2026-06-30
**Builds on:** ADR-0001 (threads + queues, no asyncio on the data path),
ADR-0004 (web is read-only on the data path; control via a thread-safe command
path), ADR-0007 (ADS-B is display-only).
**Superseded by:** — · **Followed by:** ADR-0015 (simulator engine), ADR-0016
(playback engine).

## Context

The app has exactly one data source: real hardware. The `SerialReader`,
`ImuSerialReader`, and `AdsbReader` threads read the F9P / UM7 / dump1090 and fan
out to the logger, the TCP broadcaster, and `AppState`. There is no way to drive
the UI + nav stack without flying real hardware, and no way to review a recorded
flight in the app.

We want three runtime-switchable modes, chosen from the **Status** tab:

1. **Live** — real sensors (today's behavior, unchanged).
2. **Simulator** — hand-fly a synthetic aircraft from the browser; the app
   synthesizes GPS/IMU (+ optional traffic) so the whole display/nav stack runs
   with no hardware. Manual control only (keyboard + sliders).
3. **Playback** — replay a recorded log in real-time pace, with a play bar.

This is a modernization of a private predecessor project (2021), which already had
all three modes (`pos.py` live, `os100.py → aircraft_sim`, `player.py`). The old
app chose its mode by a module-level `mode` global at **startup** and only
imported the hardware modules in Live. Notably, its simulator and player fed the
app's shared state **directly** (via queues), bypassing the hardware path — they
did not pretend to be a serial port.

**User-confirmed scope:** Simulator and Playback are **UI-only**. Synthetic and
replayed data drive the display (Map/PFD/nav) but are **not** broadcast over TCP
and **not** written to disk. Simulator additionally injects synthetic ADS-B
traffic; Playback has no traffic (ADS-B is never logged).

## Decision

1. **Modes select the *source* of `AppState`; the recording data path stays
   mode-agnostic.** Because Simulator/Playback must reach `AppState` but **not**
   the logger/broadcaster, we do **not** substitute a fake port at the reader's
   `open_port` seam — the reader unconditionally logs-first and broadcasts every
   sentence (`serial_reader.py`), which is exactly the integrity behavior we must
   not weaken. Instead:

   > **In Simulator/Playback we PAUSE the live readers and let a mode-engine
   > write directly to `AppState`** (via the same thread-safe mutators the
   > readers use, minus log/broadcast). This mirrors the old FMS, upgraded from a
   > startup global to a runtime switch.

2. **Pause is a first-class, thread-safe capability on `StoppableThread`**
   (`request_pause` / `resume` / `paused`, gated by a `threading.Event`). A
   paused reader leaves its read loop, closes its port, and parks on the resume
   event — doing no reads, logging, broadcast, or state writes. Critically, a
   pause is a **clean exit, not an error**: it does not raise, does not count a
   reconnect, and does not trip the stale-stream timeout. `request_stop` also
   releases the resume event so shutdown still works while paused.

3. **The active mode lives in `AppState`** as a frozen `ModeStatus`
   (`mode` + an active-mode readout: `SimReadout` or `TransportStatus`), set via
   a lock-guarded `set_mode` / `set_sim_readout` / `set_transport`, and exposed in
   `snapshot()`. Like the flight plan (ADR-0010), it is web/control-owned state,
   read by the web layer and never touched by a data-path thread.

4. **Mechanism lives in a `ModeController`, off the data path** (a later PR). It
   is owned by the web app and orchestrates a switch by flipping pause/active
   `Event`s and starting/stopping the mode engines — it **never** `join()`s a
   data-path thread from a web handler, so a switch can't stall the event loop or
   the recording path.

5. **Per-mode outputs (defaults):** Live = log + broadcast + UI (unchanged).
   Simulator = UI + synthetic ADS-B only. Playback = UI only. Recording controls
   are hidden/disabled in Simulator/Playback; switching back to Live resumes the
   readers and recording exactly as before.

6. **Config + persistence.** A new `modes` section (`enabled`, `default`,
   `simulator` defaults, `playback` options) is added to `AppConfig`. `enabled:
   false` keeps Live-only behavior. The runtime mode is persisted so a field
   reboot restores it.

## Consequences

- The reader/logger/broadcaster hot loops are unchanged except for honoring a
  generic pause signal — recording integrity (the top priority) is preserved.
- Simulator/Playback can never write a log file or broadcast a sentence: they
  hold no logger queue and no broadcaster reference; the live readers that *do*
  hold them are paused. The isolation is structural, not a runtime flag.
- One uniform pause/resume primitive serves all three readers (and, later, the
  engines), so a maintainer learns it once.
- Entering Simulator/Playback necessarily stops live ingestion (the readers are
  paused) — these modes *replace* Live, they don't run alongside it. The UI makes
  this explicit.

## Alternatives considered

- **Substitute a synthetic source at the `open_port` seam** (one `SwitchableSource`
  per reader). Elegant when synthetic data should traverse the *whole* pipeline,
  but here it would route synthetic/replayed sentences through the logger and
  broadcaster (the user wants neither), and a silent "Null" source returning
  `b""` forever trips the stale-stream timeout → endless reconnect churn.
  Rejected in favor of pause + direct-to-AppState.
- **Tear down and rebuild the reader threads on each switch.** Requires
  `request_stop()` + `join()` of an integrity-critical thread from a web handler —
  a stall/deadlock risk by construction (ADR-0004). Rejected; pause never joins.
- **Startup-only mode selection (the old FMS model).** Simpler, but the user
  wants to switch from the Status tab without restarting. Rejected.
