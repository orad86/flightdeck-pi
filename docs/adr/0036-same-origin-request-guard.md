# ADR-0036 · Same-origin request guard (no login, but no cross-site writes)

**Status:** Accepted · amended 2026-12-08 (IP-literal hosts, flight-log marks removed) · **Date:** 2026-12-08
**Supersedes:** ADR-0011 §1 (only the "no CSRF protection" part; still no authentication).
**Builds on:** ADR-0004 (web off the data path), ADR-0011 (single-user trust model).

## Context

ADR-0011 made the hotspot's WPA2 the security boundary and deliberately added no CSRF
protection. A review before the open-source release found a hole in that model: it considered
*clients on the access point*, but not *pages the pilot's own browser loads*. An iPad on the
hotspot often also has cellular data, so any page it opens (an ad, a link) can send requests to
`http://192.168.4.1:8080`:

- FastAPI parses a POST body with **no `Content-Type` as JSON**, so a `fetch(..., {mode:
  "no-cors"})` "simple request" reaches the JSON endpoints without a CORS preflight.
- `POST /api/mode {"mode":"simulator"}` pauses the live readers, which **stops recording and the
  NMEA broadcast in flight**. Other endpoints stop logging, change navigation or delete files.
- Browsers apply no same-origin policy to WebSockets, so any page could also stream `/ws`
  (live position, route, traffic).
- With no Host check, DNS rebinding could make a foreign site same-origin with the device.

The same review found a stored XSS (map-waypoint `color`/`symbol` rendered as HTML), upload gaps
(the disk floor checked only before streaming; an import silently overwriting a recording,
including the live one), and unbounded request bodies.

## Decision

Still **no login** (ADR-0011 stands for authentication). Add a small, dependency-free guard in
`web/security.py` plus targeted fixes:

1. **Same-origin writes.** `POST/PUT/PATCH/DELETE` whose `Origin` (or, when absent, `Referer`)
   is not the request's own `Host` get **403**. `Origin: null` counts as foreign. Requests with
   neither header (curl, scripts, AI agents) are unaffected, so the shared command path for humans
   and agents (ADR-0010/0011) is unchanged.
2. **JSON bodies.** A `POST` with a body must be `application/json` (else **415**). The
   CORS-"simple" types are exactly what a cross-site form or no-cors fetch can send.
3. **Trusted hosts.** Starlette's `TrustedHostMiddleware` with `web.allowed_hosts` (default
   `localhost`, `127.0.0.1`, `*.local`) plus `hotspot.gateway_ip`; anything else gets **400**.
   *Amendment:* a `Host` that is a bare IP address (v4 or v6, with or without a port) skips
   the list. DNS rebinding needs a hostname the attacker controls, so an IP literal can't
   come from it; the user typed the address. This lets the UI work by IP on any network.
4. **WebSocket origin.** `/ws` is closed before accept (HTTP 403) for a foreign `Origin`.
5. **Body cap.** Non-upload request bodies are capped at 8 MiB (**413**), including chunked bodies.
   The streaming upload routes keep their own caps.
6. **Uploads.** One helper (`web/uploads.py`) streams uploads to disk atomically and **re-checks the
   free-space floor every 8 MiB** (**507**). A recording import never overwrites an existing
   file (**409**). Playback reads recordings line by line.
7. **No stored XSS.** `PUT /api/objects` accepts `symbol` only from the editor's fixed set and
   `color` only as `#rrggbb` (**422**); `layers.js` escapes both anyway.
8. *(Removed with the flight log, ADR-0045.)* Flight-log marks were flattened to one line so a
   note couldn't forge timeline entries.

## Consequences

- A page the pilot happens to open can no longer change device state or read telemetry.
- Operators reaching the UI by a hostname other than `localhost` or an `*.local` mDNS name must
  add it to `web.allowed_hosts` (or set `"*"` to disable the check). Any IP address works.
- Non-browser automation is unaffected. A browser-based tool hosted elsewhere is refused, which
  is intended.
