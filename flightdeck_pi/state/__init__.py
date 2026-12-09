"""The per-area stores behind :class:`flightdeck_pi.app_state.AppState` (ADR-0042).

Each module here owns one area of the shared state:

* ``gnss``      - the GNSS fix and the receiver serial counters
* ``broadcast`` - TCP broadcast counters
* ``recording`` - the recording session (device, file, bytes, failures)
* ``sensors``   - IMU attitude, fused AHRS and ADS-B traffic
* ``nav``       - flight plan, VNAV profile, reference bugs, flight director
* ``modes``     - live / simulator / playback and their readouts

All stores share **one** ``threading.Lock`` created by ``AppState``, so
``AppState.snapshot()`` can copy every area in a single, consistent step.
Each mutator takes that lock for a tiny critical section and never does I/O.
Import the stores through ``flightdeck_pi.app_state``; this package only
holds the implementation.
"""
