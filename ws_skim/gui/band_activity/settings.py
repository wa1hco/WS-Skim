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
"""Band Activity window settings: keys, limits and saved-value helpers.
"""

from __future__ import annotations
import math


GEOMETRY_KEY = "band_activity_geometry"


MINUTES_KEY = "band_activity_minutes"


WATERFALL_KEY = "band_activity_waterfall"


DETECTIONS_KEY = "band_activity_detections"


NOISE_SHADE_KEY = "band_activity_noise_shade"


SPLITTER_KEY = "band_activity_splitter"


#: Keys of the FT8 Activity window this one replaces (read once to migrate).
OLD_GEOMETRY_KEY = "activity_geometry"


OLD_PERIODS_KEY = "activity_periods"


DEFAULT_MINUTES = 2


MIN_MINUTES = 1


MAX_MINUTES = 30


#: Default and limits for the Noise slider: a pale blue-grey, lighter
#: than mid-tone, adjustable from nearly white to a dark blue-grey.
DEFAULT_NOISE_SHADE = 0.33


NOISE_SHADE_MIN = 0.05


NOISE_SHADE_MAX = 0.70


def clamp_minutes(n) -> int:
    try:
        n = int(n)
    except (TypeError, ValueError):
        n = DEFAULT_MINUTES
    return max(MIN_MINUTES, min(MAX_MINUTES, n))


def clamp_noise_shade(v) -> float:
    """Keep a Noise-slider value in ``NOISE_SHADE_MIN``…``MAX``."""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return DEFAULT_NOISE_SHADE
    if not math.isfinite(v):
        return DEFAULT_NOISE_SHADE
    return max(NOISE_SHADE_MIN, min(NOISE_SHADE_MAX, v))


def minutes_from_periods(periods) -> int:
    """The old window's History (FT8 periods) in whole minutes."""
    try:
        return clamp_minutes(round(int(periods) * 15 / 60))
    except (TypeError, ValueError):
        return DEFAULT_MINUTES


def _settings():
    from ..visualizer import _SETTINGS
    return _SETTINGS


def _bool_setting(key: str, default: bool) -> bool:
    v = _settings().value(key, default)
    if v is None:
        return default
    if isinstance(v, str):
        return v.lower() in ("1", "true", "yes")
    return bool(v)


def saved_minutes() -> int:
    s = _settings()
    v = s.value(MINUTES_KEY, None)
    if v is not None:
        return clamp_minutes(v)
    old = s.value(OLD_PERIODS_KEY, None)
    return minutes_from_periods(old) if old is not None else DEFAULT_MINUTES


def saved_noise_shade() -> float:
    v = _settings().value(NOISE_SHADE_KEY, None)
    return DEFAULT_NOISE_SHADE if v is None else clamp_noise_shade(v)


def _noise_shade(win) -> float:
    """The Noise slider on the Band Activity window (shared by every pane)."""
    root = getattr(win, "_ba_win", None) or win
    sl = getattr(root, "_ba_noise_slider", None)
    if sl is None:
        return DEFAULT_NOISE_SHADE
    return clamp_noise_shade(sl.value() / 100.0)
