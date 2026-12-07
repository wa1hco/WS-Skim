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
"""Band Activity mode tables, colours and legends.
"""

from __future__ import annotations


MODE_ORDER = ("FT8", "FT4", "MSK144", "Q65", "JT65", "JT4")


#: Marker / shading colour per mode; all readable on white and on the
#: blue-grey waterfall.
MODE_COLORS = {
    "FT8": (230, 85, 13),       # orange
    "FT4": (0, 150, 60),        # green
    "MSK144": (175, 0, 175),    # magenta
    "Q65": (200, 30, 60),       # crimson
    "JT65": (110, 70, 20),      # brown
    "JT4": (0, 120, 140),       # teal
}


#: Occupied bandwidth drawn for a decode, Hz (FT8/FT4 from tone 0 up;
#: MSK144 centred on its frequency).
MODE_WIDTH_HZ = {"FT8": 50.0, "FT4": 83.3, "MSK144": 2000.0,
                 "Q65": 217.0, "JT65": 178.0,      # Q65-60A, JT65A; a decode's own submode wins
                 "JT4": 17.5}                       # JT4A


#: Marker height: the T/R period (MSK144: about one ping).
MODE_SPAN_S = {"FT8": 15.0, "FT4": 7.5, "MSK144": 1.0, "Q65": 60.0, "JT65": 60.0,
                "JT4": 60.0}


def mode_color(mode: str) -> tuple[int, int, int]:
    return MODE_COLORS.get(mode, (90, 90, 90))


def enabled_modes(app=None) -> tuple[str, ...]:
    """Mode-menu families currently on, in :data:`MODE_ORDER`.

    Period modes come from the engine (FT8 / FT4, or MSK144 alone, or
    MSK144 alongside them).
    Averaged families (Q65, JT65, JT4) come from the ticked menu entries.
    With no ``app``, every family is returned (used by tests of the palette).
    """
    if app is None:
        return MODE_ORDER
    from .. import average_menu
    from ...decode import ft8_engine
    period = set(ft8_engine.enabled_period_modes(app))
    msk = str(getattr(app, "mode", "") or "") == "MSK144" and not period
    if period and not msk:
        # MSK144 running alongside FT8/FT4 is a mode like the others (it has
        # its own decodes in the Roster and Band Activity).
        from ...decode import msk_alongside
        try:
            msk = (getattr(app, "_msk_companion", None) is not None
                   or msk_alongside.plan(app).active)
        except Exception:
            msk = False
    families = {average_menu.family_of(e)
                for e in (getattr(app, "average_menu", ()) or ())}
    out = []
    for m in MODE_ORDER:
        if m in ("FT8", "FT4") and m in period:
            out.append(m)
        elif m == "MSK144" and msk:
            out.append(m)
        elif m in families:
            out.append(m)
    return tuple(out)


def legend_label(app, family: str) -> str:
    """Legend text: ``FT8``, or ``Q65-60A`` when one period is ticked."""
    if family not in ("Q65", "JT65", "JT4") or app is None:
        return family
    from .. import average_menu
    freq = getattr(app, "calling_freq_mhz", None)
    sub = getattr(app, "average_submodes", None)
    letter = average_menu.chosen_submode(family, freq, sub)
    entries = [e for e in (getattr(app, "average_menu", ()) or ())
               if average_menu.family_of(e) == family]
    if len(entries) == 1:
        return average_menu.entry_label(entries[0], letter)
    return family + (letter or "")


def refresh_mode_legends(app) -> None:
    """Rebuild every mode-colour legend after a Mode menu change."""
    win = getattr(app, "_band_activity_win", None)
    if win is not None:
        legend = getattr(win, "_ba_legend", None)
        if legend is not None:
            legend.setText(legend_html(app=app))
        # Redraw sub-band shading on the next tick.
        win._ba_subband_key = None


def legend_html(modes=None, *, app=None, labels=None) -> str:
    """Colour key for ``modes`` (default: every family, or the app's enabled set)."""
    if app is not None and modes is None:
        modes = enabled_modes(app)
    if modes is None:
        modes = MODE_ORDER
    parts = []
    for m in MODE_ORDER:
        if m not in modes:
            continue
        r, g, b = MODE_COLORS[m]
        text = (labels or {}).get(m) or (legend_label(app, m) if app is not None else m)
        parts.append(f'<span style="color:rgb({r},{g},{b}); font-size:14pt;">&#9632;</span>'
                     f'&nbsp;{text}')
    return "&nbsp;&nbsp;&nbsp;".join(parts)
