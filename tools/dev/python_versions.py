#!/usr/bin/env python3
# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Supported CPython range, read from pyproject.toml requires-python.

``requires-python`` in pyproject.toml is the single source of truth
(a line of the form ``requires-python = ">=3.10,<3.13"``).  The Linux
and Windows installers parse the same line.  ``check_tree()`` (used by
tools/dev/check-version.py and the tests) confirms CI, the Inno script
and comments stay inside that range.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# Keep this form simple so bash and PowerShell can parse the same line.
REQUIRES_PYTHON_RE = re.compile(
    r'(?m)^requires-python\s*=\s*">=3\.(?P<min>\d+),<3\.(?P<excl>\d+)"\s*$'
)


def requires_python(root: Path = ROOT) -> str:
    text = (root / "pyproject.toml").read_text(encoding="utf-8")
    match = REQUIRES_PYTHON_RE.search(text)
    if not match:
        raise ValueError(
            'pyproject.toml requires-python must be of the form '
            '">=3.10,<3.13" (installers parse that line)'
        )
    lo = int(match.group("min"))
    excl = int(match.group("excl"))
    if excl <= lo:
        raise ValueError("requires-python upper bound must be above the floor")
    return f">=3.{lo},<3.{excl}"


def _bounds(root: Path = ROOT) -> tuple[int, int]:
    """Inclusive min and max minor versions (major is always 3)."""
    match = REQUIRES_PYTHON_RE.search(
        (root / "pyproject.toml").read_text(encoding="utf-8")
    )
    if not match:
        raise ValueError(
            'pyproject.toml requires-python must be of the form ">=3.10,<3.13"'
        )
    lo = int(match.group("min"))
    hi = int(match.group("excl")) - 1
    if hi < lo:
        raise ValueError("requires-python range is empty")
    return lo, hi


def min_release(root: Path = ROOT) -> tuple[int, int]:
    return (3, _bounds(root)[0])


def max_release(root: Path = ROOT) -> tuple[int, int]:
    return (3, _bounds(root)[1])


def first_unsupported(root: Path = ROOT) -> tuple[int, int]:
    return (3, _bounds(root)[1] + 1)


def supported_series(root: Path = ROOT) -> list[str]:
    lo, hi = _bounds(root)
    return [f"3.{minor}" for minor in range(lo, hi + 1)]


def series(pair: tuple[int, int]) -> str:
    return f"{pair[0]}.{pair[1]}"


def ham_range(root: Path = ROOT) -> str:
    """Plain list such as '3.10, 3.11 or 3.12'."""
    items = supported_series(root)
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} or {items[1]}"
    return ", ".join(items[:-1]) + f" or {items[-1]}"


def allows(version: tuple[int, int] | tuple[int, ...], root: Path = ROOT) -> bool:
    major, minor = version[0], version[1]
    lo, hi = _bounds(root)
    return major == 3 and lo <= minor <= hi


def check_tree(root: Path = ROOT) -> list[str]:
    """Return human-readable problems if installers or CI drift from pyproject."""
    errors: list[str] = []
    lo, hi = _bounds(root)
    series_list = supported_series(root)
    cap = series(max_release(root))
    floor = series(min_release(root))
    refused = series(first_unsupported(root))
    hyphen = f"{floor}-{cap}"

    install_sh = (root / "scripts" / "install.sh").read_text(encoding="utf-8")
    if "requires-python" not in install_sh or "PY_MAX_MINOR" not in install_sh:
        errors.append("scripts/install.sh must read requires-python from pyproject.toml")
    if "python3.13" in install_sh and hi < 13:
        errors.append("scripts/install.sh still names python3.13 as a candidate")
    if "uv python install" in install_sh or "astral.sh/uv" in install_sh:
        errors.append("scripts/install.sh must not fetch a private Python automatically")
    if "needs Python" not in install_sh:
        errors.append("scripts/install.sh is missing the 'needs Python' stop message")

    ps1 = (root / "scripts" / "windows" / "install.ps1").read_text(encoding="utf-8")
    if "requires-python" not in ps1 or "PyMaxMinor" not in ps1:
        errors.append("scripts/windows/install.ps1 must read requires-python from pyproject.toml")
    if ("Python.Python.3.$($script:PyMaxMinor)" not in ps1
            and re.search(r"Python\\.Python\\.3\\." + str(hi) + r"\\b", ps1) is None):
        errors.append(
            f"scripts/windows/install.ps1 must install Python.Python.3.{hi} when none is found"
        )
    if re.search(rf"\$ver\s*=\s*'3\.{hi}\.", ps1) is None:
        errors.append(
            f"scripts/windows/install.ps1 must download a 3.{hi}.x python.org installer"
        )
    if re.search(r"prefer(?:s)? Python 3\.14", ps1, re.I):
        errors.append("scripts/windows/install.ps1 still prefers Python 3.14")

    iss = (root / "packaging" / "windows" / "ws-skim.iss").read_text(encoding="utf-8")
    expected_loop = f"for Minor := {lo} to {hi} do"
    if expected_loop not in iss:
        errors.append(f"packaging/windows/ws-skim.iss must use {expected_loop!r}")

    ci = (root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    matrix_match = re.search(
        r"python-version:\s*\[([^\]]*)\]", ci
    )
    if not matrix_match:
        errors.append(".github/workflows/ci.yml is missing a python-version matrix")
    else:
        found = re.findall(r'"(\d+\.\d+)"', matrix_match.group(1))
        if found != series_list:
            errors.append(
                ".github/workflows/ci.yml test matrix is "
                f"{found}, expected every supported version {series_list}"
            )
    # The refusal job must set up the first unsupported CPython.
    if not re.search(
        rf"refuse-unsupported-python[\s\S]*?python-version:\s*\"{re.escape(refused)}\"",
        ci,
    ):
        errors.append(
            f".github/workflows/ci.yml must have a refuse-unsupported-python "
            f"job that sets up Python {refused}"
        )

    header = (root / "packaging" / "linux" / "installer-header.sh").read_text(
        encoding="utf-8"
    )
    if ham_range(root) not in header and f"Python {ham_range(root)}" not in header:
        errors.append(
            "packaging/linux/installer-header.sh must name the supported "
            f"versions ({ham_range(root)})"
        )

    req = (root / "requirements.txt").read_text(encoding="utf-8")
    if re.search(r"prefers Python 3\.14", req):
        errors.append("requirements.txt still says the Windows installer prefers 3.14")
    if re.search(r"Python 3\.10[–-]3\.14", req):
        errors.append("requirements.txt still claims support through Python 3.14")
    if re.search(r"cp314 wheels confirmed", req):
        errors.append("requirements.txt still claims cp314 wheels are confirmed")

    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--expect-unsupported",
        action="store_true",
        help="exit 0 only if this interpreter is newer (or older) than the supported range",
    )
    parser.add_argument(
        "--expect-supported",
        action="store_true",
        help="exit 0 only if this interpreter is inside the supported range",
    )
    args = parser.parse_args(argv)

    req = requires_python()
    print(
        f"requires-python={req}  "
        f"supported={', '.join(supported_series())}  "
        f"first-unsupported={series(first_unsupported())}"
    )
    this = sys.version_info[:2]
    ok = allows(this)
    print(f"this-python={this[0]}.{this[1]}  allowed={ok}")
    if args.expect_unsupported and ok:
        print(
            f"ERROR: Python {this[0]}.{this[1]} is inside {req}; "
            "this job should be running an unsupported Python",
            file=sys.stderr,
        )
        return 1
    if args.expect_supported and not ok:
        print(
            f"ERROR: Python {this[0]}.{this[1]} is outside {req}",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
