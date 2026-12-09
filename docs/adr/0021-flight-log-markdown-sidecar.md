# ADR-0021 · Derived flight log: deterministic phase/anomaly labels in a per-session markdown sidecar

**Status:** Superseded by [ADR-0045](0045-remove-derived-flight-log.md) · amended by [ADR-0035](0035-copilot-not-in-public-release.md) (Timeline-only file) · **Date:** 2026-07-02
**Builds on:** ADR-0004 (web layer off the data path), ADR-0005 (recording sessions),
ADR-0007 / ADR-0008 (display-only derived layers that can never affect recording),
ADR-0014 (operating modes), ADR-0020 (web router split).

## Context

The datalogger is becoming AI-agentic, and one goal is to **involve a model in the logging**:
label normal flight operations (takeoff, climb, cruise, descent, approach, landing,
go-around), flag unusual events, and let the operator annotate — saved per flight and
loadable later.

The hard constraint is unchanged: the raw `.nmea` log is **sacred** (CLAUDE.md rules 2 & 5,
ADR-0004/0005) — never blocked, never gated, written before anything parses it. So semantic
logging must be a **derived, isolated** artifact, exactly like the display-only IMU/ADS-B
layers (ADR-0007/0008): if it fails, it only blanks annotations, never recording.

This ADR records the **deterministic, model-independent core** (the first delivery slice). The
LLM enrichment layer and the REST/UI surface are follow-ons (ADR-0022 copilot architecture,
ADR-0023 tool-calling). Detecting flight phase and anomalies from GPS kinematics is inherently
**heuristic**; the model later *describes and triages* — it does not detect.

## Decision

1. **One markdown file per recording session — `<session>.flight.md` — beside the `.nmea`.**
   Same directory (active device) and same UTC timestamp prefix as the raw log (mirrors ADR-0005
   per-session files and the "separate `.pchr`" pattern). It is created when the session's raw
   file opens and finalised when recording stops, keyed off `LoggingStatus.session`. It lives
   **off the raw-log path**: a separate file, written best-effort with atomic section-scoped
   rewrites; any write failure is swallowed (annotations blank) and **never** touches `.nmea`.
   The flight log follows the active *flight*, not only the raw recording, so it works the same
   however you fly: in **Simulator** mode — which never records — a `<start>-SIM.flight.md` is
   opened on entry and closed on exit; in **Playback** a recording's existing flight log is
   *loaded*, not regenerated (a later slice). Live recording remains the anchor when present.

2. **Three sections, delimited by HTML-comment markers:** `## Briefing`, `## Timeline`,
   `## Log`. This keeps two writers in one file without either clobbering the other:
   - `## Timeline` is **owned by the deterministic detector** — append-only, one line per phase
     change / candidate anomaly / user "mark event", in a **fixed grammar**
     `` - `<ISO-Z>` **<TAG>** <text> `` (TAG ∈ the phase names, `EVENT`, `MARK`). It is markdown
     yet reliably parseable by the UI and tests.
   - `## Log` is **reserved for the model** (ADR-0022/0023). The detector never writes `## Log`;
     the model never writes `## Timeline`. So *what a rule detected* is always separable from
     *what the model said*, and the model can never corrupt the factual record or the raw log.
   - `## Briefing` echoes the active pre-flight briefing (a later slice).

3. **Deterministic detection over the display kinematics — no LLM.** A pure flight-phase state
   machine (`flightlog/phases.py`) and pure anomaly rules (`flightlog/anomalies.py`) run over the
   state already computed for the UI: GPS altitude and ground speed from `GnssState`, vertical
   speed **derived from altitude deltas** by the stateful detector (`GnssState` carries no VS),
   and bank angle from the AHRS/IMU when present (optional; anomaly-only). Detection is
   **edge-triggered** (a line on transition, not every tick).

4. **A ~1 Hz web-layer lifespan task drives it, off the data path.** It mirrors the existing
   `_auto_sequence_loop`: read `AppState.snapshot()` (thread-safe), run the pure detector, append
   any new `## Timeline` lines; the file I/O is offloaded via `anyio.to_thread` so the event loop
   never blocks. It persists only while a recording session is active. Default **on**
   (`flightlog.enabled: true`) — the deterministic core is cheap and is the "still a logging app"
   value-add; the (heavier) LLM layer is gated separately by `copilot.enabled`.

5. **Heuristic and tunable.** Phase thresholds (taxi/airborne speed, climb/descent VS, approach
   speed) and anomaly limits (bank, sink rate, overspeed) live in the `flightlog` config section.
   These are situational-awareness aids, **not** certified detections. The deterministic
   simulator (ADR-0015) is the test harness: a scripted profile must yield the expected timeline.

## Consequences

- **Recording integrity is preserved by construction:** a separate file, separate code, and
  best-effort writes. A test asserts the `.nmea` is byte-identical with the flight log on and off.
- Flight-phase + anomaly labeling works with **no model and no network** (default on), so even an
  un-cooled unit with the copilot disabled still gets a semantic flight log.
- The markdown is human-readable and the `## Timeline` region is machine-parseable (its grammar
  is golden-tested), so playback overlays and the copilot can consume it in later PRs.
- The REST surface (`/api/flightlog`, `/api/flightlogs`, `/api/briefing`), the manual "mark
  event", the Copilot tab, and the model's `## Log` enrichment are **follow-on** slices.

## Alternatives considered

- **Annotate inside the `.nmea`.** Violates the sacred-raw-log rule and would couple the AI to
  the data path. Rejected.
- **A structured JSONL sidecar instead of markdown.** Clean for machines, but the user chose a
  single human-readable markdown file the model edits. A machine-owned `## Timeline` region with
  a fixed line grammar gives reliable parsing without a second file. Rejected in favour of one
  markdown file.
- **Let the LLM own the whole file (facts included).** Risks the model rewriting/corrupting the
  factual timeline and implies continuous inference. Rejected in favour of section ownership with
  a deterministic, machine-owned Timeline.
- **LLM-based phase detection.** Non-deterministic and too costly/thermally risky for a
  continuous in-flight loop on a Pi. Rejected — rules detect; the model describes (later).
