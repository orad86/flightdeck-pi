"""Entrypoint: build the pipeline + web app and run the server.

Threading role: the main thread. It constructs the shared ``AppState``, the
queues, and the three data-path workers, then hands them to the FastAPI app as a
``pipeline`` so they start with the server and stop with it. Uvicorn runs the
asyncio web layer; the data path runs in its own threads alongside.

Shutdown order is the important part: stop the reader first (no new data), then
the broadcaster, and the **logger last** so it drains everything to disk.

If a critical worker dies (ADR-0039) the watchdog triggers :class:`FatalExit`: the
same graceful shutdown runs, then the process exits with code 70 so systemd's
``Restart=on-failure`` brings the service back.
"""

from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import queue
import signal
import threading
from collections.abc import Callable
from pathlib import Path
from queue import Queue

import uvicorn

from flightdeck_pi import storage
from flightdeck_pi.adsb_reader import AdsbReader
from flightdeck_pi.app_state import AppState
from flightdeck_pi.broadcaster import Broadcaster
from flightdeck_pi.config import AppConfig, ConfigError, default_config, load_config
from flightdeck_pi.events import EventCode, emit_event
from flightdeck_pi.imu_logger import ImuLogger
from flightdeck_pi.imu_serial_port import open_imu_serial
from flightdeck_pi.imu_serial_reader import ImuSerialReader
from flightdeck_pi.logger import Logger
from flightdeck_pi.mode_controller import ModeController
from flightdeck_pi.playback.engine import PlaybackEngine
from flightdeck_pi.serial_port import open_serial
from flightdeck_pi.serial_reader import SerialReader
from flightdeck_pi.sim.engine import SimEngine
from flightdeck_pi.threads import StoppableThread, Watchdog
from flightdeck_pi.web.app import create_app

_LOG = logging.getLogger("flightdeck_pi")

# How long the logger may go without a heartbeat before the watchdog flags it.
# The logger loop wakes at least every 0.5s; 15s is well clear of that yet
# catches a real hang (e.g. a blocked fsync on a yanked USB drive).
_LOGGER_STALL_AFTER_S = 15.0
# Exit code after a critical worker died: EX_SOFTWARE from sysexits.h. Any
# non-zero code makes systemd's Restart=on-failure restart the service.
EXIT_WORKER_DIED = 70
# If the graceful shutdown after a worker death hangs (e.g. a final fsync blocked
# on a dead USB drive), exit anyway after this long so systemd can restart us.
_FATAL_EXIT_GRACE_S = 30.0


class FatalExit:
    """Turns "a critical worker died" into a clean process exit (ADR-0039).

    Called by the watchdog thread. It sends SIGTERM to this process, so Uvicorn
    runs its normal graceful shutdown (the lifespan stops the pipeline and the
    logger drains to disk), and ``main`` then returns :data:`EXIT_WORKER_DIED`.
    A daemon timer is the safety net if that shutdown never finishes.
    Restarting the whole process is simpler and more reliable than rebuilding one
    thread in place: every queue, file and socket starts fresh.
    """

    def __init__(
        self,
        *,
        kill: Callable[[int, int], None] = os.kill,
        exit_now: Callable[[int], None] = os._exit,
        grace_s: float = _FATAL_EXIT_GRACE_S,
    ) -> None:
        self._kill = kill
        self._exit_now = exit_now
        self._grace_s = grace_s
        self.worker: str | None = None  # name of the worker that died, once triggered

    def __call__(self, worker_name: str) -> None:
        if self.worker is not None:
            return  # already shutting down
        self.worker = worker_name
        _LOG.critical("critical worker %r died; restarting the service", worker_name)
        timer = threading.Timer(self._grace_s, self._exit_now, args=(EXIT_WORKER_DIED,))
        timer.daemon = True
        timer.start()
        self._kill(os.getpid(), signal.SIGTERM)


class Runtime:
    """Owns the data-path threads and starts/stops them in the right order."""

    def __init__(
        self,
        reader: SerialReader,
        logger: Logger,
        broadcaster: Broadcaster,
        *,
        imu_reader: ImuSerialReader | None = None,
        imu_logger: ImuLogger | None = None,
        adsb_reader: AdsbReader | None = None,
        watchdog: Watchdog | None = None,
        sim_engine: SimEngine | None = None,
        playback_engine: PlaybackEngine | None = None,
        mode_controller: ModeController | None = None,
        default_mode: str = "live",
        fatal_exit: FatalExit | None = None,
    ) -> None:
        self.fatal_exit = fatal_exit if fatal_exit is not None else FatalExit()
        self._reader = reader
        self._logger = logger
        self._broadcaster = broadcaster
        self._imu_reader = imu_reader
        self._imu_logger = imu_logger
        self._adsb_reader = adsb_reader
        self._watchdog = watchdog
        self._sim_engine = sim_engine
        self._playback_engine = playback_engine
        self._mode_controller = mode_controller
        self._default_mode = default_mode

    @property
    def mode_controller(self) -> ModeController | None:
        """The mode controller (None when modes are disabled) — for the web layer."""
        return self._mode_controller

    def start(self) -> None:
        # Engage the configured mode first (ADR-0014): this only flips the workers'
        # pause flags and sets AppState.mode — it starts no threads — so each worker
        # then starts already in the right state (e.g. a paused reader in Simulator
        # never briefly opens the port).
        if self._mode_controller is not None:
            self._mode_controller.apply_default(self._default_mode)
        # Start sinks before sources so nothing is produced with nowhere to go.
        self._broadcaster.start()
        self._logger.start()
        if self._imu_logger is not None:
            self._imu_logger.start()
        self._reader.start()
        if self._imu_reader is not None:
            self._imu_reader.start()
        # ADS-B is display-only (no sink to start first); safe to start last.
        if self._adsb_reader is not None:
            self._adsb_reader.start()
        # Simulator + Playback engines: sources like the readers, but they write
        # only to AppState (never the logger/broadcaster). Each starts parked
        # unless the mode controller just activated it.
        if self._sim_engine is not None:
            self._sim_engine.start()
        if self._playback_engine is not None:
            self._playback_engine.start()
        # Watchdog last: it only observes the workers it is given.
        if self._watchdog is not None:
            self._watchdog.start()
        emit_event(EventCode.STARTUP)

    def stop(self) -> None:
        # Stop all readers first (no new data entering the queues).
        self._reader.request_stop()
        self._reader.join()
        if self._imu_reader is not None:
            self._imu_reader.request_stop()
            self._imu_reader.join()
        if self._adsb_reader is not None:
            self._adsb_reader.request_stop()
            self._adsb_reader.join()
        # The mode engines are sources too (write only to AppState); stop them
        # with the readers. request_stop releases them even if paused (ADR-0014).
        if self._sim_engine is not None:
            self._sim_engine.request_stop()
            self._sim_engine.join()
        if self._playback_engine is not None:
            self._playback_engine.request_stop()
            self._playback_engine.join()
        # Stop the watchdog before the logger drains: the shutdown drain loop
        # intentionally doesn't heartbeat, so a watchdog left running could
        # false-alarm during a long final flush.
        if self._watchdog is not None:
            self._watchdog.request_stop()
            self._watchdog.join()
        # Broadcaster can close now.
        self._broadcaster.stop()
        # Loggers last — both must drain their queues before the process exits. The
        # IMU logger goes first: in unified mode it feeds the GNSS logger's queue.
        if self._imu_logger is not None:
            self._imu_logger.request_stop()
            self._imu_logger.join()
        self._logger.request_stop()
        self._logger.join()
        emit_event(EventCode.SHUTDOWN)


def build_runtime(config: AppConfig, state: AppState) -> Runtime:
    """Construct the queues and workers from config + shared state.

    IMU pipeline is optional: if ``imu_serial.enabled`` is false, no IMU
    threads are created and the app starts cleanly without IMU hardware.

    With the IMU enabled, its raw sentences always go to the ``ImuLogger``, which
    routes each one by the live IMU log mode (the UI can switch it mid-session):
    unified hands it on to the GPS ``raw_log_queue`` (one .nmea file); separate
    writes a .pchr twin named after the session's .nmea.
    """
    raw_log_queue: Queue[bytes] = Queue()  # unbounded: the logger never drops
    broadcaster = Broadcaster(config.broadcast, state)
    logger = Logger(config.logging, state, raw_log_queue)
    reader = SerialReader(
        config.serial,
        config.filters,
        state,
        raw_log_queue,
        broadcaster,
        open_port=lambda: open_serial(config.serial),
    )

    imu_reader: ImuSerialReader | None = None
    imu_logger: ImuLogger | None = None

    if config.imu_serial.enabled:
        imu_raw_queue: Queue[bytes] = Queue()
        imu_logger = ImuLogger(config.logging, state, imu_raw_queue, raw_log_queue)
        imu_reader = ImuSerialReader(
            config.imu_serial,
            state,
            imu_raw_queue,
            open_port=lambda: open_imu_serial(config.imu_serial),
            fusion=config.imu_fusion,
        )

    # ADS-B is optional and display-only: poll dump1090 when enabled.
    adsb_reader = AdsbReader(config.adsb, state) if config.adsb.enabled else None

    # Operating modes (ADR-0014): when enabled, build the Simulator engine and the
    # ModeController that pauses the live readers / activates the engine per mode.
    # Disabled keeps today's behavior exactly (Live only, no extra threads).
    sim_engine: SimEngine | None = None
    playback_engine: PlaybackEngine | None = None
    mode_controller: ModeController | None = None
    if config.modes.enabled:
        sim_engine = SimEngine(state, config.modes.simulator)
        playback_engine = PlaybackEngine(state, config.modes.playback)
        source_readers: list[StoppableThread] = [reader]
        if imu_reader is not None:
            source_readers.append(imu_reader)
        if adsb_reader is not None:
            source_readers.append(adsb_reader)
        mode_controller = ModeController(
            state,
            readers=source_readers,
            sim_engine=sim_engine,
            playback_engine=playback_engine,
        )

    # The watchdog (ADR-0039):
    # * stall check on the logger, the thread that must never block. A hung fsync
    #   would silently grow the unbounded queue (EVT_WORKER_STALL);
    # * death check on the integrity-critical workers: if one dies, recording or
    #   broadcast has stopped, so the process exits for systemd to restart it;
    # * death check, report only, on the display-only workers (IMU, ADS-B,
    #   simulator, playback), which must never disturb GNSS logging (ADR-0007).
    fatal_exit = FatalExit()
    optional: list[StoppableThread] = [
        worker
        for worker in (imu_reader, imu_logger, adsb_reader, sim_engine, playback_engine)
        if worker is not None
    ]
    watchdog = Watchdog(
        [logger],
        stall_after_s=_LOGGER_STALL_AFTER_S,
        critical=[reader, logger, broadcaster],
        optional=optional,
        on_fatal=fatal_exit,
    )

    return Runtime(
        reader,
        logger,
        broadcaster,
        imu_reader=imu_reader,
        imu_logger=imu_logger,
        adsb_reader=adsb_reader,
        watchdog=watchdog,
        sim_engine=sim_engine,
        playback_engine=playback_engine,
        mode_controller=mode_controller,
        default_mode=config.modes.default if config.modes.enabled else "live",
        fatal_exit=fatal_exit,
    )


def build_state(config: AppConfig) -> AppState:
    """Create AppState. The persisted choice sets the device; recording-on-boot
    is governed by ``logging.autostart`` (ADR-0005), not the last on/off."""
    persisted = storage.read_logging_state(config.logging.state_file)
    device = persisted[0] if persisted is not None else config.logging.default_device
    # The UI's IMU log choice wins over the config default once it has been made.
    imu_log_mode = storage.read_imu_log_mode(config.logging.state_file) or config.imu_logging.mode
    return AppState(device=device, enabled=config.logging.autostart, imu_log_mode=imu_log_mode)


def load_app_config(path: Path) -> AppConfig:
    """Load the config file if present, otherwise fall back to defaults."""
    if path.is_file():
        config = load_config(path)
        emit_event(EventCode.CONFIG_LOADED, path=str(path))
        return config
    _LOG.warning("config file %s not found; using defaults", path)
    return default_config()


def configure_logging() -> logging.handlers.QueueListener:
    """Route all logging through a non-blocking queue, off the data path.

    ``emit_event`` is called from the reader/logger/broadcaster threads. With a
    plain StreamHandler a slow or backed-up stderr would block whichever data
    thread is logging — and a blocked *reader* means dropped serial bytes at the
    source. A ``QueueHandler`` only does a non-blocking ``put`` onto an unbounded
    queue; a single ``QueueListener`` thread does the actual (possibly slow)
    write. Returns the listener so the caller can stop it on shutdown.
    """
    log_queue: queue.SimpleQueue[logging.LogRecord] = queue.SimpleQueue()
    stream = logging.StreamHandler()
    stream.setFormatter(logging.Formatter("%(message)s"))
    listener = logging.handlers.QueueListener(log_queue, stream, respect_handler_level=True)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(logging.handlers.QueueHandler(log_queue))
    listener.start()
    return listener


def main() -> int:
    """Console-script entrypoint. Returns a process exit code."""
    log_listener = configure_logging()
    parser = argparse.ArgumentParser(description="FlightDeck Pi + hotspot")
    parser.add_argument(
        "--config",
        default=os.environ.get("GNSS_CONFIG", "config.yaml"),
        help="path to config.yaml (defaults to ./config.yaml, then built-in defaults)",
    )
    args = parser.parse_args()

    try:
        config = load_app_config(Path(args.config))
    except ConfigError as exc:
        _LOG.error("configuration error: %s", exc)
        return 2

    state = build_state(config)
    runtime = build_runtime(config, state)
    app = create_app(config, state, pipeline=runtime, mode_controller=runtime.mode_controller)

    # Uvicorn runs the web layer and drives the app lifespan, which starts the
    # data-path threads on startup and stops them on shutdown (Ctrl-C / SIGTERM).
    try:
        uvicorn.run(app, host=config.web.host, port=config.web.port, log_level="info")
    finally:
        log_listener.stop()  # flush and stop the logging sink thread
    if runtime.fatal_exit.worker is not None:
        return EXIT_WORKER_DIED  # non-zero: systemd restarts the service
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
