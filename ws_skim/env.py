# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
"""Environment variables with the ``WS_SKIM_`` prefix.

The app was called map144, and station setups and test scripts use
``MAP144_*`` variables.  ``getenv("JT9")`` reads ``WS_SKIM_JT9`` first and
falls back to ``MAP144_JT9``, so both spellings keep working.

The ``MAP144_*`` fallback is deprecated.  It will be removed in the first
release after ``MAP144_DROP_AFTER`` (2027-03-01), or in
``MAP144_DROP_BY_VERSION`` (v0.2.0), whichever comes first.  Reading an
old name logs a one-time warning.  These names are developer-only and
must not appear in user-facing text.
"""
from __future__ import annotations

import logging
import os
import threading

log = logging.getLogger(__name__)

PREFIXES = ("WS_SKIM_", "MAP144_")

# First release after this date, or this version, whichever comes first.
MAP144_DROP_AFTER = "2027-03-01"
MAP144_DROP_BY_VERSION = "v0.2.0"

_warned_lock = threading.Lock()
_warned: set[str] = set()


def getenv(name: str, default: str | None = None) -> str | None:
    """Return ``WS_SKIM_<name>``, else ``MAP144_<name>``, else *default*.

    A one-time log warning is issued when the value comes from the
    deprecated ``MAP144_*`` name.
    """
    new_name = "WS_SKIM_" + name
    new = os.environ.get(new_name)
    if new is not None:
        return new
    old_name = "MAP144_" + name
    old = os.environ.get(old_name)
    if old is not None:
        _warn_deprecated(old_name, new_name)
        return old
    return default


def _warn_deprecated(old_name: str, new_name: str) -> None:
    with _warned_lock:
        if old_name in _warned:
            return
        _warned.add(old_name)
    log.warning(
        "%s is deprecated; use %s. The old name will be removed in the "
        "first release after %s, or %s, whichever comes first.",
        old_name,
        new_name,
        MAP144_DROP_AFTER,
        MAP144_DROP_BY_VERSION,
    )


def reset_deprecation_warnings() -> None:
    """Clear the one-time warning set (for tests)."""
    with _warned_lock:
        _warned.clear()
