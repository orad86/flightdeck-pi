"""Playback mode: replay a recorded log in real-time pace (ADR-0016).

Pure pieces (``index`` builds the time-stamped line list; ``transport`` is the
play/pause/stop/seek state machine) plus one thread (``engine.PlaybackEngine``)
that emits each due line straight into ``AppState`` via :mod:`flightdeck_pi.ingest`
— UI-only, never re-logging or broadcasting. Ported from the predecessor FMS
``player.py``: the UTC embedded in GGA/RMC is the master clock.
"""

from __future__ import annotations
