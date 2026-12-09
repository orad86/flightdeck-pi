"""The shipped sample flight (samples/demo-flight.nmea) and the script that makes it."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

from flightdeck_pi.parser import validate
from flightdeck_pi.playback.index import build_index

_ROOT = Path(__file__).resolve().parents[1]
_SAMPLE = _ROOT / "samples" / "demo-flight.nmea"
_SCRIPT = _ROOT / "scripts" / "make-demo-flight.py"


def _lines() -> list[bytes]:
    return [line for line in _SAMPLE.read_bytes().split(b"\r\n") if line]


def _generator() -> ModuleType:
    spec = importlib.util.spec_from_file_location("make_demo_flight", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up here
    spec.loader.exec_module(module)
    return module


def test_every_gnss_sentence_is_valid_and_dated_2026_01_01() -> None:
    gnss = [line for line in _lines() if not line.startswith(b"$PCHR")]
    parsed = [validate(line) for line in gnss]
    assert all(p is not None for p in parsed)
    dates = {p.fields[8] for p in parsed if p is not None and p.sentence == "RMC"}
    assert dates == {"010126"}  # the pre-publish gate: no other date in samples/


def test_it_replays_as_a_whole_flight_with_imu() -> None:
    index = build_index(_lines(), max_gap_s=5.0)
    assert index.has_imu
    assert 20 * 60 < index.total_s < 40 * 60
    gga = [validate(line) for line in _lines() if line[3:6] == b"GGA"]
    alts_ft = [float(p.fields[8]) * 3.28084 for p in gga if p is not None]
    assert alts_ft[0] < 100 and alts_ft[-1] < 100  # starts and ends on the ground
    assert 3400 < max(alts_ft) < 3600  # cruise at 3,500 ft


def test_the_generator_flies_the_whole_route() -> None:
    lines = _generator().generate()
    assert lines[0].startswith(b"$GPGGA")
    assert sum(1 for line in lines if line.startswith(b"$PCHRA")) > 10_000
