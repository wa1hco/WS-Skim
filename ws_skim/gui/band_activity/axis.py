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
"""Band Activity time axis with quarter-minute ticks.
"""

from __future__ import annotations
import math
import time
import pyqtgraph as pg


#: Spacing of the time ticks: one FT8 period.  A longer History shows every
#: second, fourth … tick so the labels do not overlap.
TICK_STEPS_S = (15.0, 30.0, 60.0, 120.0, 300.0, 600.0, 1800.0)


#: Pixels one HH:MM:SS label needs on the vertical time axis.
TICK_LABEL_PX = 26.0


def tick_spacing(span_s: float, size_px: float) -> float:
    """Seconds between time ticks: 15 s whenever the labels fit."""
    room = max(2.0, float(size_px) / TICK_LABEL_PX)
    for step in TICK_STEPS_S:
        if span_s / step <= room:
            return step
    return TICK_STEPS_S[-1]


class QuarterMinuteAxis(pg.AxisItem):
    """UTC time axis with ticks every 15 s (on :00, :15, :30, :45)."""

    def __init__(self):
        super().__init__(orientation="left")

    def tickValues(self, minVal, maxVal, size):          # noqa: N802 (Qt/pg name)
        span = float(maxVal) - float(minVal)
        if not (span > 0):
            return []
        step = tick_spacing(span, size)
        first = math.ceil(float(minVal) / step) * step
        vals = []
        v = first
        while v <= maxVal and len(vals) < 400:
            vals.append(v)
            v += step
        return [(step, vals)]

    def tickStrings(self, values, scale, spacing):       # noqa: N802
        return [time.strftime("%H:%M:%S", time.gmtime(v)) for v in values]
