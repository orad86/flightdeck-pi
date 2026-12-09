"""Open the real F9P serial port (pyserial), with auto-detection.

Threading role: none — a small factory the SerialReader calls to (re)open its
port. pyserial is imported lazily so the rest of the package (and the test
suite) need not touch hardware or the serial library to import.

Auto-detection mirrors the field reality: the F9P shows up as a USB CDC-ACM
device (``/dev/ttyACM*``); failing that, we take the first USB serial port. An
operator can always pin an explicit path in the config.
"""

from __future__ import annotations

from flightdeck_pi.config import SerialConfig
from flightdeck_pi.events import EventCode, emit_event
from flightdeck_pi.serial_reader import SerialPort


def open_serial(config: SerialConfig) -> SerialPort:
    """Open the configured (or auto-detected) serial port. Raises OSError on failure."""
    import serial  # lazy: only needed when actually opening hardware

    port = config.port
    if port == "auto":
        detected = autodetect_port()
        if detected is None:
            raise OSError("no serial port found (set serial.port explicitly)")
        emit_event(EventCode.PORT_AUTODETECT, port=detected)
        port = detected

    # timeout makes read() return b"" when idle, so the reader stays responsive.
    opened: SerialPort = serial.Serial(port, baudrate=config.baud, timeout=config.read_timeout_s)
    return opened


def autodetect_port() -> str | None:
    """Return the most likely F9P device path, or None if nothing suitable is found.

    The F9P enumerates as CDC-ACM on Linux (``/dev/ttyACM*``) and as a CDC
    modem on macOS (``/dev/cu.usbmodem*``). FTDI-based devices (``usbserial``,
    used by the IMU) are deliberately excluded from the GPS picker.
    """
    from serial.tools import list_ports

    ports = list(list_ports.comports())
    # Linux: F9P enumerates as CDC-ACM.
    for info in ports:
        if "ACM" in info.device:
            return str(info.device)
    # macOS: F9P enumerates as CDC modem (usbmodem). Skip FTDI usbserial (the IMU).
    for info in ports:
        if "usbmodem" in info.device:
            return str(info.device)
    # Fallback: first USB device that isn't an FTDI usbserial (that's the IMU).
    for info in ports:
        dev = info.device
        if ("USB" in dev or "usb" in dev) and "usbserial" not in dev:
            return str(dev)
    return None
