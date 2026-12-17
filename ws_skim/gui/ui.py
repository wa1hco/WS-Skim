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
"""Main window layout (``setup_ui``) and Help → About for the radio IQ visualizer.

The rest of the main window lives beside this module: the menu bar in
``menus.py``, the band toolbar in ``toolbar.py``, the band tables in
``bands.py``, the panel window base in ``panel_window.py``, the slider
handlers in ``level_controls.py``, receiver and band selection in
``source_select.py`` and IQ capture handling in ``captures.py``.

Window structure
----------------
Main window (QMainWindow)
    Menu bar:
        File — captures, screenshots, quit
        Mode — FT8 / FT4 / MSK144 (synced with Bands & Modes)
        View — show/hide each panel window
        Diagnostics, Help (last)
    Central widget:
        Modular status page (Receiver, Bands & Modes, Decoding,
        Spots and reporting, Updates)
    Status bar:
        Live power / packet stats  |  tuned-frequency label  |  UTC clock

Free-floating panel windows (QWidget with Qt.Window flag)
    Fast Graph          Accumulated + real-time IQ spectrograms; IQ colour-scale sliders.
    Tone Detection SNR  Per-channel squared-domain SNR image with threshold markers.
    IQ / Noise Blanker  IQ magnitude time-domain plot + noise blanker controls.
    Flex Radio          Flex Radio status and DAXIQ stream info.
    USRP B210           USRP B210 gain/antenna controls and IF stream info.
    Airspy HF+          Airspy HF+ IF stream info.
    RTL-SDR             RTL-SDR IF stream info.

Each panel window:
  - can be moved and resized independently on any monitor
  - hides (rather than closes) when the user clicks its X button
  - has its position, size, and visibility persisted in QSettings
"""

import subprocess

from PyQt5 import QtWidgets, QtCore
import pyqtgraph as pg

from ..buildinfo import display_version
from .widgets import ClickableImageItem
from .plot_style import (
    AXIS_LEFT_WIDTH, RULER_MAX_HEIGHT, RULER_MIN_HEIGHT, style_plot,
)
from .panel_window import _PanelWindow
from .captures import _open_analysis_window, _restore_decode_history
from .menus import build_menus
from .toolbar import build_band_toolbar


def _get_version_string():
    """Return a version string from git: hash, date, and subject line."""
    try:
        commit = subprocess.check_output(
            ["git", "log", "-1", "--format=%h  %cd  %s", "--date=short"],
            stderr=subprocess.DEVNULL,
        ).decode().strip()
        dirty = subprocess.check_output(
            ["git", "status", "--porcelain"],
            stderr=subprocess.DEVNULL,
        ).decode().strip()
        return commit + ("  (modified)" if dirty else "")
    except Exception:
        return "unknown"


def setup_ui(self):
    """Build the main window and all free-floating panel windows."""
    from ..processing import DETECT_THRESH_DB
    from ..dsp.channelizer import N_CHANNELS
    from .visualizer import _SETTINGS
    from .source_windows.iq_nb import setup_iq_nb_window
    from .source_windows.flex import setup_flex_window
    from .source_windows.usrp import setup_usrp_window
    from .source_windows.airspy import setup_airspy_window
    from .source_windows.rtlsdr import setup_rtlsdr_window
    from .source_windows.sdrangel import setup_sdrangel_window
    from .source_windows.sdrconnect import setup_sdrconnect_window
    from .source_windows.kiwi import setup_kiwi_window
    from .reporting_window import setup_reporting_window
    from .transceiver_window import setup_transceiver_window
    from .map65_window import setup_map65_window
    from .screenshot_window import setup_screenshot_window
    from .band_map_window import setup_band_map_window

    self.setWindowTitle(f'WS Skim v{display_version()}  —  {self.center_freq_mhz:.3f} MHz')
    self.setGeometry(50, 50, 620, 860)

    _menus = build_menus(self)
    menu_bar = _menus["menu_bar"]
    view_menu = _menus["view_menu"]
    airspy_action = _menus["airspy_action"]
    analysis_action = _menus["analysis_action"]
    band_map_action = _menus["band_map_action"]
    cand_map_action = _menus["cand_map_action"]
    det_action = _menus["det_action"]
    fg_action = _menus["fg_action"]
    flex_action = _menus["flex_action"]
    iq_nb_action = _menus["iq_nb_action"]
    kiwi_action = _menus["kiwi_action"]
    map65_action = _menus["map65_action"]
    reporting_action = _menus["reporting_action"]
    roster_action = _menus["roster_action"]
    rtlsdr_action = _menus["rtlsdr_action"]
    screenshot_action = _menus["screenshot_action"]
    sdrangel_action = _menus["sdrangel_action"]
    sdrconnect_action = _menus["sdrconnect_action"]
    sync_det_action = _menus["sync_det_action"]
    trx_action = _menus["trx_action"]
    usrp_action = _menus["usrp_action"]

    build_band_toolbar(self)

    # ── Colour map (shared by all image items) ────────────────────────────────
    pg.setConfigOptions(antialias=True)
    colors = [
        (0, 0, 0), (0, 0, 64), (0, 0, 128), (0, 64, 192),
        (0, 128, 255), (64, 192, 255), (128, 255, 255),
        (255, 255, 128), (255, 255, 255),
    ]
    positions = [i / 8.0 for i in range(9)]
    colormap = pg.ColorMap(positions, colors)

    # ── Plot widgets ──────────────────────────────────────────────────────────
    # No titles — saves vertical space.  H/V identity shown via Y-axis label.
    # Time axis: carried by a dedicated ruler widget (viewbox collapsed to 0 px)
    # placed below all data plots.  All data plots permanently hide their bottom
    # axis so every data viewbox gets identical height (stretch=1 with no axis).
    _time_ticks = [[(i, str(i)) for i in range(self.history_secs + 1)]]

    def _plot(*args, **kwargs):
        w = pg.PlotWidget(*args, **kwargs)
        style_plot(w)
        return w

    def _make_time_ruler():
        """PlotWidget with viewbox collapsed to zero — just a time axis bar."""
        _r = _plot()
        _r.getAxis('left').setWidth(AXIS_LEFT_WIDTH)
        _r.getAxis('left').hide()
        _r.getAxis('right').hide()
        _r.getAxis('top').hide()
        _r.getAxis('bottom').setTicks(_time_ticks)
        _r.setXRange(0, float(self.history_secs) + 0.5, padding=0)
        _r.getViewBox().disableAutoRange()
        # Collapse the viewbox row (row 2) in PlotItem's internal GraphicsLayout
        _pi = _r.getPlotItem()
        for _row in (0, 1, 2):   # title, top-axis, viewbox
            _pi.layout.setRowMaximumHeight(_row, 0)
            _pi.layout.setRowMinimumHeight(_row, 0)
        _r.setMinimumHeight(RULER_MIN_HEIGHT)
        _r.setMaximumHeight(RULER_MAX_HEIGHT)
        return _r

    self.realtime_plot = _plot()
    self.realtime_plot.setLabel('left', 'H  Freq (MHz)')
    self.realtime_plot.getAxis('bottom').hide()
    self.realtime_plot.getViewBox().disableAutoRange()
    self.realtime_img = ClickableImageItem(axisOrder='col-major')
    self.realtime_plot.addItem(self.realtime_img)
    self.realtime_plot.setAspectLocked(False)
    self.realtime_img.setColorMap(colormap)
    self.realtime_plot.setXRange(0, float(self.history_secs) + 0.5, padding=0)
    self.realtime_plot.getAxis('bottom').setTicks(_time_ticks)
    self.realtime_img.sigClicked.connect(
        lambda x, y, mod: self._on_fast_graph_click(x, y, mod, window='current')
    )

    self.spectrogram_plot = _plot()
    self.spectrogram_plot.setLabel('left', 'H  Freq (MHz)')
    self.spectrogram_plot.getAxis('bottom').hide()
    self.spectrogram_plot.getViewBox().disableAutoRange()
    self.spectrogram_plot.getAxis('bottom').setTicks(_time_ticks)
    self.spectrogram_img = ClickableImageItem(axisOrder='col-major')
    self.spectrogram_plot.addItem(self.spectrogram_img)
    self.spectrogram_plot.setAspectLocked(False)
    self.spectrogram_img.setColorMap(colormap)
    self.spectrogram_img.sigClicked.connect(
        lambda x, y, mod: self._on_fast_graph_click(x, y, mod, window='previous')
    )

    # V-channel panes (dual-pol only — hidden in single-pol mode).
    # Bottom axis always hidden — the shared time ruler widget carries the scale.
    self.realtime_plot_v = _plot()
    self.realtime_plot_v.setLabel('left', 'V  Freq (MHz)')
    self.realtime_plot_v.getAxis('bottom').hide()
    self.realtime_plot_v.getAxis('bottom').setTicks(_time_ticks)
    self.realtime_plot_v.getViewBox().disableAutoRange()
    self.realtime_img_v = ClickableImageItem(axisOrder='col-major')
    self.realtime_plot_v.addItem(self.realtime_img_v)
    self.realtime_plot_v.setAspectLocked(False)
    self.realtime_img_v.setColorMap(colormap)
    self.realtime_plot_v.setXRange(0, float(self.history_secs) + 0.5, padding=0)
    self.realtime_img_v.sigClicked.connect(
        lambda x, y, mod: self._on_fast_graph_click(x, y, mod, window='current')
    )

    self.spectrogram_plot_v = _plot()
    self.spectrogram_plot_v.setLabel('left', 'V  Freq (MHz)')
    self.spectrogram_plot_v.getAxis('bottom').hide()
    self.spectrogram_plot_v.getAxis('bottom').setTicks(_time_ticks)
    self.spectrogram_plot_v.getViewBox().disableAutoRange()
    self.spectrogram_img_v = ClickableImageItem(axisOrder='col-major')
    self.spectrogram_plot_v.addItem(self.spectrogram_img_v)
    self.spectrogram_plot_v.setAspectLocked(False)
    self.spectrogram_img_v.setColorMap(colormap)
    self.spectrogram_plot_v.setXRange(0, float(self.history_secs) + 0.5, padding=0)
    self.spectrogram_img_v.sigClicked.connect(
        lambda x, y, mod: self._on_fast_graph_click(x, y, mod, window='previous')
    )
    self.realtime_plot_v.hide()
    self.spectrogram_plot.hide()    # shown only for live sources
    self.spectrogram_plot_v.hide()

    # Heatmap Y: logging dial offset kHz (fc_hz−1500)/1000 for markers; coarse IF = s×1 kHz + offset.
    _half_ch = N_CHANNELS // 2
    self._detect_freq_min_khz  = -(float(_half_ch) + 0.5)  # −24.5 kHz: channel k center aligns to y=k kHz
    self._detect_freq_span_khz =  float(N_CHANNELS)        # 48 kHz span unchanged

    _detect_title = (f"Channel Detection SNR  (threshold {DETECT_THRESH_DB:.0f} dB above noise)"
                     f"   circles: green=decoded  red=running  orange=no_decode")
    self.ch_detect_plot = _plot(title="H — " + _detect_title)
    self.ch_detect_plot.setLabel('left', 'Dial offset (kHz)')
    self.ch_detect_plot.setAspectLocked(False)
    self.ch_detect_img = pg.ImageItem(axisOrder='col-major')
    self.ch_detect_plot.addItem(self.ch_detect_img)
    self.ch_detect_img.setColorMap(colormap)
    self.ch_detect_curve_cyan   = pg.PlotCurveItem(pen=pg.mkPen((0,  220, 220),   width=1.5))  # SPD decoded
    self.ch_detect_curve_green  = pg.PlotCurveItem(pen=pg.mkPen('g',             width=1.5))  # jt9 decoded
    self.ch_detect_curve_red    = pg.PlotCurveItem(pen=pg.mkPen('r',             width=1.5))  # running
    self.ch_detect_curve_orange = pg.PlotCurveItem(pen=pg.mkPen((255, 140, 0),   width=1.5))  # no decode
    self.ch_detect_plot.addItem(self.ch_detect_curve_cyan)
    self.ch_detect_plot.addItem(self.ch_detect_curve_green)
    self.ch_detect_plot.addItem(self.ch_detect_curve_red)
    self.ch_detect_plot.addItem(self.ch_detect_curve_orange)
    self.ch_detect_plot.setXRange(0, 15.5, padding=0)
    self.ch_detect_plot.getAxis('bottom').hide()
    self.ch_detect_plot.setYRange(
        self._detect_freq_min_khz - 0.5,
        self._detect_freq_min_khz + self._detect_freq_span_khz + 0.5,
        padding=0,
    )

    # V-channel detection heatmap (hidden in single-pol mode)
    self.ch_detect_plot_v = _plot(title="V — " + _detect_title)
    self.ch_detect_plot_v.setLabel('left', 'Dial offset (kHz)')
    self.ch_detect_plot_v.getAxis('bottom').hide()
    self.ch_detect_plot_v.setAspectLocked(False)
    self.ch_detect_img_v = pg.ImageItem(axisOrder='col-major')
    self.ch_detect_plot_v.addItem(self.ch_detect_img_v)
    self.ch_detect_img_v.setColorMap(colormap)
    self.ch_detect_curve_cyan_v   = pg.PlotCurveItem(pen=pg.mkPen((0,  220, 220), width=1.5))  # SPD decoded
    self.ch_detect_curve_green_v  = pg.PlotCurveItem(pen=pg.mkPen('g',           width=1.5))  # jt9 decoded
    self.ch_detect_curve_red_v    = pg.PlotCurveItem(pen=pg.mkPen('r',           width=1.5))  # running
    self.ch_detect_curve_orange_v = pg.PlotCurveItem(pen=pg.mkPen((255, 140, 0), width=1.5))  # no decode
    self.ch_detect_plot_v.addItem(self.ch_detect_curve_cyan_v)
    self.ch_detect_plot_v.addItem(self.ch_detect_curve_green_v)
    self.ch_detect_plot_v.addItem(self.ch_detect_curve_red_v)
    self.ch_detect_plot_v.addItem(self.ch_detect_curve_orange_v)
    self.ch_detect_plot_v.setXRange(0, 15.5, padding=0)
    self.ch_detect_plot_v.setYRange(
        self._detect_freq_min_khz - 0.5,
        self._detect_freq_min_khz + self._detect_freq_span_khz + 0.5,
        padding=0,
    )
    self.ch_detect_plot_v.hide()

    # ── TFMF time-frequency surface (replaces channels×time sync heatmap) ───────
    # Shows the 2D matched-filter SNR surface (time on X, audio freq on Y) for
    # the most recently triggered channel.  Computed once per 15-s period at the
    # boundary; rendered by displays.py.  Peak-picked candidates appear as yellow
    # scatter dots.  Decode-lifecycle circles (cyan/green/red/orange) remain for
    # cross-referencing decodes, but are not redrawn on this panel (they live on
    # the tone-detection heatmap which retains the full-bandwidth channel view).
    _sync_title = ("TFMF Peak Detection  (dual-sync template, ±24 kHz wideband)"
                   "   yellow dots = peak-picked candidates")
    self.sync_detect_plot = _plot(title="H — " + _sync_title)
    self.sync_detect_plot.setLabel('left', 'Audio freq (kHz)')
    self.sync_detect_plot.setLabel('bottom', 'Time in period (s)')
    self.sync_detect_plot.setAspectLocked(False)
    self.sync_detect_img = pg.ImageItem(axisOrder='col-major')
    self.sync_detect_plot.addItem(self.sync_detect_img)
    self.sync_detect_img.setColorMap(colormap)
    self.sync_detect_scatter = pg.ScatterPlotItem(
        size=8, pen=pg.mkPen('y', width=1.5), brush=pg.mkBrush(None),
        symbol='o',
    )
    self.sync_detect_plot.addItem(self.sync_detect_scatter)
    # Keep curve items so existing code that addresses them by name doesn't fail,
    # but do not add them to the plot — they're no longer drawn here.
    self.sync_detect_curve_cyan   = pg.PlotCurveItem()
    self.sync_detect_curve_green  = pg.PlotCurveItem()
    self.sync_detect_curve_red    = pg.PlotCurveItem()
    self.sync_detect_curve_orange = pg.PlotCurveItem()
    self.sync_detect_plot.setXRange(0, 15.5, padding=0)
    # Hide this plot's own bottom axis — the shared time_ruler at the bottom
    # of the sync_detect window already carries the time scale (same
    # convention as realtime_plot in the fast-graph window).  Without this
    # hide, both axes render and the panel shows two redundant time scales.
    self.sync_detect_plot.getAxis('bottom').hide()
    self.sync_detect_plot.setYRange(-24.5, 24.5, padding=0)

    self.sync_detect_plot_v = _plot(title="V — " + _sync_title)
    self.sync_detect_plot_v.setLabel('left', 'Audio freq (kHz)')
    # Bottom axis hidden — shared time_ruler at the bottom of the window
    # carries the scale (same convention as H, see comment above).
    self.sync_detect_plot_v.getAxis('bottom').hide()
    self.sync_detect_plot_v.setAspectLocked(False)
    self.sync_detect_img_v = pg.ImageItem(axisOrder='col-major')
    self.sync_detect_plot_v.addItem(self.sync_detect_img_v)
    self.sync_detect_img_v.setColorMap(colormap)
    self.sync_detect_scatter_v = pg.ScatterPlotItem(
        size=8, pen=pg.mkPen('y', width=1.5), brush=pg.mkBrush(None),
        symbol='o',
    )
    self.sync_detect_plot_v.addItem(self.sync_detect_scatter_v)
    self.sync_detect_curve_cyan_v   = pg.PlotCurveItem()
    self.sync_detect_curve_green_v  = pg.PlotCurveItem()
    self.sync_detect_curve_red_v    = pg.PlotCurveItem()
    self.sync_detect_curve_orange_v = pg.PlotCurveItem()
    self.sync_detect_plot_v.setXRange(0, 15.5, padding=0)
    self.sync_detect_plot_v.setYRange(-24.5, 24.5, padding=0)
    self.sync_detect_plot_v.hide()
    self.sync_detect_plot.getViewBox().disableAutoRange()
    # Lock V's range too — without this, when the V panel becomes visible
    # (after a resize / dual-pol switch) its viewbox auto-fits and the
    # scatter dots end up at the right data coords but the image at a
    # different visible region.
    self.sync_detect_plot_v.getViewBox().disableAutoRange()

    # Do NOT setXLink here — PyQtGraph's link is bidirectional and would
    # override explicit setXRange calls on realtime_plot.
    self.realtime_plot.getViewBox().disableAutoRange()
    self.spectrogram_plot.getViewBox().disableAutoRange()
    self.ch_detect_plot.getViewBox().disableAutoRange()

    # ── Slider bar helper ─────────────────────────────────────────────────────
    def _make_slider_bar(title, min_label_ref, min_range, min_default,
                         max_label_ref, max_range, max_default,
                         min_slot, max_slot, tick_interval, scale=1):
        """Build a labelled min/max slider bar.

        *scale* divides slider integer positions to produce the displayed dB
        value.  scale=2 gives 0.5 dB resolution; scale=1 (default) gives 1 dB.
        *min_default* and *max_default* are the actual dB values (floats);
        the slider is initialised to round(value * scale).
        """
        bar = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(bar)
        row.setContentsMargins(6, 2, 6, 2)
        row.setSpacing(8)
        row.addWidget(QtWidgets.QLabel(f"<b>{title}</b>"))
        _fmt = (lambda v: f"{v:.1f}") if scale > 1 else (lambda v: f"{int(v)}")
        min_lbl = QtWidgets.QLabel(f"Min: {_fmt(min_default)} dB")
        setattr(self, min_label_ref, min_lbl)
        row.addWidget(min_lbl)
        min_sl = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        min_sl.setMinimum(min_range[0]); min_sl.setMaximum(min_range[1])
        min_sl.setValue(round(min_default * scale))
        min_sl.setTickPosition(QtWidgets.QSlider.TicksBelow)
        min_sl.setTickInterval(tick_interval)
        min_sl.valueChanged.connect(min_slot)
        row.addWidget(min_sl, stretch=1)
        max_lbl = QtWidgets.QLabel(f"Max: {_fmt(max_default)} dB")
        setattr(self, max_label_ref, max_lbl)
        row.addWidget(max_lbl)
        max_sl = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        max_sl.setMinimum(max_range[0]); max_sl.setMaximum(max_range[1])
        max_sl.setValue(round(max_default * scale))
        max_sl.setTickPosition(QtWidgets.QSlider.TicksBelow)
        max_sl.setTickInterval(tick_interval)
        max_sl.valueChanged.connect(max_slot)
        row.addWidget(max_sl, stretch=1)
        bar.setFixedHeight(54)
        return bar

    # ── Central widget: program status (decodes are in View → Roster) ──────
    # ── Panel window: Fast Graph ──────────────────────────────────────────────
    iq_sliders = _make_slider_bar(
        "IQ Color Scale",
        "min_level_label",  (-150, -20),  self.min_level,
        "max_level_label",  (-100,   0),  self.max_level,
        self.on_min_level_changed, self.on_max_level_changed, 10,
    )
    self._fast_graph_win = _PanelWindow("WS Skim — MSK144 Fast Graph", fg_action, self, 'fast_graph_geometry')
    self._fast_graph_win.setMinimumSize(500, 350)

    # Thin separator between the two 15-second pairs (current / previous).
    # Shown only when the previous pair is visible (live source).
    self._fg_pair_sep = QtWidgets.QFrame()
    self._fg_pair_sep.setFixedHeight(6)
    self._fg_pair_sep.setStyleSheet("QFrame { background-color: #444; border: none; }")
    self._fg_pair_sep.hide()

    fg_layout = QtWidgets.QVBoxLayout(self._fast_graph_win)
    fg_layout.setContentsMargins(0, 0, 0, 0)
    fg_layout.setSpacing(0)
    # Pair 1: current 15 sec
    fg_layout.addWidget(self.realtime_plot,      stretch=1)
    fg_layout.addWidget(self.realtime_plot_v,    stretch=1)
    # Visual gap + pair 2: previous 15 sec
    fg_layout.addWidget(self._fg_pair_sep)
    fg_layout.addWidget(self.spectrogram_plot,   stretch=1)
    fg_layout.addWidget(self.spectrogram_plot_v, stretch=1)
    # Shared time axis ruler — all data plots have their bottom axis hidden
    fg_layout.addWidget(_make_time_ruler())
    fg_layout.addWidget(iq_sliders)

    # ── Panel window: Detection Heatmap ───────────────────────────────────────
    detect_sliders = _make_slider_bar(
        "Detection Color Scale",
        "detect_min_level_label",  (-20, 60),  self.detect_min_level,
        "detect_max_level_label",  (2,  100),  self.detect_max_level,
        self.on_detect_min_level_changed, self.on_detect_max_level_changed, 10,
        scale=2,
    )
    self._detect_win = _PanelWindow("WS Skim — MSK144 Tone Detection SNR", det_action, self, 'detect_geometry')
    self._detect_win.setMinimumSize(400, 250)
    det_layout = QtWidgets.QVBoxLayout(self._detect_win)
    det_layout.setContentsMargins(0, 0, 0, 0)
    det_layout.setSpacing(0)
    det_layout.addWidget(self.ch_detect_plot,   stretch=1)
    det_layout.addWidget(self.ch_detect_plot_v, stretch=1)
    det_layout.addWidget(_make_time_ruler())
    det_layout.addWidget(detect_sliders)

    # ── Panel window: Sync-correlator Detection (parallel to tone detection) ──
    sync_detect_sliders = _make_slider_bar(
        "Sync Detection Color Scale",
        "sync_detect_min_level_label",  (-20, 60),  self.sync_detect_min_level,
        "sync_detect_max_level_label",  (2,  100),  self.sync_detect_max_level,
        self.on_sync_detect_min_level_changed, self.on_sync_detect_max_level_changed, 10,
        scale=2,
    )
    self._sync_detect_win = _PanelWindow(
        "WS Skim — MSK144 Sync Detection", sync_det_action, self, 'sync_detect_geometry')
    self._sync_detect_win.setMinimumSize(400, 250)
    sync_det_layout = QtWidgets.QVBoxLayout(self._sync_detect_win)
    sync_det_layout.setContentsMargins(0, 0, 0, 0)
    sync_det_layout.setSpacing(0)
    sync_det_layout.addWidget(self.sync_detect_plot,   stretch=1)
    sync_det_layout.addWidget(self.sync_detect_plot_v, stretch=1)
    sync_det_layout.addWidget(_make_time_ruler())
    sync_det_layout.addWidget(sync_detect_sliders)

    # ── Sync Candidate Map window ─────────────────────────────────────────────
    # Scatter of the live TFMF candidates: x=time-in-period, y=audio freq,
    # size=SNR, colour hue=sample-epoch (same hue ⇒ same propagation delay ⇒
    # same station, even across frequencies), alpha=within-frame sync coherence
    # (vivid = MSK144-like, faded = incoherent spur).  Reads _tfmf_candidates_h.
    self.cand_map_plot = _plot(
        title="Sync Candidate Map — colour=epoch  α=coherence  size=SNR")
    self.cand_map_plot.setLabel('left', 'Audio freq (kHz)')
    self.cand_map_plot.setLabel('bottom', 'Time in period (s)')
    self.cand_map_plot.setAspectLocked(False)
    self.cand_map_plot.setXRange(0, 15.5, padding=0)
    self.cand_map_plot.setYRange(-24.5, 24.5, padding=0)
    self.cand_map_scatter = pg.ScatterPlotItem(size=8, pen=pg.mkPen(None), symbol='o')
    self.cand_map_plot.addItem(self.cand_map_scatter)
    self._cand_map_win = _PanelWindow(
        "WS Skim — MSK144 Sync Candidate Map", cand_map_action, self, 'cand_map_geometry')
    self._cand_map_win.setMinimumSize(400, 250)
    _cand_map_layout = QtWidgets.QVBoxLayout(self._cand_map_win)
    _cand_map_layout.setContentsMargins(0, 0, 0, 0)
    _cand_map_layout.addWidget(self.cand_map_plot)

    # ── Panel windows: source-specific ───────────────────────────────────────
    setup_iq_nb_window(self,      iq_nb_action)
    setup_reporting_window(self,  reporting_action)
    setup_transceiver_window(self, trx_action)
    setup_map65_window(self,      map65_action)
    setup_band_map_window(self,   band_map_action)
    from .roster_window import setup_roster_window
    setup_roster_window(self,     roster_action)
    setup_flex_window(self,       flex_action)
    setup_usrp_window(self,       usrp_action)
    setup_airspy_window(self,     airspy_action)
    setup_rtlsdr_window(self,     rtlsdr_action)
    setup_sdrangel_window(self,   sdrangel_action)
    setup_sdrconnect_window(self, sdrconnect_action)
    setup_kiwi_window(self,       kiwi_action)
    setup_screenshot_window(self, screenshot_action)

    # ── Wire View menu actions ────────────────────────────────────────────────
    fg_action.triggered.connect(
        lambda checked: self._fast_graph_win.show() if checked else self._fast_graph_win.hide()
    )
    det_action.triggered.connect(
        lambda checked: self._detect_win.show() if checked else self._detect_win.hide()
    )
    sync_det_action.triggered.connect(
        lambda checked: self._sync_detect_win.show() if checked else self._sync_detect_win.hide()
    )
    cand_map_action.triggered.connect(
        lambda checked: self._cand_map_win.show() if checked else self._cand_map_win.hide()
    )
    iq_nb_action.triggered.connect(
        lambda checked: self._iq_nb_win.show() if checked else self._iq_nb_win.hide()
    )
    reporting_action.triggered.connect(
        lambda checked: self._reporting_win.show() if checked else self._reporting_win.hide()
    )
    trx_action.triggered.connect(
        lambda checked: self._trx_win.show() if checked else self._trx_win.hide()
    )
    map65_action.triggered.connect(
        lambda checked: self._map65_win.show() if checked else self._map65_win.hide()
    )
    band_map_action.triggered.connect(
        lambda checked: self._band_map_win.show() if checked else self._band_map_win.hide()
    )
    # Action-style: open a fresh AnalysisWindow on each click.
    analysis_action.triggered.connect(
        lambda: _open_analysis_window(self, None)
    )
    flex_action.triggered.connect(
        lambda checked: self._flex_win.show() if checked else self._flex_win.hide()
    )
    usrp_action.triggered.connect(
        lambda checked: self._usrp_win.show() if checked else self._usrp_win.hide()
    )
    airspy_action.triggered.connect(
        lambda checked: self._airspy_win.show() if checked else self._airspy_win.hide()
    )
    rtlsdr_action.triggered.connect(
        lambda checked: self._rtlsdr_win.show() if checked else self._rtlsdr_win.hide()
    )
    sdrangel_action.triggered.connect(
        lambda checked: self._sdrangel_win.show() if checked else self._sdrangel_win.hide()
    )
    sdrconnect_action.triggered.connect(
        lambda checked: self._sdrconnect_win.show() if checked else self._sdrconnect_win.hide()
    )
    kiwi_action.triggered.connect(
        lambda checked: self._kiwi_win.show() if checked else self._kiwi_win.hide()
    )
    screenshot_action.triggered.connect(
        lambda checked: self._screenshot_win.show() if checked else self._screenshot_win.hide()
    )

    # ── Restore saved geometry and visibility ─────────────────────────────────
    _win_settings = [
        (self._fast_graph_win, 'fast_graph_geometry', QtCore.QRect(480, 50,  850, 650)),
        (self._detect_win,     'detect_geometry',     QtCore.QRect(480, 710, 850, 350)),
        (self._sync_detect_win,'sync_detect_geometry',QtCore.QRect(480, 1075,850, 350)),
        (self._iq_nb_win,      'iq_nb_geometry',      QtCore.QRect(50,  870, 380, 420)),
        (self._reporting_win,  'reporting_geometry',  QtCore.QRect(820, 870, 380, 500)),
        (self._trx_win,        'trx_geometry',        QtCore.QRect(50,  400, 400, 420)),
        (self._map65_win,      'map65_geometry',      QtCore.QRect(820, 470, 380, 380)),
        (self._band_map_win,   'band_map_geometry',   QtCore.QRect(820, 100, 780, 560)),
        (self._flex_win,       'flex_geometry',       QtCore.QRect(450, 870, 360, 500)),
        (self._usrp_win,       'usrp_geometry',       QtCore.QRect(450, 870, 360, 440)),
        (self._airspy_win,     'airspy_geometry',     QtCore.QRect(450, 870, 360, 340)),
        (self._rtlsdr_win,     'rtlsdr_geometry',     QtCore.QRect(450, 870, 360, 340)),
        (self._sdrangel_win,   'sdrangel_geometry',   QtCore.QRect(450, 100, 360, 400)),
        (self._sdrconnect_win, 'sdrconnect_geometry', QtCore.QRect(450, 100, 400, 560)),
        (self._kiwi_win,       'kiwi_geometry',       QtCore.QRect(450, 80, 620, 620)),
        (self._screenshot_win, 'screenshot_geometry', QtCore.QRect(50,  50,  340, 440)),
    ]
    # Main window: now a compact status page.  Its old geometry (the tall
    # decode list) is used for the position only.
    _main_geo = _SETTINGS.value('status_window_geometry')
    if _main_geo:
        self.restoreGeometry(_main_geo)
    elif _SETTINGS.value('window_geometry'):
        self.restoreGeometry(_SETTINGS.value('window_geometry'))
        self.resize(620, 760)
    for win, key, default_rect in _win_settings:
        geo = _SETTINGS.value(key)
        if geo:
            win.restoreGeometry(geo)
        elif default_rect is not None:
            win.setGeometry(default_rect)

    # Fast Graph and Detection always restore to saved visibility.
    # IQ/NB window always shows.  Radio windows start hidden; they show
    # when a source is selected.
    fg_visible  = _SETTINGS.value('fast_graph_visible', True,  type=bool)
    det_visible = _SETTINGS.value('detect_visible',     True,  type=bool)
    sync_det_visible = _SETTINGS.value('sync_detect_visible', True, type=bool)
    cand_map_visible = _SETTINGS.value('cand_map_visible',    True, type=bool)
    iq_nb_visible      = _SETTINGS.value('iq_nb_visible',       True,  type=bool)
    reporting_visible  = _SETTINGS.value('reporting_visible',    True,  type=bool)
    trx_visible        = _SETTINGS.value('trx_visible',          False, type=bool)
    map65_visible      = _SETTINGS.value('map65_visible',        False, type=bool)
    band_map_visible   = _SETTINGS.value('band_map_visible',     False, type=bool)
    fg_action.setChecked(fg_visible)
    det_action.setChecked(det_visible)
    sync_det_action.setChecked(sync_det_visible)
    cand_map_action.setChecked(cand_map_visible)
    iq_nb_action.setChecked(iq_nb_visible)
    reporting_action.setChecked(reporting_visible)
    trx_action.setChecked(trx_visible)
    map65_action.setChecked(map65_visible)
    band_map_action.setChecked(band_map_visible)
    if fg_visible:         self._fast_graph_win.show()
    if det_visible:        self._detect_win.show()
    if sync_det_visible:   self._sync_detect_win.show()
    if cand_map_visible:   self._cand_map_win.show()
    if iq_nb_visible:      self._iq_nb_win.show()
    if reporting_visible:  self._reporting_win.show()
    if trx_visible:        self._trx_win.show()
    else:                  self._trx_win.hide()
    if map65_visible:      self._map65_win.show()
    else:                  self._map65_win.hide()
    if band_map_visible:   self._band_map_win.show()
    else:                  self._band_map_win.hide()

    # Radio windows start hidden
    for win in (self._flex_win, self._usrp_win, self._airspy_win, self._rtlsdr_win,
                self._sdrangel_win, self._sdrconnect_win, self._kiwi_win):
        win.hide()
        if win._view_action is not None:
            win._view_action.setChecked(False)

    # Mode menu (MSK144 / FT8 / FT4) and View → FT8 Sync Map; restores the
    # saved mode, which also picks that mode's blanker.
    from .ft8_window import setup_ft8
    setup_ft8(self, menu_bar, view_menu)
    # View → Roster sits right under Band Activity.
    _acts = view_menu.actions()
    view_menu.insertAction(_acts[1] if len(_acts) > 1 else None, roster_action)

    # ── Status rows (value labels written by displays.py) ─────────────────────
    self._receiver_label    = QtWidgets.QLabel("—")
    self.tuned_freq_label   = QtWidgets.QLabel("—")
    self._msk_monitor_label = QtWidgets.QLabel("—")
    self.utc_clock_label    = QtWidgets.QLabel("—")
    from .status_panel import attach_status_panel, setup_status_zoom
    attach_status_panel(self)
    setup_status_zoom(self, view_menu)

    # Keep status bar for transient messages only (capture saves, errors, etc.)
    from ..user_paths import take_recordings_notice
    _rec_note = take_recordings_notice()
    self.statusBar().showMessage(_rec_note or 'Initializing...', 12000 if _rec_note else 0)

    # Apply initial band state: enable/disable source menu actions for saved band.
    # The startup mode may already have swapped in its own band list
    # (set_band_list), so use the pulldown's current entry: _saved_band_idx
    # indexes the MSK144 list and picked 160 m for FT8 users.
    from ..sources.receiver_context import update_labels as _update_receiver_labels
    _update_receiver_labels(self)
    self.on_band_changed(self._band_combo.currentIndex())

    # ── Restore last source mode ──────────────────────────────────────────────
    # Defer to a singleShot(0) so the event loop runs first: windows paint,
    # the SIGINT-tickling update_timer ticks, and a slow source connect
    # (e.g. Flex ~37 s) doesn't freeze the UI or block Ctrl-C.
    _last_mode = _SETTINGS.value('source_mode', 'idle', type=str)
    _last_wav  = _SETTINGS.value('selected_wav_path', '', type=str)
    if _last_mode == 'radio':
        QtCore.QTimer.singleShot(0, self.on_select_source_radio)
    elif _last_mode == 'usrp':
        QtCore.QTimer.singleShot(0, self.on_select_source_usrp)
    elif _last_mode == 'airspy':
        QtCore.QTimer.singleShot(0, self.on_select_source_airspy)
    elif _last_mode == 'rtlsdr':
        QtCore.QTimer.singleShot(0, self.on_select_source_rtlsdr)
    elif _last_mode == 'sdrangel':
        QtCore.QTimer.singleShot(0, self.on_select_source_sdrangel)
    elif _last_mode == 'sdrconnect':
        QtCore.QTimer.singleShot(0, self.on_select_source_sdrconnect)
    elif _last_mode == 'kiwi':
        QtCore.QTimer.singleShot(0, self.on_select_source_kiwi)
    elif _last_mode == 'wav':
        # Do not auto-start WAV playback on restart — user must explicitly
        # choose a file.  Auto-playing can cause a crash when a previous
        # run's threads are still cleaning up, and it's surprising behaviour.
        pass

    self.update_timer = QtCore.QTimer()
    self.update_timer.timeout.connect(self.update_displays)
    self.update_timer.start(100)

    self._age_timer = QtCore.QTimer()
    self._age_timer.timeout.connect(lambda: self.decode_panel.recolor())
    self._age_timer.start(15_000)   # recolor every 15 s

    # Populate decode_panel with recent history from decodes.jsonl so a
    # restart doesn't lose the operator's right-click access to past WAVs.
    _restore_decode_history(self, n=200)


def _on_about(self):
    from ..buildinfo import display_version, version_string
    ver = display_version()
    build = version_string()
    detail = _get_version_string()
    extra = []
    if build and build != ver:
        extra.append(build)
    if detail and detail != "unknown":
        extra.append(detail)
    detail_html = "<br><small>" + "<br>".join(extra) + "</small>" if extra else ""
    QtWidgets.QMessageBox.about(
        self,
        "About WS Skim",
        f"<b>WS Skim</b> — wideband weak-signal skimmer (formerly map144)<br><br>"
        f"<b>Version:</b> {ver}{detail_html}<br><br>"
        f"Copyright &copy; 2026 Jeff Millar, WA1HCO<br>"
        f"GNU General Public License v3 or later",
    )


