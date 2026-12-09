# 10 · Event codes

The app emits structured events (JSON lines) for anything an operator might need
to see. Each event has a stable `EVT_*` code, a severity, and context fields.

**Severity:**
- **info** — normal operation, no action needed.
- **warn** — degraded; keep an eye on it.
- **crit** — recording integrity at risk; act now.

**Rule:** adding a new `EVT_*` code in the code without a row in this table fails
review (a test in `tests/test_events.py` enforces that every `EventCode` has a
severity and a matching row). Removing a code requires an ADR explaining why.

| Code | Severity | When it fires | Operator action |
| --- | --- | --- | --- |
| `EVT_STARTUP` | info | App started; config loaded | None |
| `EVT_SHUTDOWN` | info | Clean shutdown completed | None |
| `EVT_CONFIG_LOADED` | info | Config file parsed and validated | None |
| `EVT_PORT_AUTODETECT` | info | A serial port was auto-selected | Confirm it's the F9P |
| `EVT_PORT_OPEN` | info | Serial port opened | None |
| `EVT_PORT_CLOSED` | warn | Serial port closed/lost | Check the USB cable if unexpected |
| `EVT_PORT_RECONNECT` | warn | Reconnecting to the receiver | Wait; check hardware if it persists |
| `EVT_STALE_STREAM` | warn | No bytes for `stale_timeout_s` | Check the receiver |
| `EVT_LOGGER_BACKLOG` | warn | `raw_log_queue` is growing (slow disk) | Check disk health/speed |
| `EVT_LOG_WRITE_ERROR` | crit | Writing or fsyncing the log file failed (device gone/full). Lines are held in memory and retried every second (ADR-0039) | Check the logging device; data is at risk |
| `EVT_LOG_DEVICE_FALLBACK` | crit | The external device kept failing for 5 s, so logging moved to the internal SD; held lines go to the new file (ADR-0039) | Check/replace the USB drive, then pick the device again in the UI |
| `EVT_LOG_LINES_LOST` | crit | The logger's memory buffer (`retry_buffer_lines`) overflowed while the disk refused writes; carries the running `lines_lost` total (rate-limited) | Data is being lost: fix the storage now |
| `EVT_DISK_LOW` | warn | Free space below `disk.warn_pct` | Free space / swap the USB drive |
| `EVT_DISK_CRIT` | crit | Free space below `disk.crit_pct` | Act now: logging may stop |
| `EVT_PARSER_MALFORMED` | info | A malformed sentence was rejected (rate-limited) | None unless frequent |
| `EVT_BROADCAST_CLIENT_CONNECT` | info | A nav app connected to :10110 | None |
| `EVT_BROADCAST_CLIENT_DISCONNECT` | info | A nav app disconnected | None |
| `EVT_BROADCAST_DROP` | warn | Dropped sentence(s) for a slow client (rate-limited) | None unless constant |
| `EVT_WORKER_STALL` | crit | A data-path thread stopped heartbeating | Restart the service; report |
| `EVT_WORKER_DIED` | crit | An integrity-critical thread (GNSS reader, logger, broadcaster) exited unexpectedly; the process exits with code 70 so systemd restarts it (ADR-0039). For IMU/ADS-B threads it is only reported | Report it with the journal (`journalctl -u flightdeck-pi`) |

Port events carry a `device` field naming the source: `"gps"` (default/omitted on
the F9P reader), `"imu"` (UM7 reader), or `"adsb"`. The ADS-B reader emits
`EVT_PORT_RECONNECT` with `device="adsb"` (rate-limited) when a dump1090 poll
fails; it reuses the existing codes rather than adding ADS-B-specific ones.
