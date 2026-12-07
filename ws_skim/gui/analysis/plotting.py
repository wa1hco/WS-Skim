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
"""Plot helpers for the Analysis Window: plot widgets and the heatmap colour map.
"""

import pyqtgraph as pg
from ..plot_style import style_plot


def _plot(*args, **kwargs):
    w = pg.PlotWidget(*args, **kwargs)
    style_plot(w)
    return w


# ── colormap (same as main window) ────────────────────────────────────────────
def _make_colormap():
    colors    = [
        (0, 0, 0), (0, 0, 64), (0, 0, 128), (0, 64, 192),
        (0, 128, 255), (64, 192, 255), (128, 255, 255),
        (255, 255, 128), (255, 255, 255),
    ]
    positions = [i / 8.0 for i in range(9)]
    return pg.ColorMap(positions, colors)


_COLORMAP = _make_colormap()
