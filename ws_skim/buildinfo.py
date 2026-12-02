# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""Human version plus git hash, e.g. ``0.1.4 (51b9fd9)``.

Installed copies have no ``.git``; the release build writes the hash to a
``BUILD`` file at the install root (see ``tools/dev/stage_release.py``).
A git checkout asks git directly.  Kept free of Qt/numpy imports.
"""

from __future__ import annotations

import functools
import subprocess
from pathlib import Path

from . import __version__

ROOT = Path(__file__).resolve().parent.parent


def git_hash(root: Path = ROOT) -> str:
    """Short git hash, ``+`` suffixed if the tree is modified; '' if unknown."""
    build = root / "BUILD"
    if build.is_file():
        return build.read_text(encoding="utf-8").strip()
    try:
        h = subprocess.check_output(
            ["git", "-C", str(root), "rev-parse", "--short", "HEAD"],
            stderr=subprocess.DEVNULL, timeout=5,
        ).decode().strip()
        dirty = subprocess.check_output(
            ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"],
            stderr=subprocess.DEVNULL, timeout=5,
        ).decode().strip()
        return h + ("+" if dirty else "")
    except Exception:
        return ""


def version_string(root: Path = ROOT) -> str:
    """``0.1.4 (51b9fd9)``, or just ``0.1.4`` when no hash is available."""
    h = git_hash(root)
    return f"{__version__} ({h})" if h else __version__


def display_version(root: Path | None = None) -> str:
    """Version shown in titles and About, with no leading ``v``.

    An installed copy uses the ``RELEASE`` tag (``0.1.4-test.35`` from
    ``v0.1.4-test.35``).  A checkout without that file uses
    :func:`version_string` — ``0.1.4 (51b9fd9)`` when a short git hash
    is cheap to get, otherwise just ``0.1.4``.

    The result is cached per root because the main window title is
    refreshed as the radio tunes.
    """
    path = ROOT if root is None else Path(root)
    return _display_version_cached(str(path.resolve()))


@functools.lru_cache(maxsize=16)
def _display_version_cached(root_s: str) -> str:
    root = Path(root_s)
    try:
        from .update_check import installed_tag
        tag = installed_tag(root)
    except Exception:
        tag = ""
    if tag:
        return tag.removeprefix("v").removeprefix("V")
    return version_string(root)
