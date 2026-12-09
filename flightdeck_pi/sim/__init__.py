"""Simulator mode: a hand-flyable synthetic aircraft (ADR-0015).

Pure pieces (``kinematics``, ``nmea_encode``, ``adsb``) plus one thread
(``engine.SimEngine``) that steps the aircraft and writes synthesized GPS/IMU/
traffic straight into ``AppState`` — UI-only, never logging or broadcasting. The
whole package is import-clean with no hardware and deterministic given its
inputs, so it doubles as the app's full end-to-end test harness.
"""

from __future__ import annotations
