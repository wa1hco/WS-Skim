# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""pyproject.toml requires-python is the source of truth for supported CPython."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools" / "dev"))

import python_versions  # noqa: E402


def test_requires_python_is_the_simple_form_installers_parse():
    assert python_versions.requires_python() == ">=3.10,<3.13"
    assert python_versions.min_release() == (3, 10)
    assert python_versions.max_release() == (3, 12)
    assert python_versions.first_unsupported() == (3, 13)
    assert python_versions.supported_series() == ["3.10", "3.11", "3.12"]
    assert python_versions.ham_range() == "3.10, 3.11 or 3.12"


def test_allows_inclusive_bounds():
    assert python_versions.allows((3, 10))
    assert python_versions.allows((3, 11))
    assert python_versions.allows((3, 12))
    assert not python_versions.allows((3, 9))
    assert not python_versions.allows((3, 13))
    assert not python_versions.allows((3, 14))
    assert not python_versions.allows((2, 7))


def test_check_tree_is_clean():
    assert python_versions.check_tree() == []


def test_check_version_tool_accepts_the_tree():
    r = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "dev" / "check-version.py")],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert r.returncode == 0, r.stdout + r.stderr


def test_this_interpreter_matches_expect_flags():
    allowed = python_versions.allows(sys.version_info[:2])
    tool = ROOT / "tools" / "dev" / "python_versions.py"
    supported = subprocess.run(
        [sys.executable, str(tool), "--expect-supported"],
        capture_output=True, text=True,
    )
    unsupported = subprocess.run(
        [sys.executable, str(tool), "--expect-unsupported"],
        capture_output=True, text=True,
    )
    if allowed:
        assert supported.returncode == 0, supported.stderr
        assert unsupported.returncode != 0
    else:
        assert unsupported.returncode == 0, unsupported.stderr
        assert supported.returncode != 0
