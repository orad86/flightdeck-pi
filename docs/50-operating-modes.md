# Operating modes — Live / Simulator / Playback

The app runs in one of three modes, switchable at runtime from the **Status** tab
(ADR-0014). **Live** is the field default and is unchanged; **Simulator** and
**Playback** are **UI-only** — they pause the live readers and drive the display
directly, so they **never log to disk or broadcast over TCP**. Enabling them is
safe on a deployed unit.

| Mode | Source | Logs? | Broadcasts? | Reach |
| --- | --- | --- | --- | --- |
| **Live** | real F9P / UM7 / dump1090 | yes (per Recording) | yes (TCP :10110) | the whole pipeline |
| **Simulator** | a hand-flown synthetic aircraft (ADR-0015) | no | no | UI + nav + synthetic ADS-B |
| **Playback** | a recorded `.nmea` replayed in pace (ADR-0016) | no | no | UI + nav |

## How it works

Modes select the *source* of `AppState`; the recording data path stays
mode-agnostic (ADR-0014). The live readers gain a thread-safe **pause**: in
Simulator/Playback they close their ports and park, while a mode **engine** writes
synthesized/replayed sentences straight into `AppState` via the shared
`ingest.py` (validate → apply + liveness, minus log/broadcast). A `ModeController`
— off the data path — flips those pause flags and sets the mode; it never starts,
stops, or joins a data-path thread from a web handler.

- **Simulator** integrates a pure kinematics `step()` (turn-rate heading, wind
  triangle so GPS track ≠ IMU heading, derived bank/pitch), encodes the state to
  NMEA + `$PCHRA` (GGA quality 8 = "Simulated"), and injects synthetic traffic.
- **Playback** paces a recording by the UTC embedded in GGA/RMC (un-timed lines
  inherit their neighbour; long gaps clamp; midnight wraps `+24 h`), classifying
  each line GNSS vs IMU so one unified log replays both streams. A separate-mode
  recording's `.pchr` twin is merged in, paced by the IMU's own clock (ADR-0046). If a recording has
  **no IMU** (`$PCHRA`), a display-only attitude is **synthesized from the GPS track**
  (coordinated-turn model; ADR-0031) so the PFD horizon animates — shown with a
  **SYNTHETIC** pill, an estimate not a measurement. Disable with `modes.playback.synth_imu:
  false`; a recording that already has IMU always replays as-is.

A synthetic sample recording, `samples/demo-flight.nmea`, is listed in Playback when you run
`scripts/run_dev.py`; see [samples/README.md](../samples/README.md).

Configuration lives under the `modes` section — see
[03-config-reference.md](03-config-reference.md). The boot mode is `modes.default`.

## REST API

The command path is shared by the human UI and AI agents (ADR-0011); browsers are held to
same-origin writes (ADR-0036). All of it is off the data path: a switch only flips pause flags + sets `AppState.mode`.

| Endpoint | Purpose |
| --- | --- |
| `GET /api/mode`                       | current mode + the active mode's readout |
| `POST /api/mode` `{mode, file?}`      | switch mode; `file` loads a recording for `playback` |
| `GET /api/sim/controls`               | the simulator's commanded controls |
| `POST /api/sim/controls` `{turnRateDps?, airspeedKn?, verticalSpeedFpm?, windDirDeg?, windSpeedKn?}` | merge commanded inputs (422 unless in simulator) |
| `POST /api/sim/reset`                 | re-seed the aircraft to the configured start (422 unless in simulator) |
| `GET /api/playback/logs`              | the `.nmea` recordings on the active device |
| `PUT /api/playback/recordings/{name}` | **import** a recording — the raw `.nmea` body is streamed to the device (name sanitised + forced `.nmea`; body size-capped, free-space floor; 413/507/422 on limits). Surfaces the **Import recording…** button on the Playback card |
| `POST /api/playback/transport` `{action: play\|pause\|stop\|seek\|speed, elapsedS?, speed?}` | drive the play-bar (422 unless in playback) |

The telemetry (`/api/status`, `/ws`) carries a `mode` block: `{mode, sim, transport}`,
where `sim` (the simulated aircraft's live state) and `transport` (playback
elapsed/total/state for the play-bar) are null unless that mode is active —
the same null-means-hidden convention as `imu`/`nav`. Recording is disabled
outside Live (`POST /api/logging {enabled:true}` → 409).

## Using it (web UI)

The **Status** tab carries a **Mode** card with a Live / Simulator / Playback
segmented switch. The active mode's panel appears below it, and the **Recording**
card is hidden outside Live.

- **Simulator** shows the simulated aircraft's live readout (HDG/GS/ALT/V·S/bank/
  pitch) and three sliders — **turn rate**, **airspeed**, **vertical speed**. You
  can also hand-fly from the keyboard: **← →** turn, **↑ ↓** climb/descend,
  **+ −** speed, **0** wings-level. **Wings level** zeroes the turn; **Reset
  position** re-seeds the aircraft to the configured start.
- **Playback** shows a recording picker (the `.nmea` files on the active device,
  auto-loading the first), a **play/pause** and **stop** button, a **progress
  scrubber** (drag to seek) with elapsed/total times, and a **speed** selector
  (0.5×–8×).

The frontend is three small modules (`mode-panel.js`, `sim-panel.js`,
`playback-bar.js`) following the existing tab-module convention; each reads the
`mode` telemetry block and is wrapped so a UI error can never affect the data
path.
