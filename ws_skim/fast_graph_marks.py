# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""MSK144 detections on the Fast Graph while MSK144 runs alongside FT8/FT4.

With MSK144 alongside, the Fast Graph shows the whole 96 kHz receiver (the
stream MSK144's own 48 kHz slice is cut from), but the detector runs on a
separate engine (:mod:`ws_skim.msk_alongside`) whose markers the main
window never drew.  This draws them on both Fast Graph panes, current and
previous 15 s, at their true RF frequency, with the edges of the slice the
detector listens to.

Shape, not colour, says what a marker is (the first user is red-green
colour blind):

* filled disc with a dark rim - a decode (jt9 or SPD read a message),
* open ring - jt9 found nothing (``no_decode``, ``timeout``, ``error``),
* open square - jt9 is still running.

Every marker also gets a dark halo so it shows on bright and dark pixels.
"""
from __future__ import annotations

import logging

import numpy as np
import pyqtgraph as pg

log = logging.getLogger(__name__)

#: Legend text; the shapes are the key.
LEGEND = "● decoded   ○ no decode   □ jt9 running   - - MSK144 slice"

_WHITE = (255, 255, 255)
_DARK = (0, 0, 0)


def split_by_state(markers) -> tuple[list, list, list]:
    """(decoded, no-decode, running) lists; anything else is skipped."""
    dec, nod, run = [], [], []
    for m in markers:
        out = m.get("outcome")
        if out == "decoded" or m.get("decoded"):
            dec.append(m)
        elif out in ("no_decode", "timeout", "error"):
            nod.append(m)
        elif out == "launched":
            run.append(m)
    return dec, nod, run


def marker_xy(markers, msk_mhz: float) -> tuple[np.ndarray, np.ndarray]:
    """Fast Graph coordinates: seconds into the 15-s window, RF in MHz."""
    x = np.array([float(m.get("t", 0.0)) for m in markers], dtype=float)
    y = np.array([msk_mhz + float(m.get("freq_khz", 0.0)) / 1000.0 for m in markers],
                 dtype=float)
    return x, y


class _Pane:
    """The overlay on one Fast Graph plot."""

    def __init__(self, plot):
        self.plot = plot
        self.halo = pg.ScatterPlotItem(size=17, symbol="o", brush=None,
                                       pen=pg.mkPen(_DARK, width=5))
        self.nodec = pg.ScatterPlotItem(size=13, symbol="o", brush=None,
                                        pen=pg.mkPen(_WHITE, width=2))
        self.running = pg.ScatterPlotItem(size=12, symbol="s", brush=None,
                                          pen=pg.mkPen(_WHITE, width=2))
        self.decoded = pg.ScatterPlotItem(size=14, symbol="o",
                                          brush=pg.mkBrush(_WHITE),
                                          pen=pg.mkPen(_DARK, width=2))
        dash = pg.mkPen(_WHITE, width=1, style=pg.QtCore.Qt.DashLine)
        self.lo = pg.InfiniteLine(angle=0, pen=dash)
        self.hi = pg.InfiniteLine(angle=0, pen=dash)
        self.legend = pg.TextItem(LEGEND, color=_WHITE, anchor=(0, 0),
                                  fill=pg.mkBrush(0, 0, 0, 170))
        self.items = (self.lo, self.hi, self.halo, self.nodec, self.running,
                      self.decoded, self.legend)
        for z, it in enumerate(self.items):
            it.setZValue(10 + z)
            plot.addItem(it, ignoreBounds=True)

    def set_visible(self, on: bool) -> None:
        for it in self.items:
            it.setVisible(bool(on))

    def draw(self, markers, msk_mhz: float, slice_half_mhz: float,
             freq_min: float, freq_max: float) -> None:
        dec, nod, run = split_by_state(markers)
        for item, group in ((self.decoded, dec), (self.nodec, nod),
                            (self.running, run)):
            x, y = marker_xy(group, msk_mhz)
            item.setData(x=x, y=y)
        both = dec + nod + run
        x, y = marker_xy(both, msk_mhz)
        self.halo.setData(x=x, y=y)
        self.lo.setValue(msk_mhz - slice_half_mhz)
        self.hi.setValue(msk_mhz + slice_half_mhz)
        self.legend.setPos(0.2, freq_max)


class FastGraphMarks:
    """Overlay on the main window's two Fast Graph panes."""

    def __init__(self, eng):
        self.cur = _Pane(eng.realtime_plot)
        self.prev = _Pane(eng.spectrogram_plot)
        self._fp = None

    def set_visible(self, on: bool) -> None:
        self.cur.set_visible(on)
        self.prev.set_visible(on)
        if not on:
            self._fp = None

    def update(self, comp, freq_min: float, freq_max: float) -> None:
        from . import msk_subband
        boundary = comp.current_boundary()
        cur = comp.markers(boundary)
        prev = comp.markers(boundary - 1)

        def sig(ms):
            return tuple((m.get("id"), m.get("outcome"), m.get("decoder")) for m in ms)
        fp = (boundary, comp.msk_mhz, round(freq_min, 6), round(freq_max, 6),
              sig(cur), sig(prev))
        self.set_visible(True)
        if fp == self._fp:
            return
        self._fp = fp
        half = msk_subband.SLICE_HALF_KHZ / 1000.0
        self.cur.draw(cur, comp.msk_mhz, half, freq_min, freq_max)
        self.prev.draw(prev, comp.msk_mhz, half, freq_min, freq_max)


def update(eng, freq_min: float, freq_max: float) -> None:
    """Draw (or hide) the alongside detections; call from ``update_displays``."""
    comp = getattr(eng, "_msk_companion", None)
    marks = getattr(eng, "_fg_marks", None)
    if comp is None:
        if marks is not None:
            marks.set_visible(False)
        return
    if marks is None:
        marks = eng._fg_marks = FastGraphMarks(eng)
    marks.update(comp, freq_min, freq_max)
