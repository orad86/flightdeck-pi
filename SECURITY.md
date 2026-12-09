# Security policy

## Reporting a vulnerability

Please **don't open a public issue** for a security problem. Report it
privately on GitHub: open this repository's **Security** tab and choose
**Report a vulnerability**. Include what you found, how to reproduce it, and
the version (`pyproject.toml`) you tested.

You can expect an acknowledgement within a week. This is a spare-time project,
so fixes are made on a best-effort basis; you'll be told what is planned and
credited in the release notes unless you'd rather not be.

Only the latest release on `main` gets security fixes.

## Trust model

Knowing what the device does and doesn't defend against helps you judge a
finding:

- **The WiFi password is the boundary.** The device runs its own WPA2 access
  point. Anyone who has joined it is trusted to use the web UI: there is no
  login (ADR-0011).
- **Other web pages are not trusted.** The browser of someone on the access
  point may also load arbitrary websites. The app refuses state-changing
  requests from other origins, WebSocket connections from other origins, and
  unknown `Host` headers (DNS rebinding), and caps request sizes (ADR-0036).
  Every response carries a strict Content-Security-Policy and the usual hardening
  headers, so injected markup could not run script (ADR-0040).
- **The service runs unprivileged and sandboxed.** It runs as the `flightdeck`
  user under a systemd sandbox that leaves only its data directory, the USB
  logging drive and the charts folder writable (ADR-0038).
- **Recording must survive the web layer.** A crash or hang in the web layer
  must not stop logging or the NMEA broadcast (ADR-0004).

In scope: anything that lets a page outside the device, or a client without the
WiFi password, read or change device state; escaping the sandbox; making the
device stop recording; injecting content into the UI.

Out of scope: attacks that need the WiFi password, which by design gives full
use of the UI (although reports that make that safer are welcome); physical
access to the Pi.

## Not for navigation

This is not certified avionics. Wrong navigation, terrain or traffic output is
a bug worth reporting, but the software must never be relied on for safety of
flight. See [NOTICE](NOTICE).
