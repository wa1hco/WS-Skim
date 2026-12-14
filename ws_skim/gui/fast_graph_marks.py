# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""MSK144 detections on the Fast Graph while MSK144 runs alongside FT8/FT4.

With MSK144 alongside, the Fast Graph shows the whole 96 kHz receiver (the
stream MSK144's own 48 kHz slice is cut from), but the detector runs on a
separate engine (:mod:`ws_skim.decode.msk_alongside`) whose markers the main
window never drew.  This draws them on both Fast Graph panes, current and
previous 15 s, at their true RF frequency, with the edges of the span the
detectors search.

Shape, not colour, says what a marker is (the first user is red-green
colour blind):

* translucent filled disc - a decode (jt9 or SPD read a message),
* open ring - jt9 found nothing (``no_decode``, ``timeout``, ``error``),
* open square - jt9 is still running.

All are thin, light strokes with no dark outline, like the legend, so the
signal underneath stays visible.  Clicking a marker opens it in the Analysis
Window (:func:`open_detection`).
"""
from __future__ import annotations

import logging

import numpy as np
import pyqtgraph as pg

log = logging.getLogger(__name__)

#: Legend text; the shapes are the key.
LEGEND = "● decoded   ○ no decode   □ jt9 running   - - MSK144 slice"

_LIGHT = (235, 235, 235, 210)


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

    def __init__(self, plot, legend: bool = True):
        self.plot = plot
        # Light, thin and see-through, so the signal underneath shows: no dark
        # halo or rim.  Shape (disc / ring / square), not colour, carries the state.
        thin = pg.mkPen(_LIGHT, width=1)
        self.nodec = pg.ScatterPlotItem(size=14, symbol="o", brush=None, pen=thin)
        self.running = pg.ScatterPlotItem(size=12, symbol="s", brush=None, pen=thin)
        self.decoded = pg.ScatterPlotItem(size=14, symbol="o",
                                          brush=pg.mkBrush(*_LIGHT[:3], 90), pen=thin)
        dash = pg.mkPen((255, 255, 255, 140), width=1, style=pg.QtCore.Qt.DashLine)
        self.lo = pg.InfiniteLine(angle=0, pen=dash)
        self.hi = pg.InfiniteLine(angle=0, pen=dash)
        # One legend for both panes (the top one carries it).
        self.legend = (pg.TextItem(LEGEND, color=_LIGHT[:3], anchor=(0, 0),
                                   fill=pg.mkBrush(0, 0, 0, 110))
                       if legend else None)
        self.items = tuple(it for it in (self.lo, self.hi, self.nodec, self.running,
                                         self.decoded, self.legend) if it is not None)
        for z, it in enumerate(self.items):
            it.setZValue(10 + z)
            plot.addItem(it, ignoreBounds=True)

    def set_visible(self, on: bool) -> None:
        for it in self.items:
            it.setVisible(bool(on))

    def draw(self, markers, msk_mhz: float, span_lo_mhz: float, span_hi_mhz: float,
             freq_min: float, freq_max: float) -> None:
        dec, nod, run = split_by_state(markers)
        for item, group in ((self.decoded, dec), (self.nodec, nod),
                            (self.running, run)):
            x, y = marker_xy(group, msk_mhz)
            item.setData(x=x, y=y)
        self.lo.setValue(span_lo_mhz)
        self.hi.setValue(span_hi_mhz)
        if self.legend is not None:
            self.legend.setPos(0.2, freq_max)


class FastGraphMarks:
    """Overlay on the main window's two Fast Graph panes."""

    def __init__(self, eng):
        self.cur = _Pane(eng.realtime_plot)
        self.prev = _Pane(eng.spectrogram_plot, legend=False)
        self._fp = None

    def set_visible(self, on: bool) -> None:
        self.cur.set_visible(on)
        self.prev.set_visible(on)
        if not on:
            self._fp = None

    def update(self, comp, freq_min: float, freq_max: float) -> None:
        boundary = comp.current_boundary()
        cur = comp.markers(boundary)
        prev = comp.markers(boundary - 1)

        def sig(ms):
            return tuple((m.get("id"), m.get("outcome"), m.get("decoder")) for m in ms)
        lo, hi = comp.span_mhz()
        fp = (boundary, comp.msk_mhz, round(lo, 6), round(hi, 6),
              round(freq_min, 6), round(freq_max, 6), sig(cur), sig(prev))
        self.set_visible(True)
        if fp == self._fp:
            return
        self._fp = fp
        self.cur.draw(cur, comp.msk_mhz, lo, hi, freq_min, freq_max)
        self.prev.draw(prev, comp.msk_mhz, lo, hi, freq_min, freq_max)


#: A click this close (screen pixels) to a marker is a click on that marker.
PICK_PX = 14.0


def marker_near(comp, plot, window: str, x_sec: float, y_mhz: float):
    """The detection under a click on a Fast Graph pane, or None.

    ``window`` is 'current' or 'previous' (the pane clicked); ``x_sec`` / ``y_mhz``
    are the click in the pane's data units.  The nearest marker within
    :data:`PICK_PX` pixels wins.
    """
    boundary = comp.current_boundary() - (0 if window == "current" else 1)
    try:
        px_x, px_y = plot.getViewBox().viewPixelSize()
    except Exception:
        return None
    if not (px_x > 0 and px_y > 0):
        return None
    best, best_d = None, PICK_PX
    for m in comp.markers(boundary):
        x, y = marker_xy([m], comp.msk_mhz)
        d = float(np.hypot((x[0] - x_sec) / px_x, (y[0] - y_mhz) / px_y))
        if d <= best_d:
            best, best_d = m, d
    return best


def open_detection(eng, comp, marker) -> None:
    """Open a detection in the Analysis Window (the existing MSK144 examination).

    A decoded ping opens its saved burst WAV, as View -> Roster's right-click
    "Open in Analysis Window" does.  Any other detection opens the 15 s of the
    MSK144 engine's IQ around it, saved to the captures folder like a
    Fast Graph capture.
    """
    import time
    from pathlib import Path
    from ..sources.capture import collect_capture_iq_ending, save_capture
    from .captures import _open_analysis_window

    wav = marker.get("wav_path")
    if wav and Path(wav).exists():
        _open_analysis_window(eng, wav)
        return
    e = comp.engine_of(marker)                      # the slice that made it
    hist = float(getattr(e, "history_secs", 15))
    when = (int(marker.get("boundary", 0)) * hist) + float(marker.get("t", 0.0))
    age = time.time() - when
    iq = collect_capture_iq_ending(e, age - 7.5)          # the ping in the middle
    if iq.size == 0:
        eng.statusBar().showMessage("That detection is no longer in the IQ buffer", 4000)
        return
    wav_path, _ = save_capture(
        iq, center_freq_mhz=float(e.display_center_freq_mhz),
        source="MSK144 alongside", nb_factor=float(getattr(eng, "nb_factor", 6.0)),
        nb_enabled=True, sample_rate=int(e.sample_rate))
    eng.statusBar().showMessage(f"Capture saved: {wav_path.name}", 5000)
    _open_analysis_window(eng, wav_path)


class PrimaryMarks:
    """Detections of the main engine itself (MSK144 alone), shaped like MskCompanion.

    The engine clears its marker list every 15 s, and a decode result can come
    after that.  This keeps the last two periods (the same dicts, so results that
    the display loop writes into them show up) for the two Fast Graph panes.
    """

    def __init__(self, eng):
        self.engine = eng
        self.msk_mhz = float(getattr(eng, "calling_freq_mhz", 0.0) or 0.0)
        self.log: dict = {}

    def poll(self) -> None:
        eng = self.engine
        calling = float(getattr(eng, "calling_freq_mhz", 0.0) or 0.0)
        if abs(calling - self.msk_mhz) > 1e-9:
            self.log.clear()                 # marker frequencies are relative to it
            self.msk_mhz = calling
        for m in list(getattr(eng, "_jt9_markers", None) or []):
            if isinstance(m, dict) and m.get("id") is not None:
                self.log.setdefault(m["id"], m)
        cur = self.current_boundary()
        for k in [k for k, m in self.log.items()
                  if int(m.get("boundary", cur) or 0) < cur - 1]:
            del self.log[k]

    def current_boundary(self) -> int:
        return int(getattr(self.engine, "_ch_snr_boundary", 0) or 0)

    def markers(self, boundary: int) -> list:
        return [m for m in list(self.log.values())
                if int(m.get("boundary", -1) or -1) == int(boundary)
                and m.get("outcome") != "suppressed"]

    def span_mhz(self) -> tuple[float, float]:
        """Dial range the 48 channels search (MHz)."""
        lo = float(getattr(self.engine, "_detect_freq_min_khz", -24.5))
        span = float(getattr(self.engine, "_detect_freq_span_khz", 48.0))
        return (self.msk_mhz + (lo + 0.5) / 1000.0,
                self.msk_mhz + (lo + span - 0.5) / 1000.0)

    def engine_of(self, marker):
        return self.engine

    def engine_at(self, mhz: float):
        return self.engine


def primary_view(eng, create: bool = False):
    """The Fast Graph marker source when MSK144 runs on its own, else None."""
    from ..decode.ft8_engine import enabled_period_modes
    if (getattr(eng, "mode", "") != "MSK144" or enabled_period_modes(eng)
            or getattr(eng, "source_mode", "idle") in ("idle", "wav")):
        return None
    pv = getattr(eng, "_fg_primary", None)
    if pv is None and create:
        pv = eng._fg_primary = PrimaryMarks(eng)
    if pv is not None:
        pv.poll()
    return pv


def update(eng, freq_min: float, freq_max: float) -> None:
    """Draw (or hide) the MSK144 detections: the alongside decoder's, or the
    main engine's own when MSK144 runs alone.  Call from update_displays."""
    comp = getattr(eng, "_msk_companion", None)
    if comp is None:
        comp = primary_view(eng, create=True)
    marks = getattr(eng, "_fg_marks", None)
    if comp is None:
        if marks is not None:
            marks.set_visible(False)
        return
    if marks is None:
        marks = eng._fg_marks = FastGraphMarks(eng)
    marks.update(comp, freq_min, freq_max)
