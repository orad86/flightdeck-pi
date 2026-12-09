# ADR-0034 · Activation flies Direct-To the first waypoint

**Status:** Accepted · **Date:** 2026-07-08
**Builds on:** ADR-0010 (pure nav math + shared command path), ADR-0011 (one command path),
ADR-0004 (off the recording path).

## Context

Activating a route built a `FlightPlan` with `active_leg=1` and `direct_to=False`, so the active
leg ran `points[0] → points[1]`. Guidance was therefore measured relative to the leg *between the
first two waypoints* — but the aircraft is almost never on that line at activation. The pilot (or
the copilot) expects a freshly activated route to guide them **to** its first waypoint from wherever
they are, exactly as a Direct-To does. The mechanism already existed (`make_direct_to` captures the
present position as a synthetic `PPOS` anchor with `direct_to=True`), but the activation paths did
not use it, and they had no access to the GPS fix in their signatures.

## Decision

**On activation, capture the present position and engage a Direct-To the first waypoint**, then
sequence down the route normally.

1. **Pure builder (`navigation.activate_route`).** Given the route points, an `approach` flag, and
   the present position `here = (lat, lon, alt_ft)` (or `None`), it prepends a `PPOS` anchor and
   returns a plan with `direct_to=True, active_leg=1` — so the active leg runs `PPOS → points[0]`.
   With `here=None` (no fix yet) it falls back to a plain `make_route` (no anchor). Pure, unit-tested.
   `compute_nav`/`sequence` already treat a `direct_to` plan as an ordinary multi-point plan, so once
   the aircraft reaches the first waypoint the route sequences on with no special-casing.

2. **Applied at the activation paths only.** The copilot's `build_flightplan` and `build_approach`
   (Direct-To the IAF), and the REST `POST /api/flightplan/load-route` and
   `POST /api/flightplans/{name}/activate`. The present position comes from the shared
   `serializers.present_position(gnss)` helper so every call site anchors identically. A departure
   (`build_departure`) is **excluded** — it starts at the runway, so a Direct-To to the departure end
   is meaningless.

3. **Editing is unchanged.** `PUT /api/flightplan` (the FPL editor's *Activate changes*) is an edit,
   not a fresh activation; re-anchoring on every apply would be wrong, so it keeps building the plan
   verbatim. The per-row **Direct-To** button is likewise untouched.

All of this is the web-layer command path, isolated from the recording data path (ADR-0004):
activation can never affect logging or broadcast.

## Consequences

- Loading/activating a route flies the aircraft to the route start, matching Direct-To semantics and
  pilot expectation. The Map + PFD show a Direct-To leg to the first waypoint (a `PPOS` anchor leads
  the plan, exactly as an ordinary Direct-To does).
- The FPL editor, when it mirrors an activated plan, shows the `PPOS` anchor as the first row — the
  same pre-existing behaviour as any Direct-To; not a regression introduced here.
- Fully testable with no model, network, or hardware (`tests/test_navigation.py`,
  `tests/test_copilot.py`, `tests/test_web.py`).

## Alternatives considered

- **A separate Direct-To overlay on top of the route** (not prepending `PPOS`). Rejected: it would
  duplicate the anchor mechanism `make_direct_to` already established and force `compute_nav` to learn
  a second representation. Prepending `PPOS` reuses the existing, tested convention.
- **Re-anchor on every `PUT`/edit too.** Rejected: editing an active plan is not a fresh activation;
  re-anchoring each apply would move the course line under the pilot mid-edit.
