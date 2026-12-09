"""Smoke tests for the package scaffold.

These pin two basic guarantees so CI is meaningful from day one:
  1. The package imports cleanly (no import-time side effects or errors).
  2. Its version string stays in sync with the one declared in pyproject.toml.

As real modules land in later phases, this file stays as the import canary.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import flightdeck_pi


def test_package_imports() -> None:
    """Importing the package must succeed and expose a version string."""
    assert isinstance(flightdeck_pi.__version__, str)
    assert flightdeck_pi.__version__


def test_version_matches_pyproject() -> None:
    """__version__ and pyproject's version must not drift apart."""
    pyproject = Path(__file__).resolve().parent.parent / "pyproject.toml"
    data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    assert data["project"]["version"] == flightdeck_pi.__version__
