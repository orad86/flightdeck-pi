# ADR-0041 · Dev-only JavaScript lint and format tooling

**Status:** Accepted · **Date:** 2026-12-08
**Relates to:** design invariant 9 (lean runtime dependencies).

## Context

The web UI is about 9 000 lines of plain JavaScript with no lint, no formatter and no
tests, while the Python side has ruff, `mypy --strict` and pytest. The pre-release review
flagged this as the biggest gap for junior maintainers: inconsistent formatting, over-long
lines, and nothing to catch an undefined name or a typo before it reaches the Pi.

Invariant 9 limits **runtime** dependencies to pyserial, PyYAML, FastAPI and Uvicorn. It
says nothing about developer tooling, but adding Node to a Python project deserves a
recorded decision.

## Decision

- A **dev-only** `package.json` (`private: true`) with ESLint 9 (`@eslint/js` recommended
  rules) and Prettier 3, pinned by `package-lock.json`. `node_modules/` is gitignored.
- `eslint.config.mjs` treats each UI file as a classic script and declares the globals the
  modules share (one per module, e.g. `MapTab`, plus Leaflet's `L`). Vendored code is
  ignored.
- Prettier formats `web/static/**/*.{js,css}` (100 columns, double quotes, trailing commas).
  `index.html` is left out, because reformatting HTML can change inline whitespace and so
  the layout.
- CI runs both in a separate `web-lint` job. Dependabot keeps the tooling updated.
- **No build step and no bundler.** The Pi serves the files exactly as committed; Node is
  never installed on the device.

## Consequences

- JS/CSS changes get the same automatic checks as Python.
- Contributors who touch the UI need Node 20+ locally (`npm ci`); Python-only
  contributors don't.
- A new UI module must add its global to `eslint.config.mjs`.
- Converting to ES modules (explicit imports instead of shared globals) is left as a
  post-release follow-up.
