"""The AdsbReader thread: poll dump1090's ``aircraft.json`` for live traffic.

Threading role: one thread, deliberately **off** the recording data path — ADS-B
is display-only (ADR-0007), so it never touches the log queue and a failure here
can never affect logging or broadcast. It polls the dump1090 HTTP JSON snapshot
at a fixed interval, folds the parsed aircraft into ``AppState``, and lets the
state go stale on errors so the UI hides the ADS-B tile.

No new dependency: the poll uses the stdlib ``urllib`` (lean-deps rule). The
``fetch`` callable is injectable so tests drive the loop without a network.

Failure mode: never raises out of ``run``; a poll error is counted
(rate-limited) and retried on the next tick, leaving the state to age out.
"""

from __future__ import annotations

import time
import urllib.error
import urllib.request
from collections.abc import Callable

from flightdeck_pi._util import RateLimiter
from flightdeck_pi.adsb_model import parse_aircraft_json
from flightdeck_pi.app_state import AppState
from flightdeck_pi.config import AdsbConfig
from flightdeck_pi.events import EventCode, emit_event
from flightdeck_pi.threads import StoppableThread

# A no-arg callable returning the raw aircraft.json bytes (injected in tests).
Fetch = Callable[[], bytes]

# Upper bound on a single aircraft.json read (dump1090 snapshots are well under
# 1 MiB; this just stops a misbehaving endpoint from exhausting memory).
_MAX_RESPONSE_BYTES = 8 * 1024 * 1024


class AdsbReader(StoppableThread):
    def __init__(
        self,
        config: AdsbConfig,
        state: AppState,
        *,
        fetch: Fetch | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        super().__init__(name="adsb-reader")
        self._config = config
        self._state = state
        self._url = f"http://{config.host}:{config.port}{config.path}"
        self._fetch = fetch if fetch is not None else self._http_fetch
        self._clock = clock
        # Don't flood the event log when dump1090 is down for a while.
        self._error_limiter = RateLimiter(5.0, clock=clock)

    def run(self) -> None:
        """Poll, parse, and update state until asked to stop."""
        while not self.stopping:
            # Park while paused so Simulator owns the traffic tile (and Playback
            # leaves it empty) without the live poller fighting it (ADR-0014).
            if self.paused:
                self._wait_while_paused()
                continue
            try:
                payload = self._fetch()
                aircraft = parse_aircraft_json(payload, max_aircraft=self._config.max_aircraft)
                self._state.sensors.update_adsb(aircraft, ts_monotonic=self._clock())
            except (urllib.error.URLError, OSError, TimeoutError, ValueError) as exc:
                # dump1090 down / unreachable / bad response: count (rate-limited)
                # and let the ADS-B state age out — the UI hides the tile after
                # adsb.stale_timeout_s. ADS-B is display-only, so this is benign.
                if self._error_limiter.allow():
                    emit_event(EventCode.PORT_RECONNECT, device="adsb", error=str(exc))
            if self._sleep_or_stop(self._config.poll_interval_s):
                break

    def _http_fetch(self) -> bytes:
        """GET the aircraft.json snapshot with a short timeout.

        The URL is a fixed ``http://`` endpoint built from local config, not
        user input. The read is bounded (``_MAX_RESPONSE_BYTES``) so a runaway or
        misbehaving endpoint can't pull an unbounded body into memory.
        """
        with urllib.request.urlopen(self._url, timeout=self._config.request_timeout_s) as response:
            return bytes(response.read(_MAX_RESPONSE_BYTES))
