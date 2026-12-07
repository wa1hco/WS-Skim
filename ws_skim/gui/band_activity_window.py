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
"""Band Activity window (View → Band Activity): the whole band, every mode.

A vertical waterfall of the receiver's full span.  Frequency runs across
the top; UTC time runs down the side, newest at the top, scrolling down.
Two layers, each with its own check box (remembered):

* **Waterfall** - the real signals, from the radio's IQ.  Shows activity
  the decoders miss (weak, partial or other-mode signals).
* **Detections** - one marker per decode, at its frequency and period
  (an MSK144 ping at its burst time), coloured by mode: FT8, FT4, MSK144, Q65, JT65, JT4.

The FT8, FT4 and MSK144 sub-bands (WSJT-X dial + 200…3000 Hz) are lightly
shaded in the mode colour.  No callsigns are drawn on the plot: hover a
marker for call, grid, SNR, mode, UTC time and frequency.

Decodes the false-decode filter set aside (``PeriodResult.rejected``) are
never shown: FT8/FT4 come from ``PeriodResult.decodes`` only; MSK144, Q65,
JT65 and JT4 from the decoded records of the main decode queue.

CPU: the waterfall costs nothing while the window is hidden or *Waterfall*
is off (the engine skips the FFT).  When on, the radio thread averages the
overlap-FFT power over :data:`MIN_ROW_S`-ish rows and keeps at most
:data:`MAX_COLUMNS` columns (adjacent bins averaged), in a ring buffer the
GUI repaints once a second.
"""
from __future__ import annotations

import time

import pyqtgraph as pg
from PyQt5 import QtCore, QtGui, QtWidgets

from .plot_style import style_plot
import logging
from .band_activity.settings import (
    DETECTIONS_KEY, GEOMETRY_KEY, MAX_MINUTES, MINUTES_KEY, MIN_MINUTES,
    NOISE_SHADE_KEY, NOISE_SHADE_MAX, NOISE_SHADE_MIN, OLD_GEOMETRY_KEY, SPLITTER_KEY,
    WATERFALL_KEY, _bool_setting, _noise_shade, _settings, clamp_minutes,
    clamp_noise_shade, saved_minutes, saved_noise_shade,
)
from .band_activity.waterfall import BandWaterfall, WATERFALL_CMAP, WaterfallImageItem, color_levels
from .band_activity.modes import MODE_ORDER, enabled_modes, legend_html, mode_color
from .band_activity.detections import DetectionStore, detection_from_record
from .band_activity.markers import MarkersItem, SUBBAND_ALPHA, subbands
from .band_activity.axis import QuarterMinuteAxis
from .band_activity.kiwi_drag import KIWI_PLOT_TIP, _hook_kiwi_drag

log = logging.getLogger(__name__)


# ── Window layout ──────────────────────────────────────────────────────────

#: Left (UTC) axis width, px: an 11 pt HH:MM:SS tick plus the axis title.
TIME_AXIS_WIDTH = 110
#: GUI repaint period.
TIMER_MS = 1000
#: Light-mode look for the Noise slider on the Band Activity toolbar.
NOISE_SLIDER_STYLE = """
QSlider::groove:horizontal {
    height: 6px;
    background: #d5d8de;
    border-radius: 3px;
}
QSlider::sub-page:horizontal {
    background: #8fa0b5;
    border-radius: 3px;
}
QSlider::handle:horizontal {
    background: #f7f8fa;
    border: 1px solid #5c6570;
    width: 14px;
    height: 14px;
    margin: -5px 0;
    border-radius: 7px;
}
"""


# ── Window ─────────────────────────────────────────────────────────────────


def build_window(self, view_action):
    """Create the Band Activity panel (hidden); stored as
    ``self._band_activity_win``; the engine's waterfall is ``self._band_wf``."""
    from .panel_window import _PanelWindow

    class Panel(_PanelWindow):
        def showEvent(self_, event):
            super().showEvent(event)
            _update_wanted(self_)

        def hideEvent(self_, event):
            super().hideEvent(event)
            _update_wanted(self_)

    win = Panel("WS Skim — Band Activity", view_action, self, GEOMETRY_KEY)
    win.setMinimumSize(560, 420)
    s = _settings()
    geo = s.value(GEOMETRY_KEY) or s.value(OLD_GEOMETRY_KEY)
    if geo:
        win.restoreGeometry(geo)
    else:
        win.setGeometry(QtCore.QRect(480, 50, 1000, 700))
    layout = QtWidgets.QVBoxLayout(win)
    layout.setContentsMargins(4, 4, 4, 4)

    top = QtWidgets.QHBoxLayout()
    wf_cb = QtWidgets.QCheckBox("Waterfall")
    wf_cb.setToolTip("Show the real signals across the receiver's whole span, "
                     "including ones nothing decoded")
    wf_cb.setChecked(_bool_setting(WATERFALL_KEY, True))
    top.addWidget(wf_cb)
    det_cb = QtWidgets.QCheckBox("Detections")
    det_cb.setToolTip("Mark each decode at its frequency and time, coloured by mode. "
                      "Hover over a mark for call, grid, SNR, mode, time and frequency.")
    det_cb.setChecked(_bool_setting(DETECTIONS_KEY, True))
    top.addWidget(det_cb)
    top.addSpacing(16)
    top.addWidget(QtWidgets.QLabel("History:"))
    spin = QtWidgets.QSpinBox()
    spin.setRange(MIN_MINUTES, MAX_MINUTES)
    spin.setSuffix(" min")
    spin.setToolTip("How much time the window shows, newest at the top")
    spin.setValue(saved_minutes())
    top.addWidget(spin)
    top.addSpacing(16)
    top.addWidget(QtWidgets.QLabel("Noise:"))
    light_lbl = QtWidgets.QLabel("Light")
    light_lbl.setStyleSheet("color: #333;")
    top.addWidget(light_lbl)
    noise_sl = QtWidgets.QSlider(QtCore.Qt.Horizontal)
    noise_sl.setRange(int(round(NOISE_SHADE_MIN * 100)),
                      int(round(NOISE_SHADE_MAX * 100)))
    noise_sl.setValue(int(round(saved_noise_shade() * 100)))
    noise_sl.setFixedWidth(140)
    noise_sl.setStyleSheet(NOISE_SLIDER_STYLE)
    noise_sl.setToolTip(
        "How dark the band noise is drawn, from nearly white on the left "
        "to a dark blue-grey on the right.  One setting for every band.")
    top.addWidget(noise_sl)
    dark_lbl = QtWidgets.QLabel("Dark")
    dark_lbl.setStyleSheet("color: #333;")
    top.addWidget(dark_lbl)
    top.addSpacing(16)
    legend = QtWidgets.QLabel(legend_html(app=self))
    legend.setTextFormat(QtCore.Qt.RichText)
    legend.setToolTip("Marker colours.  The same colours lightly shade each "
                      "mode's WSJT-X sub-band (dial + 200 to 3000 Hz).")
    top.addWidget(legend)
    top.addStretch(1)
    layout.addLayout(top)

    plot, img, markers = _make_plot()
    status = QtWidgets.QLabel("Waiting for the radio…")
    # Tuner 2 (RSPduo): its own pane below, on the same UTC time axis.
    plot2, img2, markers2 = _make_plot(time_label=False)
    status2 = QtWidgets.QLabel("Tuner 2")
    pane1_box = _stack_pane(plot, status)
    pane2_box = _stack_pane(plot2, status2)
    splitter = QtWidgets.QSplitter(QtCore.Qt.Vertical)
    splitter.setChildrenCollapsible(False)
    splitter.addWidget(pane1_box)
    splitter.addWidget(pane2_box)
    pane2_box.hide()
    state = s.value(SPLITTER_KEY)
    if state:
        splitter.restoreState(state)
    splitter.splitterMoved.connect(
        lambda *_a: _settings().setValue(SPLITTER_KEY, splitter.saveState()))
    layout.addWidget(splitter, stretch=1)

    span_s = spin.value() * 60.0
    wf = getattr(self, "_band_wf", None)
    if wf is None:
        wf = BandWaterfall(span_s)
        self._band_wf = wf
    else:
        wf.set_span(span_s)

    win._ba_eng = self
    win._ba_status = status
    win._ba_wf_cb = wf_cb
    win._ba_det_cb = det_cb
    win._ba_spin = spin
    win._ba_noise_slider = noise_sl
    win._ba_legend = legend
    win._ba_plot = plot
    win._ba_img = img
    win._ba_markers = markers
    win._ba_wf = wf
    win._ba_store = DetectionStore(span_s)
    win._ba_regions = []
    win._ba_subbands = []
    win._ba_subband_key = None
    win._ba_x_key = None
    win._ba_last_res = {}
    win._ba_highlight = set()
    win._ba_wf_version = None
    win._ba_rx = 1
    win._ba_splitter = splitter
    win._ba_kiwi_index = None
    win._ba_drag_timer = None
    _hook_kiwi_drag(win)

    wf2 = getattr(self, "_band_wf2", None)
    if wf2 is None:
        wf2 = BandWaterfall(span_s)
        self._band_wf2 = wf2
    else:
        wf2.set_span(span_s)
    pane2 = _Pane(win, plot2, img2, markers2, wf2, status2, pane2_box)
    win._ba_pane2 = pane2

    def on_wf(on):
        _settings().setValue(WATERFALL_KEY, bool(on))
        _update_wanted(win)
        redraw(win)

    def on_det(on):
        _settings().setValue(DETECTIONS_KEY, bool(on))
        redraw(win)

    def on_minutes(n):
        n = clamp_minutes(n)
        _settings().setValue(MINUTES_KEY, n)
        for pane in _panes(win):
            pane._ba_wf.set_span(n * 60.0)
            pane._ba_store.set_span(n * 60.0)
        redraw(win)

    def on_noise(v):
        _settings().setValue(NOISE_SHADE_KEY, clamp_noise_shade(v / 100.0))
        redraw(win)

    wf_cb.toggled.connect(on_wf)
    det_cb.toggled.connect(on_det)
    spin.valueChanged.connect(on_minutes)
    noise_sl.valueChanged.connect(on_noise)
    plot.scene().sigMouseMoved.connect(lambda pos: _hover(win, pos))
    plot2.scene().sigMouseMoved.connect(lambda pos: _hover(pane2, pos))

    self._band_activity_win = win
    win.hide()
    _update_wanted(win)               # record from the start, window open or not
    timer = QtCore.QTimer(win)
    timer.setInterval(TIMER_MS)
    timer.timeout.connect(lambda: tick(self, win))
    timer.start()
    win._ba_timer = timer
    return win


def _stack_pane(plot, status):
    """One splitter row: the waterfall, with its description line underneath.

    The line used to sit at the top of each extra pane, which made it look
    like the caption of the waterfall above and left the bottom waterfall
    with nothing under it.
    """
    box = QtWidgets.QWidget()
    lay = QtWidgets.QVBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(2)
    lay.addWidget(plot, stretch=1)
    status.setSizePolicy(QtWidgets.QSizePolicy.Preferred,
                         QtWidgets.QSizePolicy.Fixed)
    lay.addWidget(status)
    return box


def _make_plot(time_label: bool = True):
    """One waterfall pane: ``(PlotWidget, ImageItem, MarkersItem)``."""
    axis = QuarterMinuteAxis()
    plot = pg.PlotWidget(axisItems={"left": axis})
    plot.setBackground("w")
    plot.showAxis("top")
    plot.hideAxis("bottom")
    plot.setLabel("top", "Frequency (MHz)")
    if time_label:
        plot.setLabel("left", "Time (UTC)")
    style_plot(plot)
    for name in ("top", "left"):
        plot.getAxis(name).setPen("k")
        plot.getAxis(name).setTextPen("k")
    plot.getAxis("left").setWidth(TIME_AXIS_WIDTH)      # room for "22:13:30"
    plot.showGrid(x=True, y=True, alpha=0.18)
    vb = plot.getViewBox()
    vb.disableAutoRange()
    # Wheel and drag zoom frequency only; time follows the History setting.
    vb.setMouseEnabled(x=True, y=False)

    img = WaterfallImageItem()
    img.setColorMap(WATERFALL_CMAP)
    img.setZValue(0)
    plot.addItem(img)
    markers = MarkersItem()
    markers.setZValue(10)
    plot.addItem(markers)
    return plot, img, markers


class _Pane:
    """Tuner 2's pane: its own plot, waterfall, detections and status line,
    sharing the window's Waterfall / Detections / History controls."""

    def __init__(self, win, plot, img, markers, wf, status, box):
        self._ba_win = win
        self._ba_box = box
        self._ba_eng = None
        self._ba_rx = 2
        self._ba_status = status
        self._ba_wf_cb = win._ba_wf_cb
        self._ba_det_cb = win._ba_det_cb
        self._ba_spin = win._ba_spin
        self._ba_plot = plot
        self._ba_img = img
        self._ba_markers = markers
        self._ba_wf = wf
        self._ba_store = DetectionStore(win._ba_store.span_s)
        self._ba_regions = []
        self._ba_subbands = []
        self._ba_subband_key = None
        self._ba_x_key = None
        self._ba_last_res = {}
        self._ba_highlight = win._ba_highlight
        self._ba_wf_version = None
        self._ba_kiwi_index = None
        self._ba_drag_timer = None

    def isVisible(self) -> bool:                    # noqa: N802 (Qt name)
        return self._ba_win.isVisible() and self._ba_box.isVisible()


def _panes(win) -> list:
    out = [win]
    p2 = getattr(win, "_ba_pane2", None)
    if p2 is not None:
        out.append(p2)
    out.extend(getattr(win, "_ba_kiwi_panes", None) or [])
    return out


def _update_wanted(win) -> None:
    """The engine records waterfall rows whenever Waterfall is ticked, even
    while the window is hidden, minimised or being moved, so the picture is
    still there when it comes back.  A gap while unticked shows as blank rows."""
    for pane in _panes(win):
        wf = getattr(pane, "_ba_wf", None)
        if wf is not None:
            wf.wanted = bool(win._ba_wf_cb.isChecked())


def note_decode_record(win, rec: dict) -> None:
    """Main decode queue → MSK144 detections (GUI thread)."""
    if win is None:
        return
    pane = win
    rx = rec.get("rx")
    for extra in _panes(win)[1:]:
        if extra._ba_rx == rx and not extra._ba_box.isHidden():
            pane = extra
            break
    try:
        pane._ba_store.add(detection_from_record(rec))
    except Exception:
        log.warning('failed to add a decode to the band-activity store', exc_info=True)


def _latest_results(eng) -> dict:
    out = dict(getattr(eng, "_ft8_results", None) or {})
    res = getattr(eng, "_ft8_result", None)
    if res is not None and res.mode not in out:
        out[res.mode] = res
    return out


def _collect(pane, eng) -> None:
    for mode, res in _latest_results(eng).items():
        if res is pane._ba_last_res.get(mode):
            continue
        pane._ba_last_res[mode] = res
        pane._ba_store.add_period_result(res)


def _sync_pane2(eng, win) -> None:
    """Show Tuner 2's pane while receiver 2 is wanted; follow its engine."""
    p2 = getattr(win, "_ba_pane2", None)
    if p2 is None:
        return
    rx = getattr(eng, "rx2", None)
    p2._ba_eng = rx.engine if rx is not None else None
    if p2._ba_eng is not None:
        p2._ba_eng._band_wf = p2._ba_wf
    from ..sources import receivers
    show = bool(getattr(eng, "_rx2_enabled", False)) and (
        getattr(eng, "source_mode", "idle") in receivers.DUAL_SOURCES)
    if p2._ba_box.isHidden() == show:
        p2._ba_box.setVisible(show)
    if p2._ba_eng is not None:
        _collect(p2, p2._ba_eng)


def _band_title(freq_mhz: float) -> str:
    try:
        f = float(freq_mhz)
    except (TypeError, ValueError):
        return "KiwiSDR"
    from ..wsjtx.wsjtx_udp import band_label
    return f"{band_label(int(round(f * 1e6)))}  {f:.3f}"


def _ensure_kiwi_panes(win, n: int) -> list:
    """Create extra Band Activity panes so each enabled Kiwi slot has one."""
    extras = getattr(win, "_ba_kiwi_panes", None)
    if extras is None:
        extras = []
        win._ba_kiwi_panes = extras
    splitter = getattr(win, "_ba_splitter", None)
    if splitter is None:
        return extras
    span_s = win._ba_spin.value() * 60.0
    while len(extras) < n:
        plot, img, markers = _make_plot(time_label=False)
        status = QtWidgets.QLabel("KiwiSDR")
        box = _stack_pane(plot, status)
        splitter.addWidget(box)
        wf = BandWaterfall(span_s)
        pane = _Pane(win, plot, img, markers, wf, status, box)
        extras.append(pane)
        _hook_kiwi_drag(pane)
        plot.scene().sigMouseMoved.connect(lambda pos, p=pane: _hover(p, pos))
    return extras


def _sync_kiwi_panes(eng, win) -> None:
    """One Band Activity pane per enabled KiwiSDR slot."""
    from ..sources.kiwi_rx import slot_views

    is_kiwi = getattr(eng, "source_mode", "") == "kiwi"
    views = slot_views(eng) if is_kiwi else []
    p2 = getattr(win, "_ba_pane2", None)
    if is_kiwi and p2 is not None and not p2._ba_box.isHidden():
        p2._ba_box.hide()

    extras_needed = views[1:] if is_kiwi else []
    panes = _ensure_kiwi_panes(win, len(extras_needed))
    wfs = getattr(eng, "_kiwi_band_wfs", None)
    if wfs is None:
        wfs = {}
        eng._kiwi_band_wfs = wfs
    for pane, (index, slot_eng, freq) in zip(panes, extras_needed):
        # Keep one waterfall buffer per slot index across pane reuse.
        wf = wfs.get(index)
        if wf is None:
            wf = pane._ba_wf
            wfs[index] = wf
        elif pane._ba_wf is not wf:
            pane._ba_wf = wf
        pane._ba_eng = slot_eng
        pane._ba_kiwi_index = index
        pane._ba_status.setToolTip(KIWI_PLOT_TIP)
        pane._ba_rx = getattr(slot_eng, "rx_id", None)
        if slot_eng is not None:
            slot_eng._band_wf = pane._ba_wf
            _collect(pane, slot_eng)
        pane._ba_label = _band_title(freq)
        if pane._ba_box.isHidden():
            pane._ba_box.setVisible(True)
    # A pane made or re-pointed just now holds a waterfall nobody has asked
    # the engine to fill yet; without this it stays blank for good.
    _update_wanted(win)
    for pane in panes[len(extras_needed):]:
        if not pane._ba_box.isHidden():
            pane._ba_box.hide()
        pane._ba_eng = None
        pane._ba_kiwi_index = None
        pane._ba_label = None

    if is_kiwi and views:
        win._ba_label = _band_title(views[0][2])
        win._ba_kiwi_index = views[0][0]
        win._ba_status.setToolTip(KIWI_PLOT_TIP)
    else:
        win._ba_label = None
        if getattr(win, "_ba_kiwi_index", None) is not None:
            win._ba_status.setToolTip("")
        win._ba_kiwi_index = None


def tick(eng, win, now: float | None = None) -> None:
    """Once a second: collect FT8/FT4 periods; repaint while visible."""
    try:
        _collect(win, eng)
        _sync_pane2(eng, win)
        _sync_kiwi_panes(eng, win)
        if win.isVisible():
            redraw(win, now=now)
        else:
            for pane in _panes(win):
                pane._ba_store.trim(now)
    except Exception as e:                       # never let a bad frame kill the panel
        win._ba_status.setText(f"redraw error: {e}")


def _now(win, snap, now: float | None) -> float:
    if now is not None:
        return float(now)
    eng = getattr(win, "_ba_eng", None)
    if getattr(eng, "source_mode", "") == "wav":
        # Replay: follow the file's clock, not the wall clock.
        cands = [x for x in (snap[2] if snap else None, win._ba_store.newest())
                 if x is not None]
        if cands:
            return max(cands)
    return time.time()


def _x_span(win, snap) -> tuple[float, float] | None:
    if snap is not None:
        return snap[3], snap[4]
    span = win._ba_wf.span_mhz()
    if span is not None:
        return span
    eng = getattr(win, "_ba_eng", None)
    center = getattr(eng, "center_freq_mhz", None)
    bw = getattr(eng, "bandwidth_hz", None)
    fs = bw if bw else getattr(eng, "sample_rate", None)
    try:
        if center and fs:
            return float(center) - float(fs) / 2e6, float(center) + float(fs) / 2e6
    except (TypeError, ValueError):
        pass
    items = win._ba_store.items
    if items:
        lo = min(d.f_lo_mhz for d in items)
        hi = max(d.f_hi_mhz for d in items)
        pad = max(0.001, 0.05 * (hi - lo))
        return lo - pad, hi + pad
    return None


def redraw(win, now: float | None = None) -> None:
    """Repaint the window's panes (both receivers share the time axis)."""
    t_top = _redraw_pane(win, now)
    for pane in _panes(win)[1:]:
        if pane._ba_box.isVisible():
            _redraw_pane(pane, t_top if now is None else now)


def _redraw_pane(win, now: float | None = None) -> float:
    show_wf = win._ba_wf_cb.isChecked()
    show_det = win._ba_det_cb.isChecked()
    snap = win._ba_wf.snapshot() if show_wf else None
    t_top = _now(win, snap, now)
    span_s = win._ba_spin.value() * 60.0
    win._ba_store.trim(t_top)

    if snap is not None:
        rows, t0, t1, f0, f1 = snap
        lo, hi = color_levels(rows, shade=_noise_shade(win))
        # ImageItem: first index = x (frequency), second = y (time, up).
        win._ba_img.setImage(rows.T, autoLevels=False, levels=(lo, hi))
        win._ba_img.setRect(QtCore.QRectF(f0, t0, f1 - f0, t1 - t0))
        win._ba_img.show()
    else:
        win._ba_img.hide()

    if show_det:
        win._ba_markers.set_detections(win._ba_store.items, win._ba_highlight,
                                       translucent=show_wf)
        win._ba_markers.show()
    else:
        win._ba_markers.set_detections([])
        win._ba_markers.hide()

    xs = _x_span(win, snap)
    vb = win._ba_plot.getViewBox()
    vb.disableAutoRange()
    vb.setYRange(t_top - span_s, t_top, padding=0)
    if xs is not None:
        key = (round(xs[0], 6), round(xs[1], 6))
        if key != win._ba_x_key:                 # new band/span: show it all
            vb.setXRange(xs[0], xs[1], padding=0)
            win._ba_x_key = key
        _sync_subbands(win, xs)
    _update_status(win, snap, show_wf, show_det)
    return t_top


def _sync_subbands(win, xs) -> None:
    modes = enabled_modes(getattr(win, "_ba_eng", None))
    key = (round(xs[0], 6), round(xs[1], 6), modes)
    if key == win._ba_subband_key:
        return
    win._ba_subband_key = key
    bands = subbands(*xs, modes=modes)
    regions = win._ba_regions
    for i, (mode, lo, hi, _dial) in enumerate(bands):
        r, g, b = mode_color(mode)
        if i < len(regions):
            reg = regions[i]
            reg.setRegion((lo, hi))
        else:
            reg = pg.LinearRegionItem(values=(lo, hi), orientation="vertical",
                                      movable=False, pen=pg.mkPen(None))
            reg.setZValue(2)
            win._ba_plot.addItem(reg)
            regions.append(reg)
        reg.setBrush(pg.mkBrush(r, g, b, SUBBAND_ALPHA))
        reg.show()
    for reg in regions[len(bands):]:
        reg.hide()
    win._ba_subbands = bands


def _update_status(win, snap, show_wf: bool, show_det: bool) -> None:
    parts = []
    if show_det:
        c = win._ba_store.counts()
        calls = {d.call for d in win._ba_store.items if d.call}
        parts.append(" · ".join(f"{m} {c.get(m, 0)}" for m in MODE_ORDER if c.get(m, 0))
                     or "no decodes yet")
        parts.append(f"{len(calls)} stations in {win._ba_spin.value()} min")
    if show_wf:
        parts.append("waterfall: waiting for the radio…" if snap is None
                     else f"waterfall {snap[3]:.3f}–{snap[4]:.3f} MHz")
    if not parts:
        parts.append("Tick Waterfall or Detections to show the band")
    text = "  ·  ".join(parts)
    label = getattr(win, "_ba_label", None)
    if label:
        text = f"{label}:  {text}"
    else:
        rx = getattr(win, "_ba_rx", 1)
        pane2 = getattr(win, "_ba_pane2", None)
        if rx == 2 or pane2 is not None and not pane2._ba_box.isHidden():
            name = f"Tuner {rx}"
            eng = getattr(win, "_ba_eng", None)
            f = getattr(eng, "calling_freq_mhz", None)
            if f:
                from ..wsjtx.wsjtx_udp import band_label
                name += f" — {band_label(int(round(float(f) * 1e6)))} {float(f):.3f}"
            if eng is None and rx == 2:
                text = "waiting for Tuner 2…"
            text = f"{name}:  {text}"
    win._ba_status.setText(text)


def subband_at(win, f_mhz: float):
    for mode, lo, hi, dial in getattr(win, "_ba_subbands", []):
        if lo <= f_mhz <= hi:
            return mode, dial
    return None


def tooltip_at(win, f_mhz: float, t: float, px_mhz: float, py_s: float) -> str | None:
    """Text for the mouse at (``f_mhz``, ``t``): a marker, else a sub-band."""
    if win._ba_det_cb.isChecked():
        d = win._ba_store.nearest(f_mhz, t, f_tol_mhz=4.0 * px_mhz, t_tol_s=3.0 * py_s)
        if d is not None:
            return d.tooltip()
    sb = subband_at(win, f_mhz)
    if sb is not None:
        return f"{sb[0]} sub-band (dial {sb[1]:.4f} MHz)"
    return None


def _hover(win, scene_pos) -> None:
    try:
        vb = win._ba_plot.getViewBox()
        if not vb.sceneBoundingRect().contains(scene_pos):
            QtWidgets.QToolTip.hideText()
            return
        p = vb.mapSceneToView(scene_pos)
        px, py = vb.viewPixelSize()
        text = tooltip_at(win, p.x(), p.y(), float(px), float(py))
        if text is None:
            QtWidgets.QToolTip.hideText()
            return
        QtWidgets.QToolTip.showText(QtGui.QCursor.pos(), text, win._ba_plot)
    except Exception:
        log.debug('%s: ignored error', '_hover', exc_info=True)
