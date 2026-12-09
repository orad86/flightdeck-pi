# ADR-0043 · Large Python modules split into packages; naming rules enforced

**Status:** Accepted · **Date:** 2026-12-08
**Keeps:** ADR-0010 (pure navigation maths), ADR-0020 (pure serialisers apart from the routers).

## Context

Three Python modules had grown past 500 lines, each mixing more than one concern:
`navigation.py` (742 lines: types, sphere maths, guidance logic), `web/serializers.py`
(511 lines: every telemetry block) and `config.py` (682 lines: schema and loader).
Naming was mostly PEP 8, but nothing enforced it, and a few names were one letter or
used a different unit suffix from the rest.

## Decision

- **`navigation.py`** keeps the guidance logic. The frozen route and guidance types move to
  `nav_model.py`; the great-circle functions move to `geodesy.py`.
- **`web/serializers/`** becomes a package with one module per `state` area: `common`,
  `status`, `nav`, `sensors`, `modes`.
- **`config/`** becomes a package: `schema.py` holds the dataclasses, `loader.py` the
  parsing and validation.
- Each old module path re-exports the moved names (`from x import Name as Name`), so
  every existing import still works and nothing outside the packages changed.
- `ruff`'s `N` (pep8-naming) rules are on. The rules are written down in
  `CONTRIBUTING.md` ("Naming").
- **Classes that mirror a JSON wire schema keep its camelCase field names**:
  `web/models.py` and the navdata builder, by a per-file `N815` ignore. Renaming them
  behind Pydantic aliases was tried. FastAPI 0.115 raises a spurious
  `UnsupportedFieldAttributeWarning` for every aliased field, and the test suite treats
  warnings as errors. An exact mirror of the wire is also simpler to read.

## Consequences

- No behaviour change: the test suite passes unchanged apart from one renamed attribute
  (`NavGuidance.ete_s`, formerly `ete_sec`; the JSON field `eteSec` is unchanged).
- New code should import from the new modules. The re-exports keep old imports working.
- If FastAPI is upgraded past the alias warning, the request models could move to
  snake_case with an alias generator; that would be a new ADR.
