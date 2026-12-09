# 03 · Configuration reference

Prose companion to [`config/config.example.yaml`](../config/config.example.yaml).
Copy that file to `config.yaml` (git-ignored) and override only what you need;
every key has a default in code.

## `serial` — the F9P connection

| Key | Default | Meaning |
| --- | --- | --- |
| `port` | `auto` | Serial device path. `auto` picks the first `/dev/ttyACM*`, then the first USB serial. Pin a path if you have several. |
| `baud` | `115200` | Line speed (nominal over native USB). |
| `read_chunk_bytes` | `4096` | Bytes requested per `read()`. |
| `read_timeout_s` | `0.2` | `read()` timeout; keeps the loop responsive to shutdown. |
| `stale_timeout_s` | `5` | No bytes for this long ⇒ treat as stale and reconnect. |
| `reconnect_backoff.initial_s` | `1.0` | First wait after a failure. |
| `reconnect_backoff.max_s` | `30.0` | Cap on exponential backoff. |

## `broadcast` — NMEA over TCP to nav apps

| Key | Default | Meaning |
| --- | --- | --- |
| `tcp_port` | `10110` | Port nav apps connect to (NMEA-over-IP standard). |
| `queue_size` | `256` | Per-client buffer; on overflow the **oldest** sentence is dropped and counted. |
| `max_clients` | `8` | Max simultaneous connections; extras are refused. |

## `logging` — where and how data is recorded

| Key | Default | Meaning |
| --- | --- | --- |
| `internal_dir` | `/var/lib/flightdeck-pi/logs` | Log directory for the "internal" device (SD card). |
| `external_mount` | `/media/usb` | Mount point scanned for an "external" USB device. |
| `default_device` | `internal` | Device used on first boot. |
| `autostart` | `true` | Auto-record on boot (unattended field default). UI Start opens a new session file; Stop pauses. ADR-0005. |
| `state_file` | `/var/lib/flightdeck-pi/state.json` | Persists the device selection across restarts. |
| `fsync_interval_s` | `2` | fsync cadence; a power loss costs ≤ this many seconds. |
| `backlog_warn` | `10000` | Emit `EVT_LOGGER_BACKLOG` once the unbounded raw-log queue exceeds this many sentences (slow/stalled disk). |
| `external_require_mount` | `true` | Treat `external_mount` as a drive only when a filesystem is really mounted there, so logs never land on the SD root through an empty mount folder. Set `false` only for dev/test with a plain folder (ADR-0039). |
| `retry_buffer_lines` | `50000` | Lines held in memory while the disk refuses writes (about 4 MB, about 1.5 h at 5 Hz). Overflow is counted as `linesLost` (ADR-0039). |
| `disk.warn_pct` | `10` | Warn event below this % free. |
| `disk.crit_pct` | `2` | Critical event below this % free. |

## `filter` — which sentences are rebroadcast

| Key | Default | Meaning |
| --- | --- | --- |
| `allow_talkers` | `[GN, GP, GA, GL, GB, GQ]` | Talker IDs to rebroadcast. |
| `allow_sentences` | `[GGA, RMC, GSA, GSV, VTG, GLL]` | Sentence types to rebroadcast; empty = all. |
| `strict_checksum` | `true` | Reject sentences with a bad NMEA checksum. |

Filtering applies only to the **broadcast** path. The raw log always gets the
unfiltered stream.

## `web` — the UI server

| Key | Default | Meaning |
| --- | --- | --- |
| `host` | `0.0.0.0` | Bind address (reachable from the hotspot subnet). |
| `port` | `8080` | Web UI port. |
| `refresh_hz` | `10` | Status pushes per second over the WebSocket. Every tab renders on each push, so this also sets the PFD/Map animation rate. |
| `allowed_hosts` | `[localhost, 127.0.0.1, "*.local"]` | Host names the UI may be reached by; any other `Host` header gets 400 (DNS-rebinding guard, ADR-0036). A bare IP address is always allowed, since DNS rebinding can't produce one. `"*"` disables the check. |

## `hotspot` — reference values

| Key | Default | Meaning |
| --- | --- | --- |
| `ssid` | `FlightDeck-Pi` | Access-point name (shown in UI; used by the setup script). |
| `gateway_ip` | `192.168.4.1` | Pi's IP on the AP subnet; where the UI and broadcast live. |

The app does not create the access point itself — `scripts/setup-hotspot.sh`
does (see [20-deployment.md](20-deployment.md)).

## `imu_serial` — optional RSX-UM7 IMU

| Key | Default | Meaning |
| --- | --- | --- |
| `enabled` | `false` | Enable the Redshift Labs RSX-UM7 IMU (FTDI FT232R USB). Off by default so the app starts without the hardware. |
| `port` | `auto` | Serial device. `auto` detects the FTDI device (`/dev/ttyUSB*` on Linux, `/dev/cu.usbserial-*` on macOS); pin a path if several USB serials are present. |
| `baud` | `115200` | Line speed. |
| `read_chunk_bytes` | `4096` | Bytes requested per `read()`. |
| `read_timeout_s` | `0.2` | `read()` timeout. |
| `stale_timeout_s` | `5` | No `$PCHRA` for this long ⇒ the UI marks the IMU disconnected and hides its box. |
| `heading_offset_deg` | `0` | Static offset added to the reported magnetic heading (compensate a mounting angle / local distortion). |
| `reconnect_backoff.initial_s` | `1.0` | First wait after a failure. |
| `reconnect_backoff.max_s` | `30.0` | Cap on exponential backoff. |

The IMU is optional and off the recording path's critical section: raw `$PCHRA`
is logged first (see `imu_logging`), then parsed for heading/roll/pitch. A
disconnected IMU hides the Status **IMU** box but never affects GNSS logging or
broadcast.

> **Airborne note.** The UM7 is an *unaided* MEMS AHRS: its roll/pitch reference
> gravity from the accelerometer, so in flight they err under sustained
> acceleration — coordinated turns under-read bank, takeoff reads false nose-up —
> and heading is uncorrected magnetic. As a Status display at rest it is fine; as
> an attitude reference during maneuvers it is not. Enable `imu_fusion` (below) to
> correct this with GPS aiding, but it remains a situational-awareness aid, **not
> a certified instrument**.

## `imu_fusion` — optional GPS-aided attitude fusion (ADR-0008)

Corrects the UM7's in-flight attitude error by integrating body gyro rates
(`$PCHRR`) and correcting toward the accel-referenced attitude only when GPS shows
the platform is not accelerating. Display-only and off the GNSS data path — it
reads a GPS snapshot **read-only** and can never affect logging or broadcast.
Requires the UM7 to also emit gyro rates. The Status **IMU** pill shows the live
trust mode: **FUSED** (GPS-aided), **DEGRADED** (running but GPS/maneuver outside
the modeled envelope), or **UNAIDED** (no gyro rates — raw UM7 pass-through).

| Key | Default | Meaning |
| --- | --- | --- |
| `enabled` | `false` | Enable fusion. Off ⇒ the horizon shows the raw UM7 attitude exactly as before (UNAIDED). |
| `gnss_refresh_interval_s` | `0.2` | How often the IMU thread re-reads the cached GPS snapshot. |
| `attitude_tau_s` | `1.0` | Low-pass time constant pulling the integrated-gyro attitude toward the UM7 reference (larger = smoother, more lag). |
| `heading_tau_s` | `2.0` | Low-pass time constant pulling the gyro heading toward GPS course. |
| `heading_min_speed_mps` | `5.0` | Below this ground speed GPS course is meaningless ⇒ heading falls back to magnetic. |
| `maneuver_accel_threshold_mps2` | `0.5` | Below this total GPS acceleration (horizontal + vertical load factor) the UM7 attitude is fully trusted. |
| `maneuver_accel_max_envelope_mps2` | `4.0` | Above this, ride the gyro only and flag DEGRADED; between, trust ramps down linearly. Includes vertical load factor, so pull-ups/turbulence trigger it too. |
| `max_dt_s` | `0.5` | IMU sample gap beyond which the filter re-seeds instead of integrating. |
| `accel_lowpass_tau_s` | `0.5` | Smoothing on GPS-differentiated horizontal acceleration. |
| `vspeed_lowpass_tau_s` | `1.0` | Smoothing on the advisory vertical speed (GGA-diff). |
| `vaccel_lowpass_tau_s` | `1.5` | Smoothing on vertical acceleration (a 2nd derivative of altitude — noisiest, so most smoothed). Feeds the maneuver-trust gate, not the roll/pitch correction. |
| `kin_dt_max_s` | `3.0` | GPS fix gap beyond which acceleration differentiation re-seeds. |
| `gravity_recovery_enabled` | `false` | **Strategy A**, the intended in-flight mode: subtract GPS kinematic acceleration from the UM7 accelerometer (`$PCHRS,1`) to recover gravity and correct attitude *through* a coordinated turn. Off by default until flight-validated. **Do not enable on a ground vehicle** — a car corners flat, so it injects false bank (see ADR-0008). |
| `gravity_recovery_max_g_dev` | `0.35` | Reject a recovery whose recovered \|g\| strays more than this fraction from 1 g (high jerk / bad GPS-IMU sync) and fall back to Strategy B. |
| `auto_declination_enabled` | `false` | Reserved for Phase C (auto-learn magnetic declination); no effect in v1. |

> **Hardware prerequisite.** Fusion needs the UM7 configured to emit body gyro
> rates as `$PCHRR`. The field layout is confirmed from a real UM7 capture
> (`$PCHRR,<time>,<proc x,y,z>,<raw x,y,z>`; the parser uses the raw gyro triple,
> deg/s). The accelerometer is not used in v1, so a UM7 emitting `$PCHRA` + the
> `$PCHRR` rate packet is sufficient.

## `imu_logging` — how IMU sentences are stored

| Key | Default | Meaning |
| --- | --- | --- |
| `mode` | `unified` | The default until the operator picks one in the Status pane (**IMU log**), which is then saved in `logging.state_file` and wins. `unified`: the `$PCHR` sentences go into the session's `.nmea` file with the GNSS (standard readers ignore proprietary sentences). `separate`: they go into a `.pchr` file with the same name as the session's `.nmea`. Playback replays the IMU either way: it merges a `.pchr` twin by the IMU's own clock (ADR-0046). |

## `adsb` — optional ADS-B traffic (RTL-SDR + dump1090)

| Key | Default | Meaning |
| --- | --- | --- |
| `enabled` | `false` | Enable ADS-B traffic from a dump1090 receiver. Off by default. |
| `host` | `127.0.0.1` | dump1090 host. Localhost: the SDR + dump1090 run on the Pi; point elsewhere for a networked feed. |
| `port` | `8081` | dump1090 JSON port. **8081, not 8080** — the datalogger web UI owns 8080; `scripts/setup-adsb.sh` serves the JSON on 8081. |
| `path` | `/data/aircraft.json` | Snapshot path on the dump1090 server. |
| `poll_interval_s` | `1.0` | How often to poll the snapshot. |
| `request_timeout_s` | `2.0` | Per-request HTTP timeout. |
| `stale_timeout_s` | `5` | No successful poll for this long ⇒ the UI marks ADS-B disconnected and hides its box. |
| `max_aircraft` | `100` | Cap on aircraft kept per snapshot (freshest first), to bound UI work. |

ADS-B is **display-only** (ADR-0007): it drives the Status **ADS-B** box (a live
traffic table) and the TCAS-style traffic layer on the Map tab, but is never
logged and never touches the recording data path. A dump1090 fault can only
blank the ADS-B box. See [20-deployment.md §6](20-deployment.md) to provision
dump1090 on the Pi (`scripts/setup-adsb.sh`).

## `nav` — navigation guidance (OBS / approach + CDI sensitivity)

| Key | Default | Meaning |
| --- | --- | --- |
| `obs_enabled` | `true` | Enable OBS mode (VOR-style radial). When `false`, `POST /api/flightplan/obs` returns 403. |
| `approach_enabled` | `true` | Enable approach mode (ILS localizer + glideslope). Groundwork for the approach feature. |
| `vor_fullscale_deg` | `10.0` | Angular CDI full-scale for OBS — full-scale linear deviation = `distance * tan(angle)`. |
| `ils_loc_fullscale_deg` | `5.0` | Angular localizer full-scale for approach mode. |
| `ils_gs_fullscale_deg` | `0.7` | Angular glideslope full-scale for approach mode. |
| `cdi_min_nm` | `0.10` | Lower clamp on the computed full-scale (so it doesn't collapse over the station), nautical miles. |
| `cdi_max_nm` | `5.0` | Upper clamp on the computed full-scale (so it doesn't grow absurd far out), nautical miles. |

All navigation guidance is **display/web-layer only** (ADR-0001/0004) and never
touches the recording data path. The angular model is ported from the old FMS so the
CDI needle tightens with range like a real VOR/ILS (ADR-0012). OBS is engaged from the
FPL tab's `OBS→` row action and dialed with the PFD course bug; the needle and map
radial render green. See [40-flight-plan.md](40-flight-plan.md).

## `modes` — operating modes (Live / Simulator / Playback)

| Key | Default | Meaning |
| --- | --- | --- |
| `enabled` | `true` | Enable the mode layer. When `false`, only Live exists (today's behavior). |
| `default` | `live` | Mode the app boots into: `live` \| `simulator` \| `playback`. |
| `simulator.start_lat` | `32.0` | Simulated aircraft's initial latitude (decimal degrees). |
| `simulator.start_lon` | `34.9` | Simulated aircraft's initial longitude (decimal degrees). |
| `simulator.start_alt_ft` | `1000.0` | Initial altitude (feet). |
| `simulator.start_heading_deg` | `90.0` | Initial heading (degrees true, 0–360). |
| `simulator.start_speed_kn` | `120.0` | Initial ground speed (knots). |
| `simulator.rate_hz` | `5.0` | How often the engine steps motion and emits a synthetic fix (Hz, 0.1–50). |
| `simulator.turn_rate_dps` | `3.0` | Default turn rate the heading keys command (deg/s; 3 = standard rate). |
| `simulator.wind_dir_deg` | `0.0` | Direction the wind blows **from** (degrees, 0–360). |
| `simulator.wind_speed_kn` | `0.0` | Wind speed (knots). 0 = calm, so GPS track equals IMU heading. |
| `playback.max_gap_s` | `5.0` | Clamp a long inter-line gap (a recording pause or midnight wrap) so replay never stalls (seconds). |
| `playback.default_speed` | `1.0` | Initial play-bar speed multiplier. |

Modes are switchable at runtime from the **Status** tab (ADR-0014). **Simulator**
and **Playback** are UI-only: they pause the live readers and drive the display
directly, never logging or broadcasting — so leaving this enabled is safe on a
field unit. Simulator hand-flies a synthetic aircraft (manual control: keyboard +
sliders) and synthesizes GPS/IMU plus optional ADS-B traffic; Playback replays a
recorded log paced by the UTC time embedded in its GGA/RMC sentences. See
[50-operating-modes.md](50-operating-modes.md).
