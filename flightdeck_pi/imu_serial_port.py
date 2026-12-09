"""Open the RSX-UM7 IMU serial port (pyserial), with auto-detection.

Threading role: none — a small factory the ImuSerialReader calls to (re)open
its port. Auto-detection is deliberately separate from GPS autodetect:

  GPS (F9P, CDC-ACM)  → /dev/ttyACM* (Linux) / /dev/cu.usbmodem* (macOS)
  IMU (UM7, FTDI)     → /dev/ttyUSB* (Linux) / /dev/cu.usbserial-* (macOS)

Using ``serial.tools.list_ports`` means we never hard-code a path and the
two devices are reliably distinguished even when both are present.
"""

from __future__ import annotations

from flightdeck_pi.config import ImuSerialConfig
from flightdeck_pi.events import EventCode, emit_event
from flightdeck_pi.imu_serial_reader import ImuPort


def open_imu_serial(config: ImuSerialConfig) -> ImuPort:
    """Open the configured (or auto-detected) IMU serial port. Raises OSError on failure."""
    import serial  # lazy: only needed when actually opening hardware

    port = config.port
    if port == "auto":
        detected = autodetect_imu_port()
        if detected is None:
            raise OSError("no IMU serial port found (set imu_serial.port explicitly)")
        emit_event(EventCode.PORT_AUTODETECT, port=detected, device="imu")
        port = detected

    opened: ImuPort = serial.Serial(port, baudrate=config.baud, timeout=config.read_timeout_s)
    return opened


def autodetect_imu_port() -> str | None:
    """Return the most likely RSX-UM7 device path, or None if nothing suitable is found.

    The UM7 uses an FTDI FT232R chip — never a CDC-ACM device. On macOS it
    enumerates as ``/dev/cu.usbserial-*``; on Linux as ``/dev/ttyUSB*`` (not
    ``ttyACM*`` which belongs to the F9P).
    """
    from serial.tools import list_ports

    ports = list(list_ports.comports())
    # macOS: FTDI chip shows as usbserial (distinct from usbmodem which is the F9P).
    for info in ports:
        if "usbserial" in info.device:
            return str(info.device)
    # Linux: FTDI shows as ttyUSB* — but skip ttyACM* which is the F9P.
    for info in ports:
        if "ttyUSB" in info.device and "ACM" not in info.device:
            return str(info.device)
    return None
