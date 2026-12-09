"""Repository hygiene: nothing the .gitignore excludes may be committed.

The chart and tile folders are gitignored because their licences forbid
redistribution. A file that is tracked anyway (``git add`` before a ``.gitignore``
update, or ``git add -f``) would ship in every clone, so fail loudly instead.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=_ROOT, capture_output=True, text=True, check=False)


@pytest.mark.skipif(
    shutil.which("git") is None or _git("rev-parse", "--is-inside-work-tree").returncode != 0,
    reason="needs a git checkout",
)
def test_no_tracked_file_is_gitignored() -> None:
    tracked_but_ignored = _git("ls-files", "-ci", "--exclude-standard").stdout.split()
    assert tracked_but_ignored == [], f"tracked but gitignored: {tracked_but_ignored[:5]}"
