# ADR-0045 · Remove the derived flight log

**Status:** Accepted · **Date:** 2026-12-08
**Supersedes:** [ADR-0021](0021-flight-log-markdown-sidecar.md) (derived flight log in a
per-session markdown sidecar).

## Context

ADR-0021 added a rule-based detector that labelled flight phases and unusual events into a
`<session>.flight.md` file beside each recording, with a **Log** pane to read it and add
notes. It was built as the deterministic core of the AI copilot, which ADR-0035 already
removed from the public release. After the first live test on the Pi, the operator asked
for the Log tab and everything behind it to go: it added a pane, a background task, an
extra file per session and a config section without being used.

## Decision

Remove it completely:

- the `flightdeck_pi/flightlog/` package and the web layer's detector task;
- the `/api/flightlog/*` router and its request model;
- the **Log** pane (`flightlog-tab.js`, `css/flightlog.css`) and its dashbar toggle;
- the `flightlog:` config section and the `.flight.md` storage helpers;
- `docs/70-flight-log.md` and the flight-log tests.

The config loader ignores sections it doesn't know, so a config that still has a
`flightlog:` block keeps loading. `.flight.md` files already on a device are left alone;
they're plain text the operator can delete.

## Consequences

- One background task fewer in the web layer and no per-session markdown writes.
- Phase labelling, if it comes back, starts from a new ADR. ADR-0021's history stays as the
  record of what was tried.
