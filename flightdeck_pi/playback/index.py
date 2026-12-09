"""Build a paced, classified index of a recorded log (ADR-0016).

Threading role: none — pure functions. Recorded logs carry no per-line wall clock
(only the UTC inside GGA/RMC), so replay timing is reconstructed here, exactly as
the predecessor FMS ``player.py`` did: each GGA/RMC fixes a wall offset; every
other line (GSV/GSA/VTG and the IMU ``$PCHRA`` interleaved in a unified log)
inherits the most recent offset, so it replays adjacent to its GPS neighbour. Long
inter-fix gaps (a recording pause, or a UTC midnight wrap) are clamped so playback
never stalls. Each line is also classified GNSS vs IMU so the engine can dispatch
it to the right ingest path.

A separate-mode recording keeps its IMU sentences in a ``.pchr`` twin. Those lines
carry the IMU's own clock (seconds since it powered up), not UTC, so they are
paced by that clock from the twin's start and merged into the GNSS timeline.
"""

from __future__ import annotations

import bisect
import heapq
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from flightdeck_pi.parser import validate

_SECONDS_PER_DAY = 86400.0
LineKind = Literal["gnss", "imu"]


@dataclass(frozen=True)
class IndexedLine:
    """One recorded line with its reconstructed wall offset and routing kind."""

    offset_s: float  # seconds from the start of playback
    line: bytes  # the raw sentence (no CR/LF)
    kind: LineKind


@dataclass(frozen=True)
class PlaybackIndex:
    """The whole log as paced, classified lines plus its total duration."""

    records: tuple[IndexedLine, ...]
    total_s: float
    has_imu: bool = False  # any $PCHR* lines? drives the synthetic-attitude fallback

    @classmethod
    def empty(cls) -> PlaybackIndex:
        """An index with nothing to play (the engine's idle state)."""
        return cls(records=(), total_s=0.0)

    def cursor_for(self, elapsed_s: float) -> int:
        """First record index whose offset is >= ``elapsed_s`` (for seek)."""
        offsets = [r.offset_s for r in self.records]
        return bisect.bisect_left(offsets, elapsed_s)

    def due_from(self, cursor: int, elapsed_s: float) -> tuple[int, tuple[IndexedLine, ...]]:
        """Return (new_cursor, lines) for records ``[cursor:]`` due by ``elapsed_s``."""
        i = cursor
        n = len(self.records)
        while i < n and self.records[i].offset_s <= elapsed_s:
            i += 1
        return i, self.records[cursor:i]


def build_index(
    lines: Iterable[bytes],
    *,
    max_gap_s: float,
    imu_lines: Iterable[bytes] = (),
    imu_start_s: float = 0.0,
) -> PlaybackIndex:
    """Assign each recorded line a wall offset (paced by GGA/RMC UTC) and a kind.

    ``imu_lines`` are the ``.pchr`` twin's sentences, if any, and ``imu_start_s``
    is when that file started relative to the ``.nmea`` (0 when both share a
    name). They are merged in by offset; on a tie the GNSS line plays first.
    """
    gnss = _pace_gnss(lines, max_gap_s=max_gap_s)
    imu = _pace_imu(imu_lines, max_gap_s=max_gap_s, start_s=imu_start_s)
    records = list(heapq.merge(gnss, imu, key=lambda r: r.offset_s)) if imu else gnss
    total = max((r.offset_s for r in records), default=0.0)
    has_imu = any(r.kind == "imu" for r in records)
    return PlaybackIndex(records=tuple(records), total_s=total, has_imu=has_imu)


def _pace_gnss(lines: Iterable[bytes], *, max_gap_s: float) -> list[IndexedLine]:
    """Offsets for a recorded ``.nmea`` (IMU lines in it ride their GPS neighbour)."""
    records: list[IndexedLine] = []
    last_utc_s: float | None = None
    offset = 0.0
    for raw in lines:
        line = raw.rstrip(b"\r\n")
        if not line:
            continue
        kind: LineKind = "imu" if line.startswith(b"$PCHR") else "gnss"
        utc_s = _line_utc_seconds(line)
        if utc_s is not None:
            if last_utc_s is not None:
                delta = utc_s - last_utc_s
                if delta < 0.0:
                    delta += _SECONDS_PER_DAY  # UTC wrapped past midnight
                offset += max(0.0, min(delta, max_gap_s))  # clamp pauses/gaps
            last_utc_s = utc_s
        records.append(IndexedLine(offset_s=offset, line=line, kind=kind))
    return records


def _pace_imu(lines: Iterable[bytes], *, max_gap_s: float, start_s: float) -> list[IndexedLine]:
    """Offsets for a ``.pchr`` twin, paced by the IMU clock inside each sentence.

    A line without a readable time inherits the previous offset. A backwards step
    (the IMU restarted) or a long gap is clamped, as for GNSS, so it never stalls.
    """
    records: list[IndexedLine] = []
    last_t: float | None = None
    offset = max(0.0, start_s)
    for raw in lines:
        line = raw.rstrip(b"\r\n")
        if not line.startswith(b"$PCHR"):
            continue
        imu_t = _pchr_seconds(line)
        if imu_t is not None:
            if last_t is not None:
                offset += max(0.0, min(imu_t - last_t, max_gap_s))
            last_t = imu_t
        records.append(IndexedLine(offset_s=offset, line=line, kind="imu"))
    return records


def _pchr_seconds(line: bytes) -> float | None:
    """The IMU time field of a ``$PCHR*`` sentence (``$PCHRS`` has it second)."""
    fields = line.split(b",")
    position = 2 if fields[0] == b"$PCHRS" else 1
    if len(fields) <= position:
        return None
    try:
        return float(fields[position])
    except ValueError:
        return None


def _line_utc_seconds(line: bytes) -> float | None:
    """Seconds-of-day from a GGA/RMC line's UTC field, or None for any other line."""
    parsed = validate(line)
    if parsed is None or parsed.sentence not in ("GGA", "RMC") or not parsed.fields:
        return None
    return _hhmmss_to_seconds(parsed.fields[0])


def _hhmmss_to_seconds(field: str) -> float | None:
    """ "123519.50" → 45319.5 seconds-of-day. None if not a valid HHMMSS[.ss]."""
    if len(field) < 6 or not field[:6].isdigit():
        return None
    hours = int(field[0:2])
    minutes = int(field[2:4])
    seconds = int(field[4:6])
    frac = 0.0
    dot = field.find(".")
    if dot == 6:
        try:
            frac = float("0" + field[dot:])
        except ValueError:
            frac = 0.0
    return hours * 3600.0 + minutes * 60.0 + seconds + frac
