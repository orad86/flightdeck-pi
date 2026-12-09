#!/usr/bin/env python3
"""Dev launcher: run the app in SIMULATOR mode with no hardware.

A no-hardware way to click around the Map / PFD / flight director / FPL locally. It
mirrors ``flightdeck_pi.main.main`` but forces ``modes.default = simulator`` so the
sim aircraft is live from the first second; fly it with the Simulator panel.

Not part of the shipped package — a developer convenience only. Logging/state go to a
throwaway temp dir, never the real logs. The synthetic demo flight
(``samples/demo-flight.nmea``) is copied in, so Playback has a recording to replay.
Usage::

    python scripts/run_dev.py            # http://127.0.0.1:8099
    python scripts/run_dev.py --port 9000
    GNSS_DEV_PORT=9000 python scripts/run_dev.py

Ctrl-C to stop.
"""

from __future__ import annotations

import argparse
import os
import shutil
import tempfile
from dataclasses import replace
from pathlib import Path

import uvicorn

from flightdeck_pi.config import default_config
from flightdeck_pi.main import (
    build_runtime,
    build_state,
    configure_logging,
)
from flightdeck_pi.web.app import create_app


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the app in simulator mode")
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("GNSS_DEV_PORT", "8099")),
        help="port to serve on (default 8099, or $GNSS_DEV_PORT)",
    )
    parser.add_argument("--host", default="127.0.0.1", help="host to bind (default 127.0.0.1)")
    args = parser.parse_args()

    log_listener = configure_logging()

    # Throwaway logging/state so a dev run never touches the real logs.
    dev_dir = Path(tempfile.gettempdir()) / "flightdeck-pi-dev"
    dev_dir.mkdir(exist_ok=True)
    base = default_config()
    config = replace(
        base,
        logging=replace(
            base.logging,
            internal_dir=str(dev_dir / "logs"),
            external_mount=str(dev_dir / "usb"),
            state_file=str(dev_dir / "state.json"),
            # The dev "USB drive" is a plain folder, not a mount point.
            external_require_mount=False,
        ),
        modes=replace(base.modes, enabled=True, default="simulator"),
        web=replace(base.web, host=args.host, port=args.port),
    )
    # Give Playback something to replay out of the box (never overwrite a copy).
    demo = Path(__file__).resolve().parents[1] / "samples" / "demo-flight.nmea"
    logs = Path(config.logging.internal_dir)
    logs.mkdir(parents=True, exist_ok=True)
    if demo.is_file() and not (logs / demo.name).exists():
        shutil.copyfile(demo, logs / demo.name)

    url = f"http://{args.host}:{args.port}"
    print("\n  FlightDeck Pi — SIMULATOR mode")
    print(f"  → {url}   Ctrl-C to stop.\n")

    state = build_state(config)
    runtime = build_runtime(config, state)
    app = create_app(config, state, pipeline=runtime, mode_controller=runtime.mode_controller)
    try:
        uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    finally:
        log_listener.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
