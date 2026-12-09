# ADR-0040 · Browser hardening and never-frozen telemetry

**Status:** Accepted · **Date:** 2026-12-08
**Builds on:** ADR-0036 (same-origin request guard). It adds a second layer and doesn't change 0036.

## Context

The pre-release review found three web-layer gaps:

1. **A NaN froze the UI.** `float("nan")` and `float("inf")` parse fine, so a damaged
   sentence could put NaN into the state. The WebSocket sent it as the bare `NaN`
   literal, which isn't JSON. The browser's `JSON.parse` threw, no instrument updated,
   and the page still said "live". A frozen display that looks live is a safety hazard.
2. **Background web tasks could die silently.** Leg auto-sequencing and the
   flight-log detector are `asyncio` tasks; one exception ended them for good.
3. **No browser security headers.** All markup is escaped, but there was no second
   line of defence if an escaping bug slipped through.

## Decision

- **Non-finite numbers never reach the browser.**
  - The NMEA, IMU and ADS-B parsers reject `nan`/`inf` like any other bad number.
  - The status payload goes through `serializers.finite_or_none` (non-finite → `null`) as a last line of defence.
  - The WebSocket serialises with `allow_nan=False`, so a missed value fails loudly in tests.
- **The UI never looks live when it isn't.**
  - The client keeps the last good frame if one fails to parse.
  - After **2 s** without a valid frame (socket down, server stuck or bad frames), each instrument pane (Status, Map, PFD) shows a red **NO DATA** flag like an avionics failure flag, dims, and the link indicator stops saying "live".
- **Supervised background tasks.** `web.app.supervise` logs a crash and restarts the task
  with backoff (1 s doubling to 30 s). Cancellation at shutdown passes straight through.
- **Security headers on every response** (`web/security.py: SecurityHeaders`, the outermost
  middleware, so rejections carry them too): a strict `Content-Security-Policy`
  (`script-src 'self'`, `object-src 'none'`, `frame-ancestors 'none'`; inline *styles* allowed
  because the UI and Leaflet use style attributes; `blob:` workers for the terrain decoder),
  plus `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`,
  `Cross-Origin-Opener-Policy: same-origin` and `X-Frame-Options: DENY`.

## Consequences

- A corrupt sentence costs at most the affected field, never the display.
- Any future inline `<script>` or `on…=` handler is blocked by the CSP. New UI code must
  live in `.js` files (it already does).
- Loading anything from another origin (a CDN font, a remote tile server) needs a CSP
  change and a new ADR; this fits the offline-first design anyway.
