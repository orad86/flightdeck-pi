#!/usr/bin/env python3
"""build-alert-audio.py — synthesize the cockpit-style aural alert clips.

The awareness layers (terrain now, TCAS traffic later) speak short callouts
through ``alerts.js``. Real TAWS/EGPWS annunciations are a clear synthesized MALE
voice, band-limited like a flight-deck speaker and loud/compressed; the hard
terrain warning is preceded by the classic "whoop-whoop" siren. This tool renders
that character so the committed ``web/static/audio/*.wav`` are reproducible (and
easy to re-voice / localise).

It is an AUTHOR-TIME tool (the Pi just plays the WAVs) and is deliberately
stdlib-only — speech comes from macOS ``say`` (or Linux ``espeak-ng``); all DSP
(band-pass, soft compression, the siren, concatenation) is done here with the
``wave``/``math`` modules, so it needs no ffmpeg/numpy.

Phraseology follows the accepted standard (TSO-C151 / EGPWS pilot guide; TCAS II):
    caution : "Caution terrain, caution terrain"
    warning : <whoop-whoop> "Terrain, terrain, pull up, pull up"
    traffic : "Traffic, traffic"   (TCAS Traffic Advisory — TA-only)

Usage:  python3 scripts/build-alert-audio.py
"""

from __future__ import annotations

import array
import math
import os
import shutil
import subprocess
import sys
import tempfile
import wave

SR = 22050  # sample rate for every clip
STATIC = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "flightdeck_pi", "web", "static"
)
OUT_DIR = os.path.join(STATIC, "audio")

# Preferred clear male voices for macOS `say`, best first.
MAC_VOICES = ["Reed (English (US))", "Daniel", "Fred", "Alex"]


def _say(text: str, rate: int, out_wav: str, work: str) -> None:
    """Render TEXT to a mono 16-bit WAV using the platform TTS."""
    if shutil.which("say"):  # macOS
        voice = _pick_mac_voice(work)
        subprocess.run(
            [
                "say",
                "-v",
                voice,
                "-r",
                str(rate),
                "-o",
                out_wav,
                "--file-format=WAVE",
                f"--data-format=LEI16@{SR}",
                text,
            ],
            check=True,
        )
    elif shutil.which("espeak-ng"):  # Linux
        subprocess.run(
            ["espeak-ng", "-v", "en-us+m3", "-s", str(rate), "-w", out_wav, text], check=True
        )
    else:
        sys.exit("error: need macOS 'say' or 'espeak-ng' for speech")


def _pick_mac_voice(work: str) -> str:
    probe = os.path.join(work, "probe.aiff")
    for v in MAC_VOICES:
        try:
            subprocess.run(
                ["say", "-v", v, "-o", probe, "t"],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return v
        except subprocess.CalledProcessError:
            continue
    return "Daniel"


def _read_wav(path: str) -> list[float]:
    """Read a mono WAV as floats in [-1, 1] (downmixing if needed)."""
    with wave.open(path, "rb") as w:
        n, ch, sw = w.getnframes(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(n)
    if sw != 2:
        sys.exit(f"error: expected 16-bit PCM, got {sw * 8}-bit in {path}")
    samples = array.array("h")
    samples.frombytes(raw)
    if ch == 1:
        return [s / 32768.0 for s in samples]
    return [sum(samples[i : i + ch]) / (ch * 32768.0) for i in range(0, len(samples), ch)]


def _write_wav(path: str, xs: list[float]) -> None:
    out = array.array("h", (max(-32768, min(32767, int(round(x * 32767)))) for x in xs))
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(out.tobytes())


def _highpass(xs: list[float], fc: float) -> list[float]:
    """One-pole high-pass — strips body/rumble the flight-deck speaker wouldn't pass."""
    dt = 1.0 / SR
    rc = 1.0 / (2 * math.pi * fc)
    a = rc / (rc + dt)
    ys = [0.0] * len(xs)
    prev_x = xs[0] if xs else 0.0
    for i, x in enumerate(xs):
        ys[i] = a * ((ys[i - 1] if i else 0.0) + x - prev_x)
        prev_x = x
    return ys


def _lowpass(xs: list[float], fc: float) -> list[float]:
    """One-pole low-pass — the upper band-limit of a small speaker."""
    dt = 1.0 / SR
    rc = 1.0 / (2 * math.pi * fc)
    a = dt / (rc + dt)
    ys = [0.0] * len(xs)
    for i, x in enumerate(xs):
        ys[i] = (ys[i - 1] if i else x) + a * (x - (ys[i - 1] if i else x))
    return ys


def _normalize(xs: list[float], peak: float = 0.95) -> list[float]:
    m = max((abs(x) for x in xs), default=0.0)
    if m < 1e-6:
        return xs
    g = peak / m
    return [x * g for x in xs]


def _compress(xs: list[float], drive: float = 2.4) -> list[float]:
    """Soft-clip (tanh) for the loud, driven, compressed cockpit character."""
    k = math.tanh(drive)
    return [math.tanh(drive * x) / k for x in xs]


def _voice_chain(raw: list[float], peak: float = 0.95) -> list[float]:
    """Flight-deck speaker character: band-limit ~320-3400 Hz, compress, lift."""
    y = _highpass(raw, 320.0)
    y = _lowpass(y, 3400.0)
    y = _compress(_normalize(y, 0.9), drive=2.4)
    return _normalize(y, peak)


def _whoop(reps: int = 2, dur: float = 0.34, f0: float = 300.0, f1: float = 820.0) -> list[float]:
    """Classic GPWS 'whoop-whoop': rising sine chirps with a little 2nd harmonic."""
    out: list[float] = []
    for _ in range(reps):
        n = int(dur * SR)
        phase = 0.0
        chirp = [0.0] * n
        for i in range(n):
            t = i / n
            freq = f0 + (f1 - f0) * t
            phase += 2 * math.pi * freq / SR
            # raised-cosine envelope so each whoop swells and fades
            env = 0.5 - 0.5 * math.cos(2 * math.pi * min(1.0, i / n))
            chirp[i] = env * (0.82 * math.sin(phase) + 0.18 * math.sin(2 * phase))
        out.extend(chirp)
        out.extend([0.0] * int(0.03 * SR))  # tiny gap between whoops
    return _normalize(_compress(out, drive=1.6), 0.85)


def main() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    with tempfile.TemporaryDirectory() as work:
        # Caution: measured male voice, no siren.
        cw = os.path.join(work, "caution.wav")
        _say("Caution terrain, caution terrain", 200, cw, work)
        _write_wav(os.path.join(OUT_DIR, "terrain.wav"), _voice_chain(_read_wav(cw)))

        # Warning: whoop-whoop siren + urgent voice.
        ww = os.path.join(work, "warn.wav")
        _say("Terrain, terrain, pull up, pull up", 220, ww, work)
        warn = _whoop() + [0.0] * int(0.05 * SR) + _voice_chain(_read_wav(ww))
        _write_wav(os.path.join(OUT_DIR, "pullup.wav"), warn)

        # Traffic advisory (TA): measured male voice, no siren.
        tw = os.path.join(work, "traffic.wav")
        _say("Traffic, traffic", 205, tw, work)
        _write_wav(os.path.join(OUT_DIR, "traffic.wav"), _voice_chain(_read_wav(tw)))

    for f in ("terrain.wav", "pullup.wav", "traffic.wav"):
        path = os.path.join(OUT_DIR, f)
        with wave.open(path, "rb") as w:
            dur = w.getnframes() / w.getframerate()
        print(f"  wrote {f:<12} {dur:.2f}s")


if __name__ == "__main__":
    main()
