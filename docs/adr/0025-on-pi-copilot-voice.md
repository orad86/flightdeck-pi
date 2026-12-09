# ADR-0025 · On-Pi copilot voice: push-to-talk STT + TTS sidecars

**Status:** Superseded by [ADR-0035](0035-copilot-not-in-public-release.md) (feature removed) · **Date:** 2026-07-05
**Builds on:** ADR-0022 (the on-device copilot — sidecar-over-HTTP, zero new deps),
ADR-0024 (the proactive heartbeat, whose advisories are spoken), ADR-0004 (web off the data
path).

## Context

The operator wants to talk to the copilot *like a human* — live voice, not just text. The unit
flies **offline** in the field on a Raspberry Pi and serves its web UI to a phone/tablet over its
own WiFi. So the voice stack must work with no internet, must not add Python runtime dependencies
(the lean-deps rule), and must never touch the recording path.

Browser Web Speech APIs are tempting (no Pi audio stack) but Chrome's speech recognition streams
audio to Google — it needs the *client* online, which fails in the field. So speech has to run
on-Pi.

## Decision

**Run speech-to-text and text-to-speech as separate OS processes on the Pi, reached with only the
standard library — the same pattern as the local model (ADR-0022). Zero new Python deps; the
browser is the mic + speaker. Off by default (`voice.enabled`).**

1. **STT = whisper.cpp `server`.** `SttClient` POSTs a WAV clip (multipart) to the configured
   `/inference` URL and reads back the transcript (`copilot/voice.py`).

2. **TTS = piper.** `TtsClient` pipes text through the `piper` CLI (`--output_file -`) and captures
   the WAV on stdout. Subprocess failures are normalised to `OSError`.

3. **Push-to-talk makes request/response the right shape.** The chosen interaction is press-and-
   hold, so no streaming socket is needed: `POST /api/copilot/stt` (clip → transcript) and
   `POST /api/copilot/tts` (text → WAV), plus `GET /api/copilot/voice` for availability. This is
   simpler than a WebSocket and fully testable without hardware.

4. **The browser encodes the WAV client-side.** It captures mic PCM via WebAudio and writes a
   16 kHz mono WAV before upload, so the Pi needs **no ffmpeg** to feed whisper.cpp
   (`copilot-voice.js`).

5. **The transcript flows through the normal chat turn.** Voice-in → `POST /api/copilot/stt` →
   the same `POST /api/copilot` path (tools, history, command path) → the reply is spoken via
   `/tts`. And when `voice.speak_advisories` is on, proactive heartbeat advisories (ADR-0024) are
   read aloud too.

6. **Each half is independent and off the data path.** `stt_url` enables speech-in, `piper_model`
   enables speech-out; leaving one empty disables just that half. A broken mic or model surfaces as
   a 503 and only disables voice — chat, the heartbeat, logging, and broadcast are untouched
   (ADR-0004). Blocking clients run via `asyncio.to_thread`; the STT upload is size-bounded.

## Consequences

- Voice works fully offline in the field; the browser (the operator's phone) is just a mic and a
  speaker, all intelligence on the Pi.
- No new Python dependency — whisper.cpp and piper are system sidecars, provisioned like
  llama-server. CPU contention (model + whisper + piper) is bounded by push-to-talk and the shared
  model lock (ADR-0024).
- Testable without hardware: a fake `piper` executable and a stubbed `urllib` cover the clients and
  endpoints.

## Alternatives considered

- **Browser Web Speech API.** Needs the client online (Chrome STT → Google); fails in the offline
  field. Rejected for field use.
- **A streaming `/ws/voice` WebSocket.** Justified for hands-free/continuous, but push-to-talk
  doesn't need it; request/response is simpler and more testable. Revisit if hands-free is added.
- **Route voice through the cloud ops agent (Polly).** Online-only; rejected as the primary path
  for the same field-offline reason (ADR-0027 keeps the ops agent as an online *consult*, not the
  voice stack).
