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
"""Band Activity detection markers and sub-band shading.
"""

from __future__ import annotations
import pyqtgraph as pg
from PyQt5 import QtCore, QtGui
from .modes import MODE_ORDER, mode_color
from .detections import Detection


#: Markers are at least this big on screen when zoomed out.
MIN_MARK_W_PX = 5.0


MIN_MARK_H_PX = 4.0


#: Sub-band shading: the WSJT-X audio passband above each dial.
SUBBAND_LOW_HZ = 200.0


SUBBAND_HIGH_HZ = 3000.0


SUBBAND_ALPHA = 34


def subbands(f0_mhz: float, f1_mhz: float, modes=None) -> list[tuple[str, float, float, float]]:
    """``(mode, lo, hi, dial)`` of the WSJT-X sub-bands inside ``f0…f1`` MHz."""
    from ..bands import BANDS_BY_MODE
    want = set(modes) if modes is not None else None
    out = []
    for mode in MODE_ORDER:
        if want is not None and mode not in want:
            continue
        for _label, dial, _src in BANDS_BY_MODE.get(mode, []):
            lo = dial + SUBBAND_LOW_HZ / 1e6
            hi = dial + SUBBAND_HIGH_HZ / 1e6
            if hi > f0_mhz and lo < f1_mhz:
                out.append((mode, lo, hi, dial))
    return out


class MarkersItem(pg.GraphicsObject):
    """Paints detections as rectangles (frequency across, time up), with a
    minimum on-screen size.  Translucent with an outline over the waterfall,
    solid without it."""

    def __init__(self):
        super().__init__()
        self._dets: list[Detection] = []
        self._hl: set[str] = set()
        self.translucent = True
        self._bounds = QtCore.QRectF()

    def set_detections(self, dets, highlighted=(), translucent=True) -> None:
        self.prepareGeometryChange()
        self._dets = list(dets)
        self._hl = {c.upper() for c in highlighted}
        self.translucent = bool(translucent)
        if self._dets:
            x0 = min(d.f_lo_mhz for d in self._dets)
            x1 = max(d.f_hi_mhz for d in self._dets)
            y0 = min(d.t0 for d in self._dets)
            y1 = max(d.t1 for d in self._dets)
            px, py = 0.002, 2.0
            self._bounds = QtCore.QRectF(x0 - px, y0 - py, (x1 - x0) + 2 * px,
                                         (y1 - y0) + 2 * py)
        else:
            self._bounds = QtCore.QRectF()
        self.update()

    def detections(self) -> list[Detection]:
        return list(self._dets)

    def brush_color(self, det: Detection) -> QtGui.QColor:
        r, g, b = mode_color(det.mode)
        # Over the waterfall: a light tint and an outline, so the signal shows through.
        return QtGui.QColor(r, g, b, 45 if self.translucent else 235)

    def boundingRect(self):
        return self._bounds

    def paint(self, painter, *_args):
        if not self._dets:
            return
        min_w = min_h = 0.0
        view = self.getViewBox()
        if view is not None:
            px, py = view.viewPixelSize()
            min_w, min_h = MIN_MARK_W_PX * float(px), MIN_MARK_H_PX * float(py)
        for d in self._dets:
            x0, x1, y0, y1 = d.f_lo_mhz, d.f_hi_mhz, d.t0, d.t1
            if x1 - x0 < min_w:
                mid = 0.5 * (x0 + x1)
                x0, x1 = mid - min_w / 2, mid + min_w / 2
            if y1 - y0 < min_h:
                mid = 0.5 * (y0 + y1)
                y0, y1 = mid - min_h / 2, mid + min_h / 2
            r, g, b = mode_color(d.mode)
            hl = bool(d.call) and d.call.upper() in self._hl
            pen = pg.mkPen((0, 0, 0) if hl else (r, g, b), width=2.0 if hl else 1.5)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(QtGui.QBrush(self.brush_color(d)))
            painter.drawRect(QtCore.QRectF(x0, y0, x1 - x0, y1 - y0))
