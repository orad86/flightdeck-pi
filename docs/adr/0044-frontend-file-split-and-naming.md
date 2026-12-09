# ADR-0044 · Web UI split along clean seams; JS naming rules enforced

**Status:** Accepted · **Date:** 2026-12-08
**Keeps:** ADR-0017 (split-pane dashboard), ADR-0041 (dev-only JS tooling). The UI stays
plain global-namespace `<script>` files with no bundler; ES modules are post-release work.

## Context

The UI had grown a few large files: `style.css` (2491 lines), `pfd-tab.js` (1260),
`flightplan-tab.js` (961), `app.js` (780), `layers.js` (721). The same helpers were
copied between files: great-circle distance and bearing (four copies), `download()`
(three), GPX/KML/CSV writers (two). One-letter variable names were common.

## Decision

- **Split only where a file has a clean seam**: code that shares no private state with
  the rest of its file.
  - `pfd-draw.js` (`window.PfdDraw`): the PFD palette and stateless canvas primitives.
    `pfd-tab.js` keeps state, composition and controls.
  - `app.js` → `ws.js` (socket, NO DATA flag), `status-pane.js` (Status pane, controls,
    REST), `dashboard.js` (split panes). `app.js` keeps boot and the Export dialog.
  - `export-formats.js` (`window.ExportFormats`): every GPX/KML/CSV writer and the GPX
    reading helpers.
- **One copy of each shared helper**: `geo.js` for the great-circle maths; `util.js` for
  `download()`, `storageGet`/`storageSet` and `safe()`.
- **`style.css` → `css/*.css`**, one file per pane. The files were cut from the one sheet
  in order and are linked in that order, so the cascade is unchanged. The concatenation
  was checked to equal the old sheet.
- **Load order matters**: `util.js` and `geo.js` load first. `dashboard.js` reads its
  saved layout at load time, so it must come after `util.js`.
- **ESLint enforces naming**: `camelcase` (object keys exempt: they mirror the JSON) and
  `id-length` (minimum 2, with documented exceptions). Around 190 one-letter bindings
  were renamed with a scope-aware tool, so every reference changed with its binding.
- `flightplan-tab.js` stays one file. Its library and import/export code reads and
  writes the editor state directly, so a split would need a new internal API, not a cut.

## Consequences

- No visual or behaviour change. The headless-Chrome screenshots of every pane match,
  with no console or CSP errors.
- Adding a UI file means adding a `<script>` or `<link>` in the right place in
  `index.html`, plus its global in `eslint.config.mjs`.
- `flightplan-tab.js` (≈940 lines) remains the largest file. It is a candidate for the
  ES-module migration.
