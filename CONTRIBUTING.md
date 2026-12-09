# Contributing

Thanks for helping. This project runs on a Raspberry Pi in an aircraft for
days at a time, so changes are judged first on whether they keep recording
safe. Read [docs/DESIGN-INVARIANTS.md](docs/DESIGN-INVARIANTS.md) before you
start: those rules are not negotiable without an ADR.

## Set up

You need Python 3.11 or later. No GNSS hardware is needed for development.

```sh
git clone <this repository>
cd <repository folder>
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/python scripts/run_dev.py --port 9000   # UI at http://127.0.0.1:9000
```

`run_dev.py` starts the web UI without any serial port; switch to
**Simulator** or **Playback** in the Status pane to drive it. To use real
hardware on a laptop, copy `config/config.dev.example.yaml` to
`config/config.dev.yaml` (gitignored) and run
`.venv/bin/flightdeck-pi --config config/config.dev.yaml`.

## Checks

Every pull request must pass, locally and in CI:

```sh
.venv/bin/pytest -q
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/mypy
npm ci && npm run lint && npm run format:check   # web UI (dev-only, Node 20+)
```

CI also enforces a coverage floor and runs the tests on Ubuntu and macOS with
Python 3.11–3.13.

## Making a change

1. **Open an issue first** for anything bigger than a typo, so we can agree on
   the approach before you write it.
2. Branch off `main`. Keep one change per pull request.
3. Bump the patch version in `pyproject.toml` and keep `__version__` in
   `flightdeck_pi/__init__.py` in step (a test checks this).
4. Update the docs the change affects: always `CHANGELOG.md`, plus the relevant
   `docs/` page and ADR. If nothing needs a doc change, say so in the PR.
5. Add or update tests: descriptive names, a one-line docstring each, no
   hardware, files only under `tmp_path`.
6. Open the pull request with `Closes #<issue>` in the description.

Architectural decisions go in a new ADR under `docs/adr/` (copy the shape of an
existing one). ADRs are not edited after acceptance; supersede them.

## Naming

- **Python:** PEP 8: `snake_case` functions and variables, `CapWords` classes,
  `UPPER_SNAKE` constants, a leading `_` for module-private names, and an `Error`
  suffix on exceptions. `ruff` enforces this (`N` rules).
- **JavaScript:** `camelCase` functions and variables, `UPPER_SNAKE` constants, a
  leading `_` for module-private state. ESLint enforces `camelcase` and `id-length`
  (`npm run lint`); object keys are exempt because they mirror the JSON.
- **Units go in the name** as a suffix: `_ft`, `_kn`, `_nm`, `_deg`, `_fpm`, `_s`,
  `_mhz` (`alt_ft`, `ete_s`). On the wire, these become camelCase (`altFt`, `eteSec`).
- **No one-letter names** except loop indices (`i`, `j`, `k`), coordinates (`x`,
  `y`), the event argument `e`, telemetry `t`, sort comparators (`a`, `b`) and the
  canvas geometry in `pfd-draw.js`. Write `point`, `aircraft`, `snapshot`.
- **Public contracts keep their names**, even where they break the rules above:
  REST paths, JSON fields, config keys, `EVT_*` codes and `localStorage` keys. The
  request models in `web/models.py` mirror the camelCase JSON field-for-field, so
  they are exempt from `N815`.

## Data and licences

Don't add data or code you don't have the right to share. New bundled data
needs a row in [DATA-SOURCES.md](DATA-SOURCES.md) with its source and
licence; new vendored code needs a row in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) and its licence text.
Never commit official aeronautical data (AIP charts, procedures) unless its
licence allows redistribution.

## Licence of contributions

The project is MIT-licensed. By contributing you agree that your contribution
is licensed under the same MIT licence (inbound = outbound). There is no CLA.

## Conduct and security

Everyone taking part follows the [Code of Conduct](CODE_OF_CONDUCT.md).
Report security problems privately as described in [SECURITY.md](SECURITY.md),
not in a public issue.
