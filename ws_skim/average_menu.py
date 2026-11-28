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
"""The Mode menu's averaging modes: names, saved choice and band defaults.

The menu offers ``Q65-15``, ``Q65-30``, ``Q65-60`` and ``JT65``.  Each
entry names a mode and its T/R period; the submode (``A`` to ``E`` for Q65,
``A`` to ``C`` for JT65) follows the band, as operators use them: the wider
the signal's spreading (higher bands, EME), the wider the tone spacing.  The
table in :mod:`ws_skim.modes` has every submode; :func:`resolve` picks the
one for the dial.

JT4 is not offered: the sync-tone detector does not support it yet.

No Qt here: the GUI, the engine and the tests share these helpers.
"""
from __future__ import annotations

from . import modes as _modes
from . import sync_tone as _st

#: Settings key (QSettings) for the checked entries, a comma list.
SETTINGS_KEY = "average_modes"

#: Menu entries, in menu order.
MENU_MODES: tuple[str, ...] = ("Q65-15", "Q65-30", "Q65-60", "JT65")

#: Menu tooltips: what each entry is for.
TIPS = {
    "Q65-15": "Q65 with 15 s periods (ionospheric scatter, HF/6 m); averages 5 periods",
    "Q65-30": "Q65 with 30 s periods (tropo, 6 m and 2 m scatter); averages 5 periods",
    "Q65-60": "Q65 with 60 s periods (EME, 6 m to 10 GHz); averages 5 periods",
    "JT65": "JT65 with 60 s periods (EME, HF); averages 5 periods",
}

#: Dial (MHz) at or above which each submode letter applies, per family.
_Q65_LADDER = ((0.0, "A"), (300.0, "B"), (900.0, "C"), (2000.0, "D"), (6000.0, "E"))
_JT65_LADDER = ((0.0, "A"), (100.0, "B"), (1000.0, "C"))


def submode_for(family: str, freq_mhz: float | None) -> str:
    """Default submode letter for ``family`` at ``freq_mhz`` (A when unknown)."""
    ladder = _Q65_LADDER if family == "Q65" else _JT65_LADDER
    letter = ladder[0][1]
    try:
        f = float(freq_mhz)
    except (TypeError, ValueError):
        return letter
    for lo, name in ladder:
        if f >= lo:
            letter = name
    return letter


def normalize(raw) -> tuple[str, ...]:
    """Menu entries from a saved value (a comma string or a list), in menu
    order, without unknown or repeated names."""
    if raw is None:
        return ()
    if isinstance(raw, str):
        items = [x.strip() for x in raw.split(",")]
    else:
        items = [str(x).strip() for x in raw]
    return tuple(m for m in MENU_MODES if m in items)


def to_setting(menu_modes) -> str:
    return ",".join(normalize(menu_modes))


def table_name(menu_mode: str, freq_mhz: float | None) -> str:
    """Mode-table name for one menu entry at ``freq_mhz``: ``Q65-60`` at
    144.1 MHz is ``Q65-60A``, ``JT65`` at 1296 MHz is ``JT65C``."""
    if menu_mode == "JT65":
        return "JT65" + submode_for("JT65", freq_mhz)
    return menu_mode + submode_for("Q65", freq_mhz)


def resolve(menu_modes, freq_mhz: float | None) -> tuple[str, ...]:
    """Table names for the checked entries, keeping only modes that can
    average and that the detector supports."""
    out = []
    for m in normalize(menu_modes):
        name = table_name(m, freq_mhz)
        spec = _modes.get(name)
        if spec.can_average and _st.supported(spec.name):
            out.append(spec.name)
    return tuple(out)


def menu_name(table_name_: str) -> str:
    """Menu entry for a table name: ``Q65-60C`` -> ``Q65-60``, ``JT65B`` -> ``JT65``;
    a name that is already a menu entry is returned as is."""
    if table_name_ in MENU_MODES:
        return table_name_
    spec = _modes.get(table_name_)
    return "JT65" if spec.family == "JT65" else spec.name[:-1]
