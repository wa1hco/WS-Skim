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
"""The Mode menu's averaging modes: names, saved choice and submodes.

The menu offers ``Q65-15``, ``Q65-30``, ``Q65-60``, ``JT65`` and ``JT4``.
Each entry names a mode and its T/R period.  The submode (``A`` to ``E``
for Q65, ``A`` to ``C`` for JT65, ``A`` to ``G`` for JT4) is the
operator's choice, one letter for every Q65 period, one for JT65 and one
for JT4.  Until a letter is saved, the default follows the band: wider
tone spacing on the higher bands, as operators usually use them.  Once a
letter is picked it sticks, whatever the band.

The table in :mod:`ws_skim.decode.modes` has every submode; :func:`resolve`
picks the one in force.

No Qt here: the GUI, the engine and the tests share these helpers.
"""
from __future__ import annotations

from ..decode import modes as _modes
from ..dsp import sync_tone as _st

#: Settings key (QSettings) for the checked entries, a comma list.
SETTINGS_KEY = "average_modes"

#: Settings keys for the operator's submode letters.  Missing means "use
#: the band default until a letter is picked".
SUBMODE_KEYS = {"Q65": "q65_submode", "JT65": "jt65_submode", "JT4": "jt4_submode"}

#: Menu entries, in menu order.
MENU_MODES: tuple[str, ...] = ("Q65-15", "Q65-30", "Q65-60", "JT65", "JT4")

#: Allowed submode letters, in menu order, one shared choice per family.
SUBMODES = {"Q65": ("A", "B", "C", "D", "E"), "JT65": ("A", "B", "C"),
            "JT4": ("A", "B", "C", "D", "E", "F", "G")}

#: Menu tooltips: what each period entry is for (the submode letter is
#: added by :func:`entry_tip`).
TIPS = {
    "Q65-15": "Q65 with 15 s periods (ionospheric scatter, HF/6 m); averages 5 periods",
    "Q65-30": "Q65 with 30 s periods (tropo, 6 m and 2 m scatter); averages 5 periods",
    "Q65-60": "Q65 with 60 s periods (EME, 6 m to 10 GHz); averages 5 periods",
    "JT65": "JT65 with 60 s periods (EME, HF); averages 5 periods",
    "JT4": "JT4 with 60 s periods (microwave EME); averages 5 periods",
}

#: One-line description of each submode's tone spacing.
SUBMODE_TIPS = {
    "Q65": {
        "A": "Narrowest tone spacing",
        "B": "Wider than A",
        "C": "Wider than B",
        "D": "Wide tone spacing",
        "E": "Widest tone spacing",
    },
    "JT65": {
        "A": "Narrowest tone spacing",
        "B": "Wider than A",
        "C": "Widest tone spacing",
    },
    "JT4": {
        "A": "Narrowest tone spacing (4.4 Hz)",
        "B": "Tone spacing 8.75 Hz",
        "C": "Tone spacing 17.5 Hz",
        "D": "Tone spacing 39 Hz",
        "E": "Tone spacing 79 Hz",
        "F": "Tone spacing 158 Hz, the usual choice for 5.7 and 10 GHz EME",
        "G": "Widest tone spacing, 315 Hz",
    },
}

#: Submenu tooltip, per family.
SUBMENU_TIPS = {
    "Q65": "Tone spacing for every Q65 period.  A is the narrowest, E the widest.",
    "JT65": "Tone spacing for JT65.  A is the narrowest, C the widest.",
    "JT4": "Tone spacing for JT4.  A is the narrowest, G the widest.",
}

#: Dial (MHz) at or above which each submode letter applies, per family,
#: used only when the operator has not yet picked a letter.
_Q65_LADDER = ((0.0, "A"), (300.0, "B"), (900.0, "C"), (2000.0, "D"), (6000.0, "E"))
_JT65_LADDER = ((0.0, "A"), (100.0, "B"), (1000.0, "C"))
# JT4 is a microwave EME mode (2.3 GHz and up) and wider spacing goes with
# higher bands (the WSJT-X guide names F for 5.7 and 10 GHz).  These are
# only starting points until the operator picks a letter.
_JT4_LADDER = ((0.0, "A"), (2000.0, "C"), (3000.0, "D"), (5000.0, "F"), (20000.0, "G"))
_LADDERS = {"Q65": _Q65_LADDER, "JT65": _JT65_LADDER, "JT4": _JT4_LADDER}


def submode_for(family: str, freq_mhz: float | None) -> str:
    """Default submode letter for ``family`` at ``freq_mhz`` (A when unknown)."""
    ladder = _LADDERS[family]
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


def normalize_submodes(raw) -> dict[str, str]:
    """``{"Q65": "C", "JT65": "B"}`` from a dict; only valid letters kept.
    Missing or unknown families and junk letters are dropped, so the
    band default still applies for those."""
    if not raw or not isinstance(raw, dict):
        return {}
    out = {}
    for family, letters in SUBMODES.items():
        v = raw.get(family)
        if v is None:
            v = raw.get(family.lower())
        if v is None:
            continue
        letter = str(v).strip().upper()[:1]
        if letter in letters:
            out[family] = letter
    return out


def saved_submodes(settings) -> dict[str, str]:
    """Letters the operator has saved; families with no setting are omitted."""
    raw = {}
    for family, key in SUBMODE_KEYS.items():
        v = settings.value(key, None)
        if v is not None and str(v).strip():
            raw[family] = v
    return normalize_submodes(raw)


def chosen_submode(family: str, freq_mhz: float | None = None,
                   submodes=None) -> str:
    """The letter in force: the saved/given choice, or the band default."""
    chosen = normalize_submodes(submodes)
    if family in chosen:
        return chosen[family]
    return submode_for(family, freq_mhz)


def family_of(menu_mode: str) -> str:
    """``Q65``, ``JT65`` or ``JT4`` for a menu entry."""
    return menu_mode if menu_mode in ("JT65", "JT4") else "Q65"


def entry_label(menu_mode: str, letter: str) -> str:
    """Visible menu text: ``Q65-15`` + ``A`` is ``Q65-15A``."""
    return f"{menu_mode}{letter}"


def entry_tip(menu_mode: str, letter: str) -> str:
    """Period-entry tooltip, including the submode in force."""
    base = TIPS[menu_mode]
    family = family_of(menu_mode)
    spacing = SUBMODE_TIPS[family][letter].rstrip(".")
    spacing = spacing[:1].lower() + spacing[1:]
    return f"{base}, submode {letter} ({spacing})"


def table_name(menu_mode: str, freq_mhz: float | None = None,
               submodes=None) -> str:
    """Mode-table name for one menu entry: ``Q65-60`` with submode C is
    ``Q65-60C``.  With no saved choice, the letter follows the band."""
    letter = chosen_submode(family_of(menu_mode), freq_mhz, submodes)
    return menu_mode + letter


def resolve(menu_modes, freq_mhz: float | None = None,
            submodes=None) -> tuple[str, ...]:
    """Table names for the checked entries, keeping only modes that can
    average and that the detector supports."""
    out = []
    for m in normalize(menu_modes):
        name = table_name(m, freq_mhz, submodes)
        spec = _modes.get(name)
        if spec.can_average and _st.supported(spec.name):
            out.append(spec.name)
    return tuple(out)


def menu_name(table_name_: str) -> str:
    """Menu entry for a table name: ``Q65-60C`` -> ``Q65-60``, ``JT65B`` -> ``JT65``,
    ``JT4F`` -> ``JT4``; a name that is already a menu entry is returned as is."""
    if table_name_ in MENU_MODES:
        return table_name_
    spec = _modes.get(table_name_)
    return spec.family if spec.family in ("JT65", "JT4") else spec.name[:-1]
