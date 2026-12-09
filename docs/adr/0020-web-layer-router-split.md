# ADR-0020 · Split the web layer into routers + serializers + a store

**Status:** Accepted · **Date:** 2026-07-02

## Context

`web/app.py` grew to ~1,500 lines as the web-only features landed (flight-plan
navigation, OBS/approach, operating modes, saved-plan library, charts/overlays,
terrain/TCAS telemetry). It had become a single `create_app` factory nesting ~40
endpoint handlers plus a long tail of module-level serializers and flight-plan
persistence helpers. Nothing was wrong with the code *inside* — the web layer is
still strictly off the data path ([ADR-0004](0004-fastapi-off-the-data-path.md),
[ADR-0011](0011-web-trust-model.md)) — but one 1,500-line file is hard for a
junior to navigate, which is a stated project goal.

## Decision

Decompose the web layer into small single-responsibility modules. `web/app.py`
becomes a thin **assembler** (~130 lines): build one shared context, register the
lifespan, include the routers, mount the static frontend.

- **`web/models.py`** — the Pydantic request-body schemas (input validation only).
- **`web/serializers.py`** — the pure `snapshot → camelCase dict` functions.
- **`web/paths.py`** — filesystem path helpers + traversal-safe names + the
  durable `atomic_write_text`.
- **`web/flightplan_store.py`** — flight-plan persistence + route-document parsing.
- **`web/context.py`** — `AppContext`, a frozen bundle (config, state, navdb,
  routedb, CDI tuning, mode controller) passed into each router.
- **`web/routers/*.py`** — one `APIRouter` factory per domain: `status`,
  `logging_files`, `modes`, `flightplan`, `plan_library`, `map_assets`.

Dependencies are wired **explicitly** via `AppContext` (each router lists what it
uses through `ctx`), deliberately avoiding FastAPI's dependency-injection magic so
the data flow stays obvious to a new maintainer.

This is a pure, **behavior-preserving** refactor: the REST/WebSocket surface is
byte-for-byte identical (42 routes, same shapes), so the pre-existing
`tests/test_web.py` passes essentially unchanged — the proof the move is safe.

## Alternatives considered

- **Leave it as one file** — rejected: readability/maintainability was the whole
  point, and the file was only going to keep growing.
- **FastAPI `Depends()` injection** — rejected for now: it hides the wiring behind
  framework magic; the explicit `AppContext` is easier for a junior to trace.

## Consequences

- Each web module is < ~250 lines and single-purpose; "where is endpoint X" and
  "how does field Y reach the UI" are one-file questions.
- The pure serializers and the flight-plan store are now unit-testable in
  isolation, independent of the HTTP layer.
- Three helpers historically imported from `web.app` (`_status_payload`,
  `_safe_name`, `_iter_charts`) are re-exported there for compatibility.
- No behavior change and no data-path change — recording integrity is untouched.
