# 02 · Development

How to set up, run the checks, and contribute changes. No GNSS hardware is
needed — the package imports and the tests run on macOS or Linux.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
python scripts/run_dev.py --port 9000   # UI with no serial port: use Simulator / Playback
```

For real hardware on a laptop, copy `config/config.dev.example.yaml` to
`config/config.dev.yaml` (gitignored) and run
`flightdeck-pi --config config/config.dev.yaml`. The rules every change must
keep are in [DESIGN-INVARIANTS.md](DESIGN-INVARIANTS.md); the contributor guide is
[CONTRIBUTING.md](../CONTRIBUTING.md).

## Module map

A quick orientation (full data-flow in [01-architecture.md](01-architecture.md);
config keys in [03-config-reference.md](03-config-reference.md)):

- **Pure models / math (no I/O):** `parser`, `nmea_model` (GNSS), `imu_model`
  (`$PCHRA`), `adsb_model` (dump1090 `aircraft.json`), plus the flight-plan and
  fusion math — `navigation` (+ `nav_model` types, `geodesy` maths), `navdb`,
  `routes`, `gps_kinematics`, `ahrs_fusion`.
  Each has a sibling `test_*` that pins behaviour from descriptive inputs.
- **Shared state:** `app_state` — the one lock-guarded rendezvous. Writers call
  the per-area store (`state.gnss`, `state.recording`, `state.nav`, … in `state/`,
  ADR-0042); `snapshot()` is the only read API, and it carries per-sensor last-rx timestamps for the
  `connection.{gps,imu,adsb}` liveness flags.
- **Thread workers (`StoppableThread` + `Watchdog`, in `threads.py`):**
  `serial_reader`, `logger`, `broadcaster`, and the optional `imu_serial_reader`,
  `imu_logger`, `adsb_reader`. Serial factories: `serial_port`, `imu_serial_port`.
- **Operating modes (off the data path):** `mode_controller`, `sim/`,
  `playback/`, `ingest` — pause the live readers and drive the UI from a synthetic
  source (Simulator / Playback), never writing to the log queue or broadcaster.
- **Web (off the data path):** `web/app.py` (REST + WebSocket), `web/serializers/`
  (snapshot → JSON per state area), `storage`, `config/` (`schema` + `loader`),
  `events`; `main.py` wires it together via the app lifespan.
- **Frontend (`web/static/`):** plain `<script>` files loaded in order by
  `index.html` (ADR-0044):
  - shared: `util.js` (escape, storage, polling, `download`), `geo.js` (great-circle
    maths), `icons.js` (inline SVG action icons), `export-formats.js` (GPX/KML/CSV);
  - shell: `app.js` (boot + Export dialog), `ws.js` (socket + NO DATA flag),
    `status-pane.js` (Status pane, controls, REST), `dashboard.js` (split panes);
  - panes: `map-tab.js`/`layers.js`/`overlays.js`/`map-rotate.js` (map),
    `pfd-tab.js` + `pfd-draw.js` (EADI/EHSI), `flightplan-tab.js` (FPL),
    `imu-tab.js` (readout), `traffic.js`/`terrain.js`/`alerts.js` (traffic + terrain
    advisories), `mode-panel.js`/`sim-panel.js`/`playback-bar.js` (mode controls).
  - styles: `css/*.css`, one file per pane, linked in a fixed order.
  Live only — no mock.
- **Deployment:** `scripts/{install,setup-hotspot,setup-adsb}.sh`, the
  `build-{navdata,terrain,chart-tiles}` builders, `deploy/*`.

For the full data-path trace and the web-layer feature map, see
[01-architecture.md](01-architecture.md).

## The checks (what CI runs)

```bash
pytest -q          # tests
ruff check .       # lint
ruff format --check .   # formatting
mypy               # strict type checking (config in pyproject.toml)

# Web UI (JS/CSS) — dev-only tooling, needs Node 20+ (ADR-0041)
npm ci                 # once: installs ESLint + Prettier into node_modules/
npm run lint           # ESLint
npm run format:check   # Prettier (npm run format rewrites the files)
```

The UI is plain `<script>` files with no bundler. Each module publishes one
global (e.g. `MapTab`) for the modules loaded after it; a new module's global
must be added to the list in `eslint.config.mjs`.

CI runs the suite on a matrix of **`ubuntu-latest` + `macos-latest` × Python
3.11 / 3.12 / 3.13** for every push and pull request; lint, `mypy --strict`, and
the coverage gate run once on the canonical Linux/3.11 cell, and a separate
`web-lint` job runs ESLint and Prettier (`.github/workflows/ci.yml`). Keep them all green.

## Testing rules

- Tests run on macOS and Linux with **no hardware**.
- A test that needs a serial port uses stdlib `pty.openpty()` for a loopback —
  no `socat`, no external tools.
- Tests never write outside a `tmp_path` fixture (no `./logs/` pollution).
- Tests double as documentation: use descriptive names and a one-line docstring
  saying what behavior each test pins down.

## Change-flow (mandatory)

Every code change follows this, no exceptions:

1. `gh issue create` describing the change.
2. New feature branch off `main` — never commit to `main` directly.
3. Patch-bump `version` in `pyproject.toml` **and** `__version__` in
   `flightdeck_pi/__init__.py` (a test enforces they match).
4. Update docs: `CHANGELOG.md` (always), the relevant `docs/*.md`, and an ADR
   if the change is architectural.
5. Commit referencing the issue (`Refs #N` / `Closes #N`).
6. Push and open a PR linking the issue with `Closes #N`.
7. Never `--no-verify`; never push to `main` directly; never amend a published
   commit.

If a PR genuinely needs no doc change, say so explicitly in its description.

## Code style

Write for a junior developer to maintain: small single-responsibility functions,
explicit names, readable over terse, full type annotations, and comments that
explain *why* (referencing ADRs for operational choices). Each thread worker is
one small class with a `run()` loop.
