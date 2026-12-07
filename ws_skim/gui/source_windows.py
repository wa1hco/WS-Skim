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
"""Per-source radio interface windows and IQ/Noise Blanker window.

Five free-floating panel windows, all created during setup_ui:

    _iq_nb_win    IQ magnitude plot + noise blanker controls.
                  Always available; not tied to any source.

    _flex_win     Flex Radio status, DAXIQ stream info.
    _usrp_win     USRP B210 gain/antenna controls and IF stream info.
    _airspy_win   Airspy HF+ IF stream info.
    _rtlsdr_win   RTL-SDR IF stream info.

Radio windows auto-show when their source is selected and auto-hide
when another source is chosen.  All window geometries and
source-specific settings (e.g. USRP gain) are persisted in QSettings.

Common IF stream block (sample rate, signal dBFS, noise dBFS, drops)
appears in every radio window.  dBFS is computed from the running IQ
magnitude buffer at ~5 Hz.
"""

import numpy as np
from PyQt5 import QtWidgets, QtCore
import pyqtgraph as pg

from .plot_style import (
    AXIS_LEFT_WIDTH, RULER_MAX_HEIGHT, RULER_MIN_HEIGHT, style_plot,
)

from ..user_paths import config_dir as _ws_skim_config_dir
from ..sources import rates
import logging

log = logging.getLogger(__name__)


# ── Internal helpers ──────────────────────────────────────────────────────────

def _stat_label(parent, attr_name, init="—", color="#1a6b1a", font_size=None):
    size_rule = f" font-size: {font_size};" if font_size else ""
    lbl = QtWidgets.QLabel(init)
    lbl.setStyleSheet(f"QLabel {{ color: {color}; font-family: monospace;{size_rule} }}")
    setattr(parent, attr_name, lbl)
    return lbl


def _form_group(title, compact=False):
    grp  = QtWidgets.QGroupBox(title)
    form = QtWidgets.QFormLayout(grp)
    form.setRowWrapPolicy(QtWidgets.QFormLayout.DontWrapRows)
    form.setVerticalSpacing(1 if compact else 3)
    form.setHorizontalSpacing(8)
    if compact:
        form.setContentsMargins(6, 2, 6, 2)
    return grp, form


def _setlbl(parent, attr, text):
    lbl = getattr(parent, attr, None)
    if lbl is not None:
        lbl.setText(text)


def _add_stream_rows(form, parent, prefix):
    """Add the common IF stream rows to a QFormLayout."""
    form.addRow("Sample Rate:",  _stat_label(parent, f"{prefix}_rate_val"))
    form.addRow("Signal:",       _stat_label(parent, f"{prefix}_sig_dbfs_val"))
    form.addRow("Noise Floor:",  _stat_label(parent, f"{prefix}_noise_dbfs_val"))
    form.addRow("Buffer Drops:", _stat_label(parent, f"{prefix}_drops_val", color="#c76000"))
    form.addRow("Queue:",        _stat_label(parent, f"{prefix}_queue_val"))


def _set_stream_vals(self, prefix, rate_str, sig_str, noise_str, drops_str):
    _setlbl(self, f"{prefix}_rate_val",       rate_str)
    _setlbl(self, f"{prefix}_sig_dbfs_val",   sig_str)
    _setlbl(self, f"{prefix}_noise_dbfs_val", noise_str)
    _setlbl(self, f"{prefix}_drops_val",      drops_str)


def _set_queue_label(parent, attr, q):
    """Update a queue-fullness label from a queue.Queue object."""
    lbl = getattr(parent, attr, None)
    if lbl is None or q is None:
        return
    used    = q.qsize()
    maxsize = q.maxsize or 1
    pct     = used / maxsize * 100
    text    = f"{used} / {maxsize}  ({pct:.0f}%)"
    if pct >= 90:
        color = "#b71c1c"   # red — nearly full
    elif pct >= 50:
        color = "#c76000"   # orange — getting full
    else:
        color = "#1a6b1a"   # green — healthy
    lbl.setText(text)
    lbl.setStyleSheet(f"QLabel {{ color: {color}; font-family: monospace; }}")


def _compute_peak_db(self, buf_attr):
    """Return peak amplitude as a float dBFS value, or None if buffer is empty."""
    buf = getattr(self, buf_attr, None)
    if buf is None or len(buf) == 0:
        return None
    peak = float(np.max(buf))
    return 20.0 * np.log10(peak) if peak > 1e-10 else None


def _noise_floor_db(self, channel='h'):
    """Return noise floor (dBFS) for the specified channel, 'h' or 'v'.

    Falls back to the wideband estimator when available, else the
    per-bin-mean floor.  Channel-specific attributes have a ``_v`` suffix.
    """
    from ..processing import NB_FFT_SIZE
    suffix = '_v' if channel == 'v' else ''
    wb = getattr(self, f'_nb_wideband_floor{suffix}', None)
    if wb is not None and float(wb) > 1e-30:
        rms = float(wb / NB_FFT_SIZE) ** 0.5
        return 20.0 * np.log10(rms)
    nb = getattr(self, f'_nb_floor{suffix}', None)
    if nb is not None and float(nb) > 1e-10:
        return 20.0 * np.log10(float(nb))
    return None


class _BlankerBar(QtWidgets.QWidget):
    """Horizontal stacked bar showing noise floor / peak-clean / peak-raw levels.

    Left edge = -110 dBFS, right edge = 0 dBFS (ADC clip).

    Segments:
      dark grey  — below noise floor (the noise baseline)
      blue       — noise floor → peak clean (signal passing through blanker)
      red        — peak clean → peak raw (impulse content the blanker is catching)
      light grey — peak raw → 0 dBFS (available ADC headroom)
    """
    _DB_MIN = -110.0
    _DB_MAX =    0.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self._noise   = None
        self._p_clean = None
        self._p_raw   = None
        self.setMinimumHeight(20)
        self.setMaximumHeight(28)
        self.setMinimumWidth(80)
        self.setToolTip(
            "Left = −110 dBFS  |  Right = 0 dBFS (clip)\n"
            "Dark grey: below noise floor\n"
            "Blue: clean peak above noise\n"
            "Red: impulse content caught by blanker\n"
            "Light grey: ADC headroom"
        )

    def update_values(self, noise_db, peak_clean_db, peak_raw_db):
        self._noise   = noise_db
        self._p_clean = peak_clean_db
        self._p_raw   = peak_raw_db
        self.update()

    def _x(self, db):
        t = max(0.0, min(1.0, (db - self._DB_MIN) / (self._DB_MAX - self._DB_MIN)))
        return int(t * self.width())

    def paintEvent(self, event):
        from PyQt5.QtGui import QPainter, QColor, QPen
        p = QPainter(self)
        w, h = self.width(), self.height()

        # Background: ADC headroom (light grey)
        p.fillRect(0, 0, w, h, QColor("#e0e0e0"))

        if all(v is not None for v in (self._noise, self._p_clean, self._p_raw)):
            x_noise = self._x(self._noise)
            x_clean = self._x(self._p_clean)
            x_raw   = self._x(self._p_raw)

            # Below noise floor
            p.fillRect(0, 0, x_noise, h, QColor("#9e9e9e"))
            # Clean peak above noise floor
            if x_clean > x_noise:
                p.fillRect(x_noise, 0, x_clean - x_noise, h, QColor("#1565c0"))
            # Impulse content caught by blanker
            if x_raw > x_clean:
                p.fillRect(x_clean, 0, x_raw - x_clean, h, QColor("#c62828"))

        # Tick marks every 10 dB
        p.setPen(QPen(QColor("#ffffff"), 1))
        for db in range(-100, 0, 10):
            x = self._x(float(db))
            p.drawLine(x, 0, x, h)

        # Clip marker at 0 dBFS
        p.fillRect(w - 3, 0, 3, h, QColor("#b71c1c"))
        p.end()


def _compute_peak_dbfs(self, buf_attr='_td_mag_buf'):
    """Return (peak_dbfs_str, color) from an IQ magnitude buffer.

    Color reflects headroom: green > 10 dB below clip, orange 3–10 dB, red < 3 dB.
    """
    buf = getattr(self, buf_attr, None)
    if buf is None or len(buf) == 0:
        return "—", "#555555"
    peak = float(np.max(buf))
    if peak < 1e-10:
        return "—", "#555555"
    peak_db = 20.0 * np.log10(peak)
    s = f"{peak_db:.1f} dBFS"
    if peak_db >= -3.0:
        color = "#b71c1c"   # red — near clip
    elif peak_db >= -10.0:
        color = "#8a3a00"   # orange — getting close
    else:
        color = "#1a6b1a"   # green — healthy headroom
    return s, color


def _compute_dbfs(self, channel='h'):
    """Return (signal_dbfs, noise_dbfs) strings for the specified channel.

    noise_dbfs uses the wideband median noise floor estimator when available,
    falling back to the per-bin-mean _nb_floor.  ``channel`` selects H or V
    state (``_nb_floor`` / ``_nb_floor_v``).
    """
    from ..processing import NB_FFT_SIZE
    suffix  = '_v' if channel == 'v' else ''
    buf_name = '_td_mag_buf_v' if channel == 'v' else '_td_mag_buf'
    buf = getattr(self, buf_name, None)
    if buf is None or len(buf) == 0:
        return "—", "—"
    rms = float(np.sqrt(np.mean(buf.astype(np.float64) ** 2)))
    sig_str = "—" if rms < 1e-10 else f"{20.0 * np.log10(rms):.1f} dBFS"

    wb_floor = getattr(self, f'_nb_wideband_floor{suffix}', None)
    if wb_floor is not None and float(wb_floor) > 1e-30:
        rms_floor = float(wb_floor / NB_FFT_SIZE) ** 0.5
        noise_str = f"{20.0 * np.log10(rms_floor):.1f} dBFS"
    else:
        nb_floor = getattr(self, f'_nb_floor{suffix}', None)
        if nb_floor is not None and float(nb_floor) > 1e-10:
            noise_str = f"{20.0 * np.log10(float(nb_floor)):.1f} dBFS"
        else:
            noise_str = "—"
    return sig_str, noise_str


# ── Window 1: IQ / Noise Blanker ─────────────────────────────────────────────

def setup_iq_nb_window(self, view_action):
    """Build the IQ magnitude + noise blanker panel window."""
    from .ui import _PanelWindow
    from .visualizer import _SETTINGS

    _FONT   = "monospace"
    _GRP_SS = (
        f"QGroupBox {{ font-family: {_FONT}; }}"
        f"QGroupBox::title {{ font-family: {_FONT}; }}"
        f"QLabel {{ font-family: {_FONT}; }}"
    )

    win = _PanelWindow("WS Skim — Noise Blanker", view_action, self, 'iq_nb_geometry')
    win.setMinimumSize(350, 370)
    win.setStyleSheet(f"QLabel {{ font-family: {_FONT}; }}")
    layout = QtWidgets.QVBoxLayout(win)
    layout.setContentsMargins(8, 8, 8, 8)
    layout.setSpacing(6)
    self._iq_nb_win = win

    # IQ magnitude time-domain plots — both permanently hide their bottom axis;
    # a shared time ruler widget below them carries the scale.
    self.td_span_ms = float(int(_SETTINGS.value('td_span', 200)))
    _td_n = int(0.200 * self.sample_rate)

    def _make_td_plot(label):
        p = pg.PlotWidget()
        p.setBackground('w')
        p.setLabel('left', label, color='k')
        style_plot(p)
        p.getAxis('left').setWidth(AXIS_LEFT_WIDTH)
        p.getAxis('left').setTextPen('k')
        p.getAxis('left').setPen('k')
        p.setMinimumHeight(100)
        p.setMaximumHeight(150)
        p.getViewBox().disableAutoRange()
        p.getAxis('bottom').hide()
        return p

    def _make_td_ruler(span_ms):
        """Collapsed-viewbox time ruler widget shared by H and V td plots."""
        r = pg.PlotWidget()
        r.setBackground('w')
        style_plot(r)
        r.getAxis('left').setWidth(AXIS_LEFT_WIDTH)   # match data plot left-axis width
        r.getAxis('left').hide()
        r.getAxis('right').hide()
        r.getAxis('top').hide()
        r.setLabel('bottom', '', color='k')
        r.getAxis('bottom').setTextPen('k')
        r.getAxis('bottom').setPen('k')
        r.getAxis('bottom').show()
        r.setXRange(0.0, span_ms, padding=0)
        r.getViewBox().disableAutoRange()
        _pi = r.getPlotItem()
        for _row in (0, 1, 2):   # title, top-axis, viewbox
            _pi.layout.setRowMaximumHeight(_row, 0)
            _pi.layout.setRowMinimumHeight(_row, 0)
        r.setMinimumHeight(RULER_MIN_HEIGHT)
        r.setMaximumHeight(RULER_MAX_HEIGHT)
        return r

    self.td_plot = _make_td_plot('H')
    # Raw (pre-blanker) trace added first so it renders behind the cleaned trace.
    self.td_curve_raw = pg.PlotCurveItem(
        np.linspace(0.0, 200.0, _td_n, endpoint=False),
        np.zeros(_td_n, dtype=np.float32),
        pen=pg.mkPen('#e53935', width=1),   # red — pre-blanker; impulse spikes stand out
    )
    self.td_plot.addItem(self.td_curve_raw)
    self.td_curve = pg.PlotCurveItem(
        np.linspace(0.0, 200.0, _td_n, endpoint=False),
        np.zeros(_td_n, dtype=np.float32),
        pen=pg.mkPen('#1565c0', width=1),   # solid blue — post-blanker (holes show blanking)
    )
    self.td_plot.addItem(self.td_curve)
    self.td_plot.setXRange(0.0, 200.0, padding=0)
    self.td_thresh_line = pg.InfiniteLine(
        pos=0.0, angle=0,
        pen=pg.mkPen('#c62828', width=1, style=QtCore.Qt.DashLine),
    )
    self.td_plot.addItem(self.td_thresh_line)

    self.td_plot_v = _make_td_plot('V')
    self.td_curve_raw_v = pg.PlotCurveItem(
        np.linspace(0.0, 200.0, _td_n, endpoint=False),
        np.zeros(_td_n, dtype=np.float32),
        pen=pg.mkPen('#e53935', width=1),   # red — pre-blanker V (match H)
    )
    self.td_plot_v.addItem(self.td_curve_raw_v)
    self.td_curve_v = pg.PlotCurveItem(
        np.linspace(0.0, 200.0, _td_n, endpoint=False),
        np.zeros(_td_n, dtype=np.float32),
        pen=pg.mkPen('#1565c0', width=1),   # blue — post-blanker V (match H)
    )
    self.td_plot_v.addItem(self.td_curve_v)
    self.td_plot_v.setXRange(0.0, 200.0, padding=0)
    self.td_thresh_line_v = pg.InfiniteLine(
        pos=0.0, angle=0,
        pen=pg.mkPen('#c62828', width=1, style=QtCore.Qt.DashLine),
    )
    self.td_plot_v.addItem(self.td_thresh_line_v)
    self.td_plot_v.hide()

    # Vertical scale slider — shared by H and V
    self.td_scale_slider = QtWidgets.QSlider(QtCore.Qt.Vertical)
    self.td_scale_slider.setMinimum(1)
    self.td_scale_slider.setMaximum(100)
    try:
        _td_scale_saved = int(float(_SETTINGS.value('td_scale', 10)))
    except (ValueError, TypeError):
        _td_scale_saved = 10
    self.td_scale_slider.setValue(max(1, min(100, _td_scale_saved)))
    self.td_scale_slider.setTickPosition(QtWidgets.QSlider.TicksRight)
    self.td_scale_slider.setTickInterval(10)
    self.td_scale_slider.setInvertedAppearance(True)
    self.td_scale_slider.valueChanged.connect(self.on_td_scale_changed)
    self.td_scale = self.td_scale_slider.value() * 0.01
    self.td_plot.setYRange(0.0, self.td_scale, padding=0)
    self.td_plot_v.setYRange(0.0, self.td_scale, padding=0)

    self.td_ruler = _make_td_ruler(self.td_span_ms)

    td_plots_col = QtWidgets.QVBoxLayout()
    td_plots_col.setSpacing(0)
    td_plots_col.addWidget(self.td_plot)
    td_plots_col.addWidget(self.td_plot_v)
    td_plots_col.addWidget(self.td_ruler)
    td_row = QtWidgets.QHBoxLayout()
    td_row.setSpacing(2)
    td_row.addLayout(td_plots_col, stretch=1)
    td_row.addWidget(self.td_scale_slider)
    layout.addLayout(td_row)

    # Span slider
    td_span_row = QtWidgets.QHBoxLayout()
    td_span_row.setSpacing(4)
    td_span_row.addWidget(QtWidgets.QLabel("Span (ms):"))
    self.td_span_val_label = QtWidgets.QLabel(f"{int(self.td_span_ms)} ms")
    self.td_span_val_label.setStyleSheet(
        "QLabel { color: #1a6b1a; font-family: monospace; min-width: 52px; }"
    )
    td_span_row.addWidget(self.td_span_val_label)
    self.td_span_slider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
    self.td_span_slider.setMinimum(20)
    self.td_span_slider.setMaximum(200)
    self.td_span_slider.setSingleStep(10)
    self.td_span_slider.setValue(int(self.td_span_ms))
    self.td_span_slider.setTickPosition(QtWidgets.QSlider.TicksBelow)
    self.td_span_slider.setTickInterval(20)
    self.td_span_slider.valueChanged.connect(self.on_td_span_changed)
    td_span_row.addWidget(self.td_span_slider, stretch=1)
    layout.addLayout(td_span_row)

    # Blanker spectrum plots — H (title + freq axis) and V (no title, no axis)
    from ..processing import NB_FFT_SIZE
    _nb_freqs = np.fft.fftshift(np.fft.fftfreq(NB_FFT_SIZE, 1.0 / 48000)) / 1000.0
    _nb_zeros = np.full(NB_FFT_SIZE, -120.0, dtype=np.float32)

    def _make_nb_plot(show_title):
        p = pg.PlotWidget()
        p.setBackground('w')
        p.setLabel('left', '', color='k')
        style_plot(p)
        p.getAxis('left').setWidth(AXIS_LEFT_WIDTH)
        p.getAxis('left').setTextPen('k')
        p.getAxis('left').setPen('k')
        p.setMinimumHeight(100)
        p.setMaximumHeight(140)
        p.setXRange(_nb_freqs[0], _nb_freqs[-1], padding=0)
        p.setYRange(-90.0, -20.0, padding=0)   # typical activity range; scroll wheel zooms Y
        p.getViewBox().disableAutoRange()
        p.setMouseEnabled(x=False, y=True)     # Y scroll/drag to pan; X stays locked to freq axis
        p.getAxis('bottom').hide()
        if show_title:
            p.setTitle('Blanker Spectrum — floor / block', color='k')
        return p

    def _make_nb_ruler():
        """Collapsed-viewbox frequency ruler shared by H and V nb spectrum plots."""
        r = pg.PlotWidget()
        r.setBackground('w')
        style_plot(r)
        r.getAxis('left').setWidth(AXIS_LEFT_WIDTH)   # match data plot left-axis width
        r.getAxis('left').hide()
        r.getAxis('right').hide()
        r.getAxis('top').hide()
        r.setLabel('bottom', 'Frequency', units='kHz', color='k')
        r.getAxis('bottom').setTextPen('k')
        r.getAxis('bottom').setPen('k')
        r.getAxis('bottom').show()
        r.setXRange(_nb_freqs[0], _nb_freqs[-1], padding=0)
        r.getViewBox().disableAutoRange()
        _pi = r.getPlotItem()
        for _row in (0, 1, 2):   # title, top-axis, viewbox
            _pi.layout.setRowMaximumHeight(_row, 0)
            _pi.layout.setRowMinimumHeight(_row, 0)
        r.setMinimumHeight(RULER_MIN_HEIGHT)
        r.setMaximumHeight(RULER_MAX_HEIGHT)
        return r

    self.nb_spec_plot = _make_nb_plot(show_title=True)
    self.nb_spec_plot.setTitle('Blanker Spectrum — floor / last blanked / threshold', color='k')
    self.nb_floor_curve = pg.PlotCurveItem(
        _nb_freqs, _nb_zeros.copy(), pen=pg.mkPen('#1b5e20', width=1))    # green: floor avg
    self.nb_blanked_curve = pg.PlotCurveItem(
        _nb_freqs, _nb_zeros.copy(), pen=pg.mkPen('#e65100', width=2))    # orange: last blanked block (frozen)
    self.nb_block_curve = pg.PlotCurveItem(
        _nb_freqs, _nb_zeros.copy(), pen=pg.mkPen('#1565c0', width=1, style=QtCore.Qt.DotLine))  # blue: current block
    self.nb_thresh_curve = pg.PlotCurveItem(
        _nb_freqs, _nb_zeros.copy(), pen=pg.mkPen('#c62828', width=1, style=QtCore.Qt.DashLine)) # red: threshold
    self.nb_spec_plot.addItem(self.nb_floor_curve)
    self.nb_spec_plot.addItem(self.nb_blanked_curve)
    self.nb_spec_plot.addItem(self.nb_block_curve)
    self.nb_spec_plot.addItem(self.nb_thresh_curve)
    layout.addWidget(self.nb_spec_plot)

    self.nb_spec_plot_v = _make_nb_plot(show_title=False)
    self.nb_floor_curve_v = pg.PlotCurveItem(
        _nb_freqs, _nb_zeros.copy(), pen=pg.mkPen('#1b5e20', width=1))
    self.nb_blanked_curve_v = pg.PlotCurveItem(
        _nb_freqs, _nb_zeros.copy(), pen=pg.mkPen('#e65100', width=2))
    self.nb_block_curve_v = pg.PlotCurveItem(
        _nb_freqs, _nb_zeros.copy(), pen=pg.mkPen('#6a1b9a', width=1, style=QtCore.Qt.DotLine))
    self.nb_thresh_curve_v = pg.PlotCurveItem(
        _nb_freqs, _nb_zeros.copy(), pen=pg.mkPen('#c62828', width=1, style=QtCore.Qt.DashLine))
    self.nb_spec_plot_v.addItem(self.nb_floor_curve_v)
    self.nb_spec_plot_v.addItem(self.nb_blanked_curve_v)
    self.nb_spec_plot_v.addItem(self.nb_block_curve_v)
    self.nb_spec_plot_v.addItem(self.nb_thresh_curve_v)
    self.nb_spec_plot_v.hide()
    layout.addWidget(self.nb_spec_plot_v)
    layout.addWidget(_make_nb_ruler())

    # Noise blanker controls
    nb_group = QtWidgets.QGroupBox("Noise Blanker")
    nb_group.setStyleSheet(_GRP_SS)
    nb_vbox  = QtWidgets.QVBoxLayout(nb_group)
    nb_vbox.setSpacing(3)

    # Backend selector — switches the active blanker at runtime.  Saved to
    # QSettings under ``nb_backend`` so the choice persists across restarts.
    from ..dsp.noise_blanker import available as _nb_available
    nb_backend_row = QtWidgets.QHBoxLayout()
    nb_backend_row.addWidget(QtWidgets.QLabel("Backend:"))
    self.nb_backend_combo = QtWidgets.QComboBox()
    for _name in _nb_available():
        self.nb_backend_combo.addItem(_name)
    _saved_backend = str(_SETTINGS.value('nb_backend', 'Linrad'))
    _idx = self.nb_backend_combo.findText(_saved_backend)
    if _idx >= 0:
        self.nb_backend_combo.setCurrentIndex(_idx)
    # Apply saved choice to the engine now so the first chunk uses it.
    self.set_blanker(self.nb_backend_combo.currentText())
    self.nb_backend_combo.currentTextChanged.connect(self.on_nb_backend_changed)
    nb_backend_row.addWidget(self.nb_backend_combo, stretch=1)
    nb_vbox.addLayout(nb_backend_row)

    nb_factor_row = QtWidgets.QHBoxLayout()
    nb_factor_row.addWidget(QtWidgets.QLabel("K H:"))
    self.nb_factor_label = QtWidgets.QLabel(f"{self.nb_factor:.1f}")
    self.nb_factor_label.setStyleSheet(
        "QLabel { color: #1a6b1a; font-family: monospace; min-width: 32px; }"
    )
    nb_factor_row.addWidget(self.nb_factor_label)
    nb_sl = QtWidgets.QSlider(QtCore.Qt.Horizontal)
    nb_sl.setMinimum(20); nb_sl.setMaximum(100)
    nb_sl.setValue(int(round(self.nb_factor * 10)))
    nb_sl.setTickPosition(QtWidgets.QSlider.TicksBelow)
    nb_sl.setTickInterval(10)
    nb_sl.valueChanged.connect(self.on_nb_factor_changed)
    nb_factor_row.addWidget(nb_sl, stretch=1)
    nb_vbox.addLayout(nb_factor_row)

    # V-channel K slider — independent from H for polarisation-specific
    # tuning.  Only meaningful in dual-pol, so the whole row is hidden in
    # single-pol mode, kept in sync with the V plots (which also hide) by the
    # update loop below.  A visible-but-inert slider misled the operator.
    nb_factor_v_widget = QtWidgets.QWidget()
    nb_factor_v_row = QtWidgets.QHBoxLayout(nb_factor_v_widget)
    nb_factor_v_row.setContentsMargins(0, 0, 0, 0)
    nb_factor_v_row.addWidget(QtWidgets.QLabel("K V:"))
    self.nb_factor_v_label = QtWidgets.QLabel(
        f"{getattr(self, 'nb_factor_v', self.nb_factor):.1f}")
    self.nb_factor_v_label.setStyleSheet(
        "QLabel { color: #1a6b1a; font-family: monospace; min-width: 32px; }"
    )
    nb_factor_v_row.addWidget(self.nb_factor_v_label)
    nb_sl_v = QtWidgets.QSlider(QtCore.Qt.Horizontal)
    nb_sl_v.setMinimum(20); nb_sl_v.setMaximum(100)
    nb_sl_v.setValue(int(round(getattr(self, 'nb_factor_v', self.nb_factor) * 10)))
    nb_sl_v.setTickPosition(QtWidgets.QSlider.TicksBelow)
    nb_sl_v.setTickInterval(10)
    nb_sl_v.valueChanged.connect(self.on_nb_factor_v_changed)
    nb_factor_v_row.addWidget(nb_sl_v, stretch=1)
    self._nb_factor_v_row = nb_factor_v_widget   # toggled with the V plots
    nb_vbox.addWidget(nb_factor_v_widget)
    if not getattr(self, 'dual_pol', False):
        nb_factor_v_widget.hide()

    nb_status_row = QtWidgets.QHBoxLayout()
    nb_status_row.addWidget(QtWidgets.QLabel("Blanked:"))
    self._nb_count_val = QtWidgets.QLabel("0.00%")
    self._nb_count_val.setStyleSheet(
        "QLabel { color: #8a3a00; font-family: monospace; min-width: 52px; }"
    )
    nb_status_row.addWidget(self._nb_count_val)
    nb_status_row.addSpacing(12)
    nb_status_row.addWidget(QtWidgets.QLabel("Hot bins:"))
    self._nb_hot_val = QtWidgets.QLabel(f"0/{NB_FFT_SIZE}")
    self._nb_hot_val.setStyleSheet(
        "QLabel { color: #b85c00; font-family: monospace; min-width: 52px; }"
    )
    nb_status_row.addWidget(self._nb_hot_val)
    nb_status_row.addStretch()
    nb_vbox.addLayout(nb_status_row)

    layout.addWidget(nb_group)
    layout.addStretch()


# ── Window 2: Flex Radio ──────────────────────────────────────────────────────

def setup_flex_window(self, view_action):
    """Build the Flex Radio interface panel window."""
    from .ui import _PanelWindow

    # All text in the Flex Radio window uses this font and size.
    _FSZ  = "10pt"
    _FONT = "monospace"
    # Stylesheet applied to each group box so that Qt's internally-created
    # form-row labels (addRow("Label:", widget)) also get the right size.
    _GRP_SS = (
        f"QGroupBox {{ font-family: {_FONT}; font-size: {_FSZ}; }}"
        f"QGroupBox::title {{ font-family: {_FONT}; font-size: {_FSZ}; }}"
        f"QLabel {{ font-family: {_FONT}; font-size: {_FSZ}; }}"
    )

    def _sl(attr, init="—", color="#1a6b1a"):
        return _stat_label(self, attr, init, color, font_size=_FSZ)

    win = _PanelWindow("WS Skim — Flex Radio", view_action, self, 'flex_geometry')
    win.setMinimumSize(280, 380)
    layout = QtWidgets.QVBoxLayout(win)
    layout.setContentsMargins(6, 6, 6, 6)
    layout.setSpacing(3)
    self._flex_win = win

    # ── Radio ──
    from .visualizer import _SETTINGS
    radio_grp, radio_form = _form_group("Radio", compact=True)
    radio_grp.setStyleSheet(_GRP_SS)

    try:
        _saved_radio_ip = str(_SETTINGS.value('flex_radio_ip', ''))
    except Exception:
        _saved_radio_ip = ''
    # Drop a previously-saved value that clearly isn't an address (e.g. a typo
    # like "yes" that would crash socket.connect at startup).
    if _saved_radio_ip and ('.' not in _saved_radio_ip and ':' not in _saved_radio_ip):
        print(f"[radio] discarding non-address Radio IP from settings: {_saved_radio_ip!r}",
              flush=True)
        _saved_radio_ip = ''
        _SETTINGS.setValue('flex_radio_ip', '')
    self._flex_radio_ip_edit = QtWidgets.QLineEdit(_saved_radio_ip)
    self._flex_radio_ip_edit.setPlaceholderText("auto-discover")
    _radio_ip_base_ss = f"QLineEdit {{ font-family: {_FONT}; font-size: {_FSZ}; }}"
    _radio_ip_bad_ss  = (f"QLineEdit {{ font-family: {_FONT}; font-size: {_FSZ};"
                         f" background-color: #ffe0e0; }}")
    self._flex_radio_ip_edit.setStyleSheet(_radio_ip_base_ss)

    def _on_radio_ip_changed(text: str):
        # Accept empty (auto-discover), or anything containing a dot (IPv4 /
        # hostname) or colon (IPv6).  Refuse to persist bare tokens like
        # "yes" — they survive textChanged but explode at socket.connect.
        t = text.strip()
        valid = (t == '' or '.' in t or ':' in t)
        if valid:
            self._flex_radio_ip_edit.setStyleSheet(_radio_ip_base_ss)
            _SETTINGS.setValue('flex_radio_ip', t)
        else:
            self._flex_radio_ip_edit.setStyleSheet(_radio_ip_bad_ss)
            print(f"[radio] Radio IP {t!r} doesn't look like an address; not saving",
                  flush=True)

    self._flex_radio_ip_edit.textChanged.connect(_on_radio_ip_changed)
    radio_form.addRow("Radio IP:", self._flex_radio_ip_edit)

    # WS Skim's own panadapter (default off: follow the operator's SmartSDR pan).
    from ..sources.flex_pan import SETTING_KEY as _OWN_KEY
    try:
        _own_saved = str(_SETTINGS.value(_OWN_KEY, 'false')).lower() in ('true', '1')
    except Exception:
        _own_saved = False
    self._flex_own_pan = _own_saved
    self._flex_own_pan_cb = QtWidgets.QCheckBox("WS Skim makes its own panadapter")
    self._flex_own_pan_cb.setChecked(_own_saved)
    self._flex_own_pan_cb.setStyleSheet(f"QCheckBox {{ font-family: {_FONT}; font-size: {_FSZ}; }}")
    self._flex_own_pan_cb.setToolTip(
        "Experimental and Flex-specific.  Not needed for normal same-band\n"
        "click-to-work, which uses your existing radio and WSJT-X.\n\n"
        "On: WS Skim opens a panadapter of its own on the radio (it shows in\n"
        "SmartSDR and on the front panel, with a muted slice), keeps it on the\n"
        "selected band with the FT8 and FT4 frequencies inside, and receives it\n"
        "at 96 kHz (48 kHz while MSK144 is on).  It is removed when WS Skim\n"
        "stops.  Your own panadapters, slices and transmit settings are not\n"
        "touched.\n\n"
        "Off: WS Skim receives whatever your SmartSDR panadapter shows.")

    def _on_own_pan_toggled(checked: bool):
        self._flex_own_pan = bool(checked)
        _SETTINGS.setValue(_OWN_KEY, bool(checked))
        if not checked:
            try:
                from ..wsjtx import click_to_work as _ctw
                _ctw.close_session(self)      # WSJT-X for WS Skim goes with the pan
            except Exception as exc:
                print(f"[radio] could not close WSJT-X for WS Skim: {exc}", flush=True)
        if getattr(self, 'radio_client', None) is not None:
            self._flex_restart_pending = True   # the radio thread reconnects

    self._flex_own_pan_cb.toggled.connect(_on_own_pan_toggled)

    # WSJT-X for WS Skim (click-to-work on WS Skim's own slice).
    self._skim_wsjtx_btn = QtWidgets.QPushButton("Set up WSJT-X")
    self._skim_wsjtx_btn.setStyleSheet(f"QPushButton {{ font-family: {_FONT}; font-size: {_FSZ}; }}")
    self._skim_wsjtx_btn.setToolTip(
        "Makes a separate WSJT-X, \"WSJT-X for WS Skim\", that runs on WS Skim's own\n"
        "slice, and a launcher for it.  Then double-click a station in the roster\n"
        "and that WSJT-X calls it.  Your other WSJT-X copies are not changed.\n"
        "Experimental. Needs the own-panadapter box above, plus nCAT and nDAX for WS Skim's slice.")
    self._skim_wsjtx_btn.clicked.connect(lambda: _on_set_up_wsjtx(self))
    from ..wsjtx.skim_session import SETTING_KEY as _AUTO_KEY
    try:
        _auto_saved = str(_SETTINGS.value(_AUTO_KEY, 'true')).lower() in ('true', '1')
    except Exception:
        _auto_saved = True
    self._skim_autostart = _auto_saved
    self._skim_autostart_cb = QtWidgets.QCheckBox("Start WSJT-X for WS Skim with WS Skim")
    self._skim_autostart_cb.setChecked(_auto_saved)
    self._skim_autostart_cb.setStyleSheet(f"QCheckBox {{ font-family: {_FONT}; font-size: {_FSZ}; }}")
    self._skim_autostart_cb.setToolTip(
        "On: once WS Skim's own panadapter is up, WS Skim starts WSJT-X for WS Skim\n"
        "and leaves it running (with Enable Tx off) until WS Skim stops or the\n"
        "panadapter box is unticked, then closes it.  Make its window small or\n"
        "minimise it; when you double-click a station in the roster it comes back.\n"
        "If you close it, it starts again on your next double-click.\n"
        "Your other WSJT-X copies are never started or closed.\n\n"
        "Off: start WSJT-X for WS Skim yourself from its launcher.")

    def _on_autostart_toggled(checked: bool):
        self._skim_autostart = bool(checked)
        _SETTINGS.setValue(_AUTO_KEY, bool(checked))

    self._skim_autostart_cb.toggled.connect(_on_autostart_toggled)
    self._skim_wsjtx_val = QtWidgets.QLabel("")
    self._skim_wsjtx_val.setWordWrap(True)
    self._skim_wsjtx_val.setStyleSheet(
        f"QLabel {{ font-family: {_FONT}; font-size: {_FSZ}; color: #333333; }}")
    _skim_timer = QtCore.QTimer(win)
    _skim_timer.setInterval(2000)
    _skim_timer.timeout.connect(lambda: _refresh_skim_wsjtx(self))
    _skim_timer.start()
    self._skim_wsjtx_timer = _skim_timer

    radio_form.addRow("Status:",   _sl("_flex_status_val", "Idle", "#c76000"))
    radio_form.addRow("Model:",    _sl("_flex_model_val"))
    radio_form.addRow("Serial:",   _sl("_flex_serial_val"))
    radio_form.addRow("Firmware:", _sl("_flex_firmware_val"))
    radio_form.addRow("IP:",       _sl("_flex_ip_val"))
    layout.addWidget(radio_grp)

    exp_grp, exp_form = _form_group("Experimental")
    exp_grp.setStyleSheet(_GRP_SS)
    exp_form.addRow(self._flex_own_pan_cb)
    exp_form.addRow(self._skim_wsjtx_btn)
    exp_form.addRow(self._skim_autostart_cb)
    exp_form.addRow(self._skim_wsjtx_val)
    layout.addWidget(exp_grp)

    # ── Panadapters + Slices ──
    _TBL_FONT = _FONT
    _TBL_SZ   = _FSZ

    state_grp = QtWidgets.QGroupBox("Radio State")
    state_grp.setStyleSheet(
        f"QGroupBox {{ font-family: {_TBL_FONT}; font-size: {_TBL_SZ}; }}"
        f"QGroupBox::title {{ font-family: {_TBL_FONT}; font-size: {_TBL_SZ}; }}"
    )
    state_layout = QtWidgets.QVBoxLayout(state_grp)
    state_layout.setContentsMargins(4, 4, 4, 4)
    state_layout.setSpacing(2)

    def _make_table(col_headers, show_vheader=False):
        tbl = QtWidgets.QTableWidget(4, len(col_headers))
        tbl.setHorizontalHeaderLabels(col_headers)
        tbl.verticalHeader().setVisible(show_vheader)
        tbl.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        tbl.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        tbl.setFocusPolicy(QtCore.Qt.NoFocus)
        tbl.setStyleSheet(
            f"QTableWidget {{ font-family: {_TBL_FONT}; font-size: {_TBL_SZ}; "
            f"gridline-color: #cccccc; background: #ffffff; color: #000000; }}"
            f"QHeaderView::section {{ font-family: {_TBL_FONT}; font-size: {_TBL_SZ}; "
            f"background: #f0f0f0; color: #333333; "
            f"padding: 1px; border: 1px solid #cccccc; }}"
            f"QTableWidget::item {{ padding: 1px; }}"
        )
        tbl.horizontalHeader().setStretchLastSection(True)
        tbl.horizontalHeader().setDefaultSectionSize(70)
        tbl.verticalHeader().setDefaultSectionSize(20)
        tbl.setShowGrid(True)
        row_h = tbl.verticalHeader().defaultSectionSize()
        hdr_h = tbl.horizontalHeader().sizeHint().height()
        tbl.setFixedHeight(hdr_h + 4 * row_h + 2)
        return tbl

    pan_lbl = QtWidgets.QLabel("Panadapters")
    pan_lbl.setStyleSheet(f"QLabel {{ font-family: {_TBL_FONT}; font-size: {_TBL_SZ}; color: #555555; }}")
    state_layout.addWidget(pan_lbl)
    self._flex_pan_table = _make_table(["Fc (kHz)", "Span", "Ant", "DAXIQ"], show_vheader=True)
    for row in range(4):
        self._flex_pan_table.setVerticalHeaderItem(row, QtWidgets.QTableWidgetItem(str(row)))
        for col in range(4):
            item = QtWidgets.QTableWidgetItem("—")
            item.setTextAlignment(QtCore.Qt.AlignCenter)
            self._flex_pan_table.setItem(row, col, item)
    state_layout.addWidget(self._flex_pan_table)

    slice_lbl = QtWidgets.QLabel("Slices")
    slice_lbl.setStyleSheet(f"QLabel {{ font-family: {_TBL_FONT}; font-size: {_TBL_SZ}; color: #555555; }}")
    state_layout.addWidget(slice_lbl)
    self._flex_slice_table = _make_table(["Freq (kHz)", "Mode", "Pan", "DAX", "Owner"], show_vheader=True)
    for row in range(4):
        ltr_item = QtWidgets.QTableWidgetItem(str(row))
        ltr_item.setTextAlignment(QtCore.Qt.AlignCenter)
        self._flex_slice_table.setVerticalHeaderItem(row, ltr_item)
        for col in range(5):
            item = QtWidgets.QTableWidgetItem("—")
            item.setTextAlignment(QtCore.Qt.AlignCenter)
            self._flex_slice_table.setItem(row, col, item)
    state_layout.addWidget(self._flex_slice_table)

    layout.addWidget(state_grp)

    # ── DAXIQ Stream ──
    dax_grp, dax_form = _form_group("DAXIQ Stream", compact=True)
    dax_grp.setStyleSheet(_GRP_SS)
    dax_form.addRow("DAX Channel:", _sl("_flex_dax_ch_val"))
    dax_form.addRow("Stream ID:",   _sl("_flex_stream_id_val"))
    dax_form.addRow("UDP Port:",    _sl("_flex_udp_port_val"))
    dax_form.addRow("Mode:",        _sl("_flex_mode_val"))
    dax_form.addRow("Pkt Rate:",    _sl("_flex_pkt_rate_val"))
    dax_form.addRow("Queue:",       _sl("_flex_vita_queue_val"))
    dax_form.addRow("Loss:",        _sl("_flex_loss_val"))
    layout.addWidget(dax_grp)

    # ── IF Stream ──
    stream_grp, stream_form = _form_group("IF Stream", compact=True)
    stream_grp.setStyleSheet(_GRP_SS)
    _if_lbl = QtWidgets.QLabel("IF centre:")
    _if_lbl.setToolTip(
        "Frequency at DC in the DAX IQ stream (digital IF). "
        "Matches the SmartSDR slice or panadapter centre tied to this stream."
    )
    stream_form.addRow(_if_lbl, _sl("_flex_freq_val"))
    _msk_lbl = QtWidgets.QLabel("Decodable dial range:")
    _msk_lbl.setToolTip(
        "USB dial frequency range a station can be tuned to and still be decoded. "
        "Derived from the channelizer audio passband (300–2700 Hz above each channel "
        "centre), converted to dial frequency by subtracting the 1500 Hz MSK144 "
        "audio reference.  Covers all auto-detect channels within the IF passband."
    )
    _msk_val = _sl("_flex_msk_span_val", "—")
    _msk_val.setToolTip(_msk_lbl.toolTip())
    stream_form.addRow(_msk_lbl, _msk_val)
    _add_stream_rows(stream_form, self, "_flex")
    layout.addWidget(stream_grp)

    layout.addStretch()


# ── Window 3: USRP B210 ───────────────────────────────────────────────────────

def setup_usrp_window(self, view_action):
    """Build the USRP B210 interface panel window."""
    from .ui import _PanelWindow
    from .visualizer import _SETTINGS

    win = _PanelWindow("WS Skim — USRP B210", view_action, self, 'usrp_geometry')
    win.setMinimumSize(320, 360)
    layout = QtWidgets.QVBoxLayout(win)
    layout.setContentsMargins(8, 8, 8, 8)
    layout.setSpacing(6)
    self._usrp_win = win

    # ── Radio (hardware identity) ──
    radio_grp, radio_form = _form_group("Radio", compact=True)
    radio_form.addRow("Serial:",   _stat_label(self, "_usrp_serial_val"))
    radio_form.addRow("Firmware:", _stat_label(self, "_usrp_firmware_val"))
    radio_form.addRow("FPGA:",     _stat_label(self, "_usrp_fpga_val"))
    layout.addWidget(radio_grp)

    # ── IF Stream (shared / per-source) ──
    stream_grp, stream_form = _form_group("IF Stream")
    stream_form.addRow("Center Freq:",   _stat_label(self, "_usrp_freq_val"))
    stream_form.addRow("Sample Rate:",   _stat_label(self, "_usrp_rate_val"))
    stream_form.addRow("Data Rate:",     _stat_label(self, "_usrp_data_rate_val"))
    stream_form.addRow("Buffer Drops:",  _stat_label(self, "_usrp_drops_val", color="#c76000"))
    stream_form.addRow("Queue:",         _stat_label(self, "_usrp_queue_val"))
    layout.addWidget(stream_grp)

    # ── RF 0 ──
    rxa_grp = QtWidgets.QGroupBox("RF 0")
    rxa_form = QtWidgets.QFormLayout(rxa_grp)
    rxa_form.setVerticalSpacing(4)
    rxa_form.setHorizontalSpacing(8)

    rxa_form.addRow("Status:", _stat_label(self, "_usrp_rx0_status_val"))

    try:
        _gain_saved = float(_SETTINGS.value('usrp_gain_db', 50.0))
    except (ValueError, TypeError):
        _gain_saved = 50.0
    self._usrp_gain_db = _gain_saved
    self._usrp_gain_label = QtWidgets.QLabel(f"{_gain_saved:.0f} dB")
    self._usrp_gain_label.setStyleSheet(
        "QLabel { color: #1a6b1a; font-family: monospace; min-width: 48px; }"
    )
    self._usrp_gain_slider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
    self._usrp_gain_slider.setMinimum(0)
    self._usrp_gain_slider.setMaximum(76)
    self._usrp_gain_slider.setValue(int(_gain_saved))
    self._usrp_gain_slider.setTickPosition(QtWidgets.QSlider.TicksBelow)
    self._usrp_gain_slider.setTickInterval(10)
    self._usrp_gain_slider.valueChanged.connect(self.on_usrp_gain_changed)
    gain_row = QtWidgets.QHBoxLayout()
    gain_row.addWidget(self._usrp_gain_slider, stretch=1)
    gain_row.addWidget(self._usrp_gain_label)
    rxa_form.addRow("Gain:", gain_row)

    try:
        _ant_saved = str(_SETTINGS.value('usrp_antenna', 'RX2'))
    except Exception:
        _ant_saved = 'RX2'
    self._usrp_antenna_combo = QtWidgets.QComboBox()
    self._usrp_antenna_combo.addItems(["RX2", "TX/RX"])
    self._usrp_antenna_combo.setCurrentText(_ant_saved)
    self._usrp_antenna_combo.currentTextChanged.connect(self.on_usrp_antenna_changed)
    rxa_form.addRow("Antenna:", self._usrp_antenna_combo)
    rxa_form.addRow("Noise Floor:", _stat_label(self, "_usrp_noise_dbfs_val"))
    rxa_form.addRow("Peak raw:",    _stat_label(self, "_usrp_peak_raw_dbfs_val"))
    rxa_form.addRow("Peak clean:",  _stat_label(self, "_usrp_peak_dbfs_val"))
    self._usrp_blanker_bar = _BlankerBar()
    rxa_form.addRow(self._usrp_blanker_bar)
    layout.addWidget(rxa_grp)

    # ── RF 1 (second polarization channel, always RX2 port) ──
    rxb_grp = QtWidgets.QGroupBox("RF 1")
    rxb_form = QtWidgets.QFormLayout(rxb_grp)
    rxb_form.setVerticalSpacing(4)
    rxb_form.setHorizontalSpacing(8)

    rxb_form.addRow("Status:", _stat_label(self, "_usrp_rx1_status_val"))

    try:
        _ant1_saved = str(_SETTINGS.value('usrp_antenna_ch1', 'RX2'))
    except Exception:
        _ant1_saved = 'RX2'
    self._usrp_antenna_combo_ch1 = QtWidgets.QComboBox()
    self._usrp_antenna_combo_ch1.addItems(["RX2", "TX/RX"])
    self._usrp_antenna_combo_ch1.setCurrentText(_ant1_saved)
    self._usrp_antenna_combo_ch1.currentTextChanged.connect(self.on_usrp_antenna_ch1_changed)
    rxb_form.addRow("Antenna:", self._usrp_antenna_combo_ch1)

    try:
        _gain1_saved = float(_SETTINGS.value('usrp_gain_db_ch1', _gain_saved))
    except (ValueError, TypeError):
        _gain1_saved = _gain_saved
    self._usrp_gain_db_ch1 = _gain1_saved
    self._usrp_gain_label_ch1 = QtWidgets.QLabel(f"{_gain1_saved:.0f} dB")
    self._usrp_gain_label_ch1.setStyleSheet(
        "QLabel { color: #1a6b1a; font-family: monospace; min-width: 48px; }"
    )
    self._usrp_gain_slider_ch1 = QtWidgets.QSlider(QtCore.Qt.Horizontal)
    self._usrp_gain_slider_ch1.setMinimum(0)
    self._usrp_gain_slider_ch1.setMaximum(76)
    self._usrp_gain_slider_ch1.setValue(int(_gain1_saved))
    self._usrp_gain_slider_ch1.setTickPosition(QtWidgets.QSlider.TicksBelow)
    self._usrp_gain_slider_ch1.setTickInterval(10)
    self._usrp_gain_slider_ch1.valueChanged.connect(self.on_usrp_gain_ch1_changed)
    gain1_row = QtWidgets.QHBoxLayout()
    gain1_row.addWidget(self._usrp_gain_slider_ch1, stretch=1)
    gain1_row.addWidget(self._usrp_gain_label_ch1)
    rxb_form.addRow("Gain:", gain1_row)
    rxb_form.addRow("Noise Floor:", _stat_label(self, "_usrp_noise_dbfs_ch1_val"))
    rxb_form.addRow("Peak raw:",    _stat_label(self, "_usrp_peak_raw_dbfs_ch1_val"))
    rxb_form.addRow("Peak clean:",  _stat_label(self, "_usrp_peak_dbfs_ch1_val"))
    self._usrp_blanker_bar_ch1 = _BlankerBar()
    rxb_form.addRow(self._usrp_blanker_bar_ch1)
    layout.addWidget(rxb_grp)

    layout.addStretch()


# ── Window 4: Airspy HF+ ─────────────────────────────────────────────────────

def setup_airspy_window(self, view_action):
    """Build the Airspy HF+ interface panel window."""
    from .ui import _PanelWindow

    win = _PanelWindow("WS Skim — Airspy HF+", view_action, self, 'airspy_geometry')
    win.setMinimumSize(320, 280)
    layout = QtWidgets.QVBoxLayout(win)
    layout.setContentsMargins(8, 8, 8, 8)
    layout.setSpacing(6)
    self._airspy_win = win

    stream_grp, stream_form = _form_group("IF Stream")
    stream_form.addRow("Center Freq:",   _stat_label(self, "_airspy_freq_val"))
    _add_stream_rows(stream_form, self, "_airspy")
    stream_form.addRow("HW Rate:",       _stat_label(self, "_airspy_hw_rate_val"))
    stream_form.addRow("Decimation:",    _stat_label(self, "_airspy_decim_val"))
    stream_form.addRow("IQ Correction:", _stat_label(self, "_airspy_iq_corr_val"))
    layout.addWidget(stream_grp)
    layout.addStretch()


# ── Window 5: RTL-SDR ─────────────────────────────────────────────────────────

def setup_rtlsdr_window(self, view_action):
    """Build the RTL-SDR interface panel window."""
    from .ui import _PanelWindow

    win = _PanelWindow("WS Skim — NESDR Smart (RTL-SDR)", view_action, self, 'rtlsdr_geometry')
    win.setMinimumSize(320, 280)
    layout = QtWidgets.QVBoxLayout(win)
    layout.setContentsMargins(8, 8, 8, 8)
    layout.setSpacing(6)
    self._rtlsdr_win = win

    stream_grp, stream_form = _form_group("IF Stream")
    stream_form.addRow("Center Freq:",  _stat_label(self, "_rtlsdr_freq_val"))
    _add_stream_rows(stream_form, self, "_rtlsdr")
    stream_form.addRow("Device Index:", _stat_label(self, "_rtlsdr_index_val"))
    stream_form.addRow("Gain:",         _stat_label(self, "_rtlsdr_gain_val"))
    stream_form.addRow("HW Rate:",      _stat_label(self, "_rtlsdr_hw_rate_val"))
    stream_form.addRow("Decimation:",   _stat_label(self, "_rtlsdr_decim_val"))
    layout.addWidget(stream_grp)
    layout.addStretch()


# ── Window 5b: SDRplay (SDRconnect) ──────────────────────────────────────────

_SDRC_TUNER_CHOICES = (("primary", "Tuner 1 (A)"), ("secondary", "Tuner 2 (B)"))
_SDRC_MODE_CHOICES = (("single", "Single tuner"), ("dual", "Dual tuner"))


def setup_sdrconnect_window(self, view_action):
    """Build the SDRplay (SDRconnect) source window: settings plus live status."""
    from .ui import _PanelWindow
    from ..sources.control.sdrconnect import _sdrconnect_settings

    win = _PanelWindow("WS Skim — SDRplay (SDRconnect)", view_action, self,
                       'sdrconnect_geometry')
    win.setMinimumSize(360, 420)
    layout = QtWidgets.QVBoxLayout(win)
    layout.setContentsMargins(8, 8, 8, 8)
    layout.setSpacing(6)
    self._sdrconnect_win = win
    cfg = _sdrconnect_settings()

    help_lbl = QtWidgets.QLabel(
        "WS Skim gets IQ from SDRplay's SDRconnect program.  If SDRconnect is "
        "not running and Start SDRconnect is ticked, WS Skim starts it "
        "(the background program when it is installed, otherwise the normal "
        "window).  A copy that is already running is used as-is, and "
        "SDRconnect is left running when WS Skim closes.  If you start "
        "SDRconnect yourself, press Play and turn on WebSocket Server "
        "(⋯ menu).")
    help_lbl.setWordWrap(True)
    help_lbl.setStyleSheet("QLabel { color: #444444; }")
    layout.addWidget(help_lbl)

    conn_grp, conn_form = _form_group("Settings")
    self._sdrc_host_edit = QtWidgets.QLineEdit(cfg['host'])
    self._sdrc_host_edit.setToolTip("Computer running SDRconnect (127.0.0.1 = this one)")
    conn_form.addRow("Host:", self._sdrc_host_edit)
    self._sdrc_port_spin = QtWidgets.QSpinBox()
    self._sdrc_port_spin.setRange(1, 65535)
    self._sdrc_port_spin.setValue(cfg['port'])
    self._sdrc_port_spin.setToolTip("SDRconnect WebSocket port (5454 unless you changed it)")
    conn_form.addRow("WebSocket Port:", self._sdrc_port_spin)

    def _combo(choices, current):
        cb = QtWidgets.QComboBox()
        for key, label in choices:
            cb.addItem(label, key)
        idx = max(0, cb.findData(current))
        cb.setCurrentIndex(idx)
        return cb

    self._sdrc_autostart_check = QtWidgets.QCheckBox(
        "Start SDRconnect if it isn't running")
    self._sdrc_autostart_check.setChecked(cfg.get('autostart', True))
    self._sdrc_autostart_check.setToolTip(
        "When this source is picked and SDRconnect is not already answering, "
        "WS Skim starts it.  A copy that is already running is used as-is.  "
        "SDRconnect is left running when WS Skim closes or you switch source.")
    conn_form.addRow(self._sdrc_autostart_check)
    self._sdrc_mode_combo = _combo(_SDRC_MODE_CHOICES, cfg['device_mode'])
    self._sdrc_mode_combo.setToolTip(
        "RSPduo mode used when WS Skim picks the device (a fresh SDRconnect).\n"
        "Single: one tuner, up to 10 MHz wide.  Dual: both tuners, 2 MHz each.\n"
        "An SDRconnect that already has a device open is not changed.")
    conn_form.addRow("RSPduo Mode:", self._sdrc_mode_combo)
    self._sdrc_tuner_combo = _combo(_SDRC_TUNER_CHOICES, cfg['tuner'])
    self._sdrc_tuner_combo.setToolTip("Which RSPduo tuner WS Skim listens to (Tuner 2 needs dual-tuner mode).  "
                                      "To decode two bands, leave this on Tuner 1 (A) and tick "
                                      "Tuner 2 in the main window's toolbar.")
    conn_form.addRow("Tuner:", self._sdrc_tuner_combo)
    self._sdrc_lna_spin = QtWidgets.QSpinBox()
    self._sdrc_lna_spin.setRange(-1, 27)
    self._sdrc_lna_spin.setSpecialValueText("Leave as set")
    self._sdrc_lna_spin.setValue(cfg['lna_state'])
    self._sdrc_lna_spin.setToolTip(
        "RF gain reduction step.  0 is the MOST gain; higher numbers add\n"
        "attenuation.  'Leave as set' keeps SDRconnect's setting.")
    conn_form.addRow("LNA State:", self._sdrc_lna_spin)
    self._sdrc_antenna_combo = QtWidgets.QComboBox()
    self._sdrc_antenna_combo.setEditable(False)
    self._sdrc_antenna_combo.addItem("Leave as set", "")
    for ant in ("Tuner 1 50 ohm", "HiZ Port"):
        self._sdrc_antenna_combo.addItem(ant, ant)
    if cfg['antenna'] and self._sdrc_antenna_combo.findData(cfg['antenna']) < 0:
        self._sdrc_antenna_combo.addItem(cfg['antenna'], cfg['antenna'])
    self._sdrc_antenna_combo.setCurrentIndex(max(0, self._sdrc_antenna_combo.findData(cfg['antenna'])))
    self._sdrc_antenna_combo.setToolTip("Antenna port (RSPduo Tuner 1 has 50 ohm and Hi-Z)")
    conn_form.addRow("Antenna:", self._sdrc_antenna_combo)
    self._sdrc_tune_check = QtWidgets.QCheckBox("WS Skim tunes the radio to the band")
    self._sdrc_tune_check.setChecked(cfg['control_tuning'])
    self._sdrc_tune_check.setToolTip(
        "When the band's frequency is outside what SDRconnect is receiving,\n"
        "WS Skim moves the tuner there (100 kHz below the frequency).\n"
        "Untick to leave tuning to you in SDRconnect.")
    conn_form.addRow(self._sdrc_tune_check)
    apply_btn = QtWidgets.QPushButton("Apply and Reconnect")
    apply_btn.clicked.connect(lambda: on_sdrconnect_apply_clicked(self))
    conn_form.addRow(apply_btn)
    layout.addWidget(conn_grp)

    st_grp, st_form = _form_group("Status")
    _stat_label(self, "_sdrc_status_val", color="#1a1a1a")
    self._sdrc_status_val.setWordWrap(True)
    self._sdrc_status_val.setStyleSheet("QLabel { color: #1a1a1a; }")
    st_form.addRow("State:",         self._sdrc_status_val)
    st_form.addRow("Device:",        _stat_label(self, "_sdrc_device_val"))
    st_form.addRow("Tuner LO:",      _stat_label(self, "_sdrc_lo_val"))
    st_form.addRow("Device Rate:",   _stat_label(self, "_sdrc_hw_rate_val"))
    st_form.addRow("Decimation:",    _stat_label(self, "_sdrc_decim_val"))
    st_form.addRow("LNA State:",     _stat_label(self, "_sdrc_lna_val"))
    st_form.addRow("Antenna:",       _stat_label(self, "_sdrc_ant_val"))
    _add_stream_rows(st_form, self, "_sdrc")
    st_form.addRow("Input:",         _stat_label(self, "_sdrc_in_val"))
    self._sdrc_rx2_val = _stat_label(self, "_sdrc_rx2_val")
    self._sdrc_rx2_val.setWordWrap(True)
    self._sdrc_rx2_val.setToolTip("Tuner 2 is switched on and given its band in the "
                                  "main window's toolbar")
    st_form.addRow("Tuner 2:",       self._sdrc_rx2_val)
    layout.addWidget(st_grp)
    layout.addStretch()


def on_sdrconnect_apply_clicked(self):
    """Save SDRconnect settings and reconnect with them."""
    import threading
    from .visualizer import _SETTINGS
    _SETTINGS.setValue('sdrconnect_host', self._sdrc_host_edit.text().strip() or '127.0.0.1')
    _SETTINGS.setValue('sdrconnect_port', int(self._sdrc_port_spin.value()))
    _SETTINGS.setValue('sdrconnect_autostart', bool(self._sdrc_autostart_check.isChecked()))
    _SETTINGS.setValue('sdrconnect_device_mode', self._sdrc_mode_combo.currentData())
    _SETTINGS.setValue('sdrconnect_tuner', self._sdrc_tuner_combo.currentData())
    _SETTINGS.setValue('sdrconnect_lna_state', int(self._sdrc_lna_spin.value()))
    _SETTINGS.setValue('sdrconnect_antenna', self._sdrc_antenna_combo.currentData() or '')
    _SETTINGS.setValue('sdrconnect_control_tuning', bool(self._sdrc_tune_check.isChecked()))
    _SETTINGS.sync()

    old = getattr(self, 'sdrconnect_client', None)
    self._sdrconnect_started = False
    self.sdrconnect_client = None
    from ..sources.control.sdrconnect import _connect_sdrconnect_client
    _connect_sdrconnect_client(self)        # new client; the radio thread starts it
    if old is not None:
        threading.Thread(target=old.stop, name="sdrconnect-stop", daemon=True).start()
    if getattr(self, 'rx2', None) is not None:     # Tuner 2 restarts with the new settings
        from ..sources.receivers import stop as _stop_rx2
        threading.Thread(target=_stop_rx2, args=(self,), name="rx2-stop", daemon=True).start()
    self.statusBar().showMessage("SDRconnect settings saved — reconnecting", 4000)


def _update_sdrconnect_window(self, sig_str, noise_str, rate_str, drops_str):
    sc = getattr(self, 'sdrconnect_client', None)
    if sc is None:
        _setlbl(self, '_sdrc_status_val', "Not selected" if self.source_mode != 'sdrconnect'
                else "Source not available (see console)")
        return
    _setlbl(self, '_sdrc_status_val', sc.status_text)
    color = {"streaming": "#1a6b1a", "unreachable": "#b71c1c", "error": "#b71c1c",
             "out_of_span": "#c76000"}.get(sc.status, "#1a1a1a")
    self._sdrc_status_val.setStyleSheet(f"QLabel {{ color: {color}; }}")
    _setlbl(self, '_sdrc_device_val', f"{sc.active_device or '—'}  ({sc.tuner})")
    if sc.device_center_hz:
        _setlbl(self, '_sdrc_lo_val', f"{sc.device_center_hz/1e6:.6f} MHz  "
                                      f"(offset {sc.offset_hz/1e3:+.1f} kHz)")
    else:
        _setlbl(self, '_sdrc_lo_val', "—")
    _setlbl(self, '_sdrc_hw_rate_val', f"{sc.device_rate/1e6:.3f} MHz" if sc.device_rate else "—")
    _setlbl(self, '_sdrc_decim_val', sc.decimator_desc)
    lna = "—" if sc.lna_state_actual is None else str(sc.lna_state_actual)
    if sc.lna_state_max is not None:
        lna += f" of 0–{sc.lna_state_max} (0 = most gain)"
    _setlbl(self, '_sdrc_lna_val', lna)
    _setlbl(self, '_sdrc_ant_val', sc.active_antenna or "—")
    drops = sc.queue_drops + sc.resyncs
    _set_stream_vals(self, "_sdrc", rate_str, sig_str, noise_str,
                     f"{sc.queue_drops} queue, {sc.resyncs} gaps" if drops else "0")
    _set_queue_label(self, '_sdrc_queue_val', sc.sample_queue)
    _setlbl(self, '_sdrc_in_val', f"{sc.messages} msgs, {sc.bytes_in/1e6:.0f} MB")
    rx2 = getattr(self, 'rx2', None)
    c2 = getattr(rx2, 'client', None)
    if not getattr(self, '_rx2_enabled', False):
        t2 = "off (tick Tuner 2 in the main window's toolbar)"
    elif c2 is None:
        t2 = getattr(self, '_rx2_error', '') or "starting…"
    else:
        lo = (f" · LO {c2.device_center_hz/1e6:.6f} MHz" if c2.device_center_hz else "")
        t2 = f"{c2.calling_freq_mhz:.4f} MHz · {c2.status_text}{lo}"
    _setlbl(self, '_sdrc_rx2_val', t2)


# ── Window 6: SDRangel ───────────────────────────────────────────────────────

def setup_sdrangel_window(self, view_action):
    """Build the SDRangel interface panel window."""
    from .ui import _PanelWindow
    from .visualizer import _SETTINGS

    win = _PanelWindow("WS Skim — SDRangel", view_action, self, 'sdrangel_geometry')
    win.setMinimumSize(340, 480)
    layout = QtWidgets.QVBoxLayout(win)
    layout.setContentsMargins(8, 8, 8, 8)
    layout.setSpacing(6)
    self._sdrangel_win = win

    # ── Connection settings ──
    conn_grp, conn_form = _form_group("Connection")

    try:
        _host_saved = str(_SETTINGS.value('sdrangel_host', 'localhost'))
    except Exception:
        _host_saved = 'localhost'
    self._sdrangel_host_edit = QtWidgets.QLineEdit(_host_saved)
    conn_form.addRow("Host:", self._sdrangel_host_edit)

    try:
        _rest_port_saved = int(_SETTINGS.value('sdrangel_rest_port', 8091))
    except (ValueError, TypeError):
        _rest_port_saved = 8091
    self._sdrangel_rest_port_spin = QtWidgets.QSpinBox()
    self._sdrangel_rest_port_spin.setRange(1024, 65535)
    self._sdrangel_rest_port_spin.setValue(_rest_port_saved)
    conn_form.addRow("REST Port:", self._sdrangel_rest_port_spin)

    try:
        _udp_port_saved = int(_SETTINGS.value('sdrangel_udp_port', 9999))
    except (ValueError, TypeError):
        _udp_port_saved = 9999
    self._sdrangel_udp_port_spin = QtWidgets.QSpinBox()
    self._sdrangel_udp_port_spin.setRange(1024, 65535)
    self._sdrangel_udp_port_spin.setValue(_udp_port_saved)
    conn_form.addRow("UDP Port (H):", self._sdrangel_udp_port_spin)

    try:
        _dev_set_saved = int(_SETTINGS.value('sdrangel_device_set', 0))
    except (ValueError, TypeError):
        _dev_set_saved = 0
    self._sdrangel_dev_set_spin = QtWidgets.QSpinBox()
    self._sdrangel_dev_set_spin.setRange(0, 7)
    self._sdrangel_dev_set_spin.setValue(_dev_set_saved)
    conn_form.addRow("Device Set (H):", self._sdrangel_dev_set_spin)

    try:
        _lo_offset_saved = float(_SETTINGS.value('sdrangel_lo_offset_khz', 50.0))
    except (ValueError, TypeError):
        _lo_offset_saved = 50.0
    self._sdrangel_lo_offset_spin = QtWidgets.QDoubleSpinBox()
    self._sdrangel_lo_offset_spin.setRange(0.0, 500.0)
    self._sdrangel_lo_offset_spin.setDecimals(1)
    self._sdrangel_lo_offset_spin.setSingleStep(10.0)
    self._sdrangel_lo_offset_spin.setValue(_lo_offset_saved)
    conn_form.addRow("LO Offset (kHz):", self._sdrangel_lo_offset_spin)

    try:
        _exe_saved = str(_SETTINGS.value('sdrangel_exe', ''))
    except Exception:
        _exe_saved = ''
    exe_row = QtWidgets.QHBoxLayout()
    self._sdrangel_exe_edit = QtWidgets.QLineEdit(_exe_saved)
    self._sdrangel_exe_edit.setPlaceholderText("(auto-detect)")
    self._sdrangel_exe_edit.setToolTip(
        "Full path to the SDRangel executable for auto-start.\n"
        "Leave blank to search PATH and common install locations."
    )
    exe_browse_btn = QtWidgets.QPushButton("…")
    exe_browse_btn.setMaximumWidth(28)
    exe_browse_btn.clicked.connect(lambda: _sdrangel_browse_exe(self))
    exe_row.addWidget(self._sdrangel_exe_edit, stretch=1)
    exe_row.addWidget(exe_browse_btn)
    conn_form.addRow("SDRangel Path:", exe_row)

    # B210 hardware settings (used by auto_configure_b210).
    try:
        _dev_rate_saved = int(_SETTINGS.value('sdrangel_dev_sample_rate', 192000))
    except (ValueError, TypeError):
        _dev_rate_saved = 192000
    self._sdrangel_dev_rate_spin = QtWidgets.QDoubleSpinBox()
    self._sdrangel_dev_rate_spin.setRange(0.048, 61.44)
    self._sdrangel_dev_rate_spin.setSingleStep(1.0)
    self._sdrangel_dev_rate_spin.setDecimals(3)
    self._sdrangel_dev_rate_spin.setValue(_dev_rate_saved / 1e6)
    self._sdrangel_dev_rate_spin.setSuffix(" MHz")
    conn_form.addRow("Device Rate:", self._sdrangel_dev_rate_spin)

    try:
        _gain_saved = float(_SETTINGS.value('sdrangel_gain_db', 40.0))
    except (ValueError, TypeError):
        _gain_saved = 40.0
    self._sdrangel_gain_spin = QtWidgets.QDoubleSpinBox()
    self._sdrangel_gain_spin.setRange(0.0, 76.0)
    self._sdrangel_gain_spin.setDecimals(0)
    self._sdrangel_gain_spin.setSingleStep(1.0)
    self._sdrangel_gain_spin.setValue(_gain_saved)
    self._sdrangel_gain_spin.setSuffix(" dB")
    conn_form.addRow("Gain:", self._sdrangel_gain_spin)

    # rx_scale: ingress normalization to match ±1.0 convention.
    # SDRangel's decimator adds sqrt(dev_rate/out_rate) amplitude; this corrects it.
    # Auto-computed default at client creation time; tune until levels match B210.
    try:
        _rx_scale_saved = float(_SETTINGS.value('sdrangel_rx_scale', 0.0))
    except (ValueError, TypeError):
        _rx_scale_saved = 0.0
    self._sdrangel_rx_scale_spin = QtWidgets.QDoubleSpinBox()
    self._sdrangel_rx_scale_spin.setRange(0.01, 2.0)
    self._sdrangel_rx_scale_spin.setDecimals(3)
    self._sdrangel_rx_scale_spin.setSingleStep(0.005)
    self._sdrangel_rx_scale_spin.setValue(_rx_scale_saved if _rx_scale_saved > 0 else 0.125)
    self._sdrangel_rx_scale_spin.setToolTip(
        "Ingress amplitude correction. SDRangel's decimator adds gain proportional\n"
        "to sqrt(device_rate / output_rate). Tune until peak levels match the\n"
        "direct B210 path. 0 = auto-compute from sample rates (first run)."
    )
    conn_form.addRow("RX Scale:", self._sdrangel_rx_scale_spin)

    apply_btn = QtWidgets.QPushButton("Apply")
    apply_btn.clicked.connect(lambda: on_sdrangel_apply_clicked(self))
    conn_form.addRow(apply_btn)
    layout.addWidget(conn_grp)

    # ── IF Stream ──
    stream_grp, stream_form = _form_group("IF Stream")
    stream_form.addRow("Device Type:",   _stat_label(self, "_sdrangel_hw_type_val"))
    stream_form.addRow("Device Center:", _stat_label(self, "_sdrangel_freq_val"))
    stream_form.addRow("Dual-pol:",      _stat_label(self, "_sdrangel_dualpol_val"))
    _add_stream_rows(stream_form, self, "_sdrangel")
    stream_form.addRow("Pkt Rate:",      _stat_label(self, "_sdrangel_pkt_rate_val"))
    layout.addWidget(stream_grp)

    # ── RF 0 (H channel) signal levels ──
    rfa_grp, rfa_form = _form_group("RF 0 (H)", compact=True)
    rfa_form.addRow("Noise Floor:", _stat_label(self, "_sdrangel_noise_dbfs_h_val"))
    rfa_form.addRow("Peak raw:",    _stat_label(self, "_sdrangel_peak_raw_h_val"))
    rfa_form.addRow("Peak clean:",  _stat_label(self, "_sdrangel_peak_clean_h_val"))
    self._sdrangel_blanker_bar = _BlankerBar()
    rfa_form.addRow(self._sdrangel_blanker_bar)
    layout.addWidget(rfa_grp)

    # ── RF 1 (V channel) signal levels — hidden until dual-pol active ──
    rfb_grp, rfb_form = _form_group("RF 1 (V)", compact=True)
    rfb_form.addRow("Noise Floor:", _stat_label(self, "_sdrangel_noise_dbfs_v_val"))
    rfb_form.addRow("Peak raw:",    _stat_label(self, "_sdrangel_peak_raw_v_val"))
    rfb_form.addRow("Peak clean:",  _stat_label(self, "_sdrangel_peak_clean_v_val"))
    self._sdrangel_blanker_bar_v = _BlankerBar()
    rfb_form.addRow(self._sdrangel_blanker_bar_v)
    self._sdrangel_rf1_grp = rfb_grp
    rfb_grp.hide()
    layout.addWidget(rfb_grp)

    # ── Service buttons ──
    udp_btn = QtWidgets.QPushButton("Configure UDP Sink")
    udp_btn.setToolTip(
        "Find (or auto-create) and configure the UDPSink channel(s).\n"
        "Sets destination, sample rate, and LO frequency offset."
    )
    udp_btn.clicked.connect(lambda: _sdrangel_configure_udp_sink(self))
    layout.addWidget(udp_btn)

    save_layout_btn = QtWidgets.QPushButton("Save SDRangel Layout")
    save_layout_btn.setToolTip(
        "Save SDRangel's current device set layout as the MAP144 preset.\n"
        "Next time MAP144 starts, SDRangel will be restored to this exact\n"
        "layout including sub-window positions and channel configuration.\n"
        "Also exports a backup file to the WS Skim settings folder."
    )
    save_layout_btn.clicked.connect(lambda: _sdrangel_save_layout(self))
    layout.addWidget(save_layout_btn)
    _stat_label(self, "_sdrangel_layout_status_val", init="—", color="#555555")
    layout.addWidget(self._sdrangel_layout_status_val)

    ssb_btn = QtWidgets.QPushButton("Setup SSB / WSJT-X Service")
    ssb_btn.setToolTip(
        "Find or create SSBDemod channel(s) and a virtual audio device\n"
        "so WSJT-X can tune to the calling frequency.\n"
        "Linux: creates a PipeWire/PulseAudio null sink 'MAP144-WSJT-X'.\n"
        "WSJT-X → select 'Monitor of MAP144-WSJT-X' as sound card."
    )
    ssb_btn.clicked.connect(lambda: _sdrangel_setup_ssb_service(self))
    layout.addWidget(ssb_btn)
    _stat_label(self, "_sdrangel_ssb_status_val", init="—", color="#555555")
    layout.addWidget(self._sdrangel_ssb_status_val)

    # ── SDRangel configuration snapshot ──
    snap_grp  = QtWidgets.QGroupBox("SDRangel Configuration")
    snap_vlay = QtWidgets.QVBoxLayout(snap_grp)
    snap_vlay.setContentsMargins(6, 4, 6, 4)
    snap_vlay.setSpacing(4)

    self._sdrangel_state_text = QtWidgets.QPlainTextEdit()
    self._sdrangel_state_text.setReadOnly(True)
    self._sdrangel_state_text.setPlaceholderText("Click Refresh to query SDRangel state…")
    mono = self._sdrangel_state_text.font()
    mono.setFamily("monospace")
    mono.setPointSize(9)
    self._sdrangel_state_text.setFont(mono)
    self._sdrangel_state_text.setMinimumHeight(130)
    self._sdrangel_state_text.setMaximumHeight(240)
    snap_vlay.addWidget(self._sdrangel_state_text)

    refresh_btn = QtWidgets.QPushButton("Refresh")
    refresh_btn.setToolTip("Query SDRangel REST API and update the configuration snapshot.")
    refresh_btn.clicked.connect(lambda: _sdrangel_probe_state(self))
    snap_vlay.addWidget(refresh_btn)
    layout.addWidget(snap_grp)

    layout.addStretch()


def _sdrangel_browse_exe(self):
    """Open a file browser to select the SDRangel executable."""
    path, _ = QtWidgets.QFileDialog.getOpenFileName(
        None, "Select SDRangel Executable", "/opt",
        "Executables (sdrangel sdrangel.exe *);;All files (*)"
    )
    if path:
        self._sdrangel_exe_edit.setText(path)


def on_sdrangel_apply_clicked(self):
    """Apply SDRangel connection settings: save to QSettings and recreate the clients."""
    from .visualizer import _SETTINGS

    host       = self._sdrangel_host_edit.text().strip() or 'localhost'
    rest_port  = self._sdrangel_rest_port_spin.value()
    udp_port   = self._sdrangel_udp_port_spin.value()
    device_set = self._sdrangel_dev_set_spin.value()
    lo_offset  = self._sdrangel_lo_offset_spin.value()
    exe_path   = self._sdrangel_exe_edit.text().strip()
    dev_rate   = int(self._sdrangel_dev_rate_spin.value() * 1e6)
    gain_db    = self._sdrangel_gain_spin.value()
    rx_scale   = self._sdrangel_rx_scale_spin.value()

    _SETTINGS.setValue('sdrangel_host',              host)
    _SETTINGS.setValue('sdrangel_rest_port',         rest_port)
    _SETTINGS.setValue('sdrangel_udp_port',          udp_port)
    _SETTINGS.setValue('sdrangel_device_set',        device_set)
    _SETTINGS.setValue('sdrangel_lo_offset_khz',     lo_offset)
    _SETTINGS.setValue('sdrangel_exe',               exe_path)
    _SETTINGS.setValue('sdrangel_dev_sample_rate',   dev_rate)
    _SETTINGS.setValue('sdrangel_gain_db',           gain_db)
    _SETTINGS.setValue('sdrangel_rx_scale',          rx_scale)

    # Stop only the UDP recv threads — do NOT terminate SDRangel itself.
    # _stop_sdrangel_source (which kills the process) is only for switching
    # to a different source type.  Here we just release the UDP sockets so
    # the new clients can bind to the same ports, then let the drain loop
    # call _start_sdrangel_source to reconnect with the updated settings.
    for _sc in (getattr(self, 'sdrangel_client', None),
                getattr(self, 'sdrangel_client_v', None)):
        if _sc is not None:
            try:
                _sc.stop()
            except Exception:
                log.debug('%s: ignored error', 'on_sdrangel_apply_clicked', exc_info=True)
    self.sdrangel_client   = None
    self.sdrangel_client_v = None
    self._sdrangel_started = False   # force drain loop to call _start_sdrangel_source

    try:
        from ..sources.sdrangel_source import SDRAngelSource
        self.sdrangel_client = SDRAngelSource(
            host             = host,
            rest_port        = rest_port,
            udp_port         = udp_port,
            device_set       = device_set,
            calling_freq_mhz = self.calling_freq_mhz,
            lo_offset_khz    = lo_offset,
            target_rate      = rates.BASE_RATE,
            exe_path         = exe_path or None,
            dev_sample_rate  = dev_rate,
            gain_db          = gain_db,
            stream_index     = 0,
            rx_scale         = rx_scale if rx_scale > 0 else None,
        )
        _udp_port_v = udp_port - 1
        _dev_set_v  = device_set + 1
        self.sdrangel_client_v = SDRAngelSource(
            host             = host,
            rest_port        = rest_port,
            udp_port         = _udp_port_v,
            device_set       = _dev_set_v,
            calling_freq_mhz = self.calling_freq_mhz,
            lo_offset_khz    = lo_offset,
            target_rate      = rates.BASE_RATE,
            exe_path         = exe_path or None,
            dev_sample_rate  = dev_rate,
            gain_db          = gain_db,
            stream_index     = 1,
            rx_scale         = rx_scale if rx_scale > 0 else None,
        )
        print("[sdrangel] H+V clients recreated with new settings", flush=True)
    except Exception as exc:
        print(f"[sdrangel] client recreation failed: {exc}", flush=True)
        self.sdrangel_client   = None
        self.sdrangel_client_v = None


def _sdrangel_probe_state(self):
    """Query SDRangel REST API and update the configuration snapshot text panel."""
    sc = getattr(self, 'sdrangel_client', None)
    if sc is None:
        txt = getattr(self, '_sdrangel_state_text', None)
        if txt:
            txt.setPlainText("No client — select SDRangel source first.")
        return
    # Runs on the Qt thread; probe_full_state makes a few REST calls (~100 ms).
    text = sc.probe_full_state()
    txt  = getattr(self, '_sdrangel_state_text', None)
    if txt:
        txt.setPlainText(text)


def _sdrangel_save_layout(self):
    """Save SDRangel's current window layout for use on next restart.

    SDRangel only writes window positions to its config file when it exits.
    This function quits SDRangel gracefully (so it flushes geometry), copies
    the config file, then sets the flag so MAP144 relaunches SDRangel with the
    saved layout.  Data flow resumes automatically after relaunch.
    """
    import os
    from ..sources.sdrangel_source import _terminate_sdrangel, _save_sdrangel_layout

    _setlbl(self, "_sdrangel_layout_status_val", "Saving — quitting SDRangel…")

    import ws_skim.sources.sdrangel_source as _ss
    _proc = _ss._sdrangel_proc
    print(f"[sdrangel] save_layout: _sdrangel_proc={_proc}  pid={getattr(_proc,'pid',None)}",
          flush=True)

    # Stop UDP recv threads so sockets are free for the relaunch.
    for _sc in (getattr(self, 'sdrangel_client', None),
                getattr(self, 'sdrangel_client_v', None)):
        if _sc is not None:
            try:
                _sc.stop()
            except Exception:
                log.debug('%s: ignored error', '_sdrangel_save_layout', exc_info=True)

    # Gracefully quit SDRangel — it writes geometry to its conf on exit.
    sc = getattr(self, 'sdrangel_client', None)
    print(f"[sdrangel] save_layout: sdrangel_client={sc}", flush=True)
    if sc is not None:
        _terminate_sdrangel(sc.host, sc.rest_port)
    else:
        if _proc is not None:
            _terminate_sdrangel('localhost', 8091)
        else:
            print("[sdrangel] save_layout: no proc and no client — cannot quit SDRangel",
                  flush=True)

    import time as _time
    _time.sleep(0.5)  # brief pause to let SDRangel finish writing conf

    # Check conf file timestamp before copy.
    _conf = _ss._sdrangel_conf_live_path()
    print(f"[sdrangel] save_layout: conf={_conf}  exists={os.path.isfile(_conf or '')}",
          flush=True)
    if _conf:
        import time as _t
        print(f"[sdrangel] save_layout: conf mtime={_t.ctime(os.path.getmtime(_conf))}",
              flush=True)

    # Copy the now-flushed conf file.
    _save_sdrangel_layout()
    dst = str(_ws_skim_config_dir() / 'sdrangel_layout.conf')
    if os.path.isfile(dst):
        print(f"[sdrangel] Layout saved → {dst}", flush=True)
        _setlbl(self, "_sdrangel_layout_status_val", "Saved — SDRangel relaunching…")
    else:
        _setlbl(self, "_sdrangel_layout_status_val", "Save failed — check log")
        return

    # Recreate clients and let the drain loop relaunch SDRangel.
    self.sdrangel_client   = None
    self.sdrangel_client_v = None
    self._sdrangel_started = False
    from ..sources.control.sdrangel import _connect_sdrangel_client
    _connect_sdrangel_client(self)


def _sdrangel_configure_udp_sink(self):
    """Call configure_udp_sink on the active SDRangel client(s)."""
    sc   = getattr(self, 'sdrangel_client',   None)
    sc_v = getattr(self, 'sdrangel_client_v', None)
    if sc is None:
        print("[sdrangel] No client — cannot configure UDP Sink", flush=True)
        return
    try:
        sc.configure_udp_sink()
        print("[sdrangel] UDP Sink (H) configured", flush=True)
    except Exception as exc:
        print(f"[sdrangel] configure_udp_sink (H) error: {exc}", flush=True)
    if sc_v is not None:
        try:
            sc_v.configure_udp_sink()
            print("[sdrangel] UDP Sink (V) configured", flush=True)
        except Exception as exc:
            print(f"[sdrangel] configure_udp_sink (V) error: {exc}", flush=True)


def _sdrangel_setup_ssb_service(self):
    """Find/create SSBDemod + virtual audio devices for WSJT-X."""
    from ..sources.control.sdrangel import _sdrangel_ensure_ssb_service
    result = _sdrangel_ensure_ssb_service(self)
    parts = []
    if result.get('audio_h'):
        parts.append(f"H→'{result['audio_h']}'")
    if result.get('audio_v'):
        parts.append(f"V→'{result['audio_v']}'")
    msg = "SSB service: " + (", ".join(parts) if parts else "configured (no virtual audio)")
    _setlbl(self, '_sdrangel_ssb_status_val', msg)
    # Colour the status green if at least one sink was created.
    lbl = getattr(self, '_sdrangel_ssb_status_val', None)
    if lbl is not None:
        color = "#1a6b1a" if parts else "#8a3a00"
        lbl.setStyleSheet(f"QLabel {{ color: {color}; font-family: monospace; }}")


def _update_sdrangel_window(self, sig_str, noise_str, rate_str, drops_str):
    import time as _time
    sc   = getattr(self, 'sdrangel_client',   None)
    sc_v = getattr(self, 'sdrangel_client_v', None)
    is_dual = sc_v is not None and getattr(self, 'dual_pol', False)

    hw = sc.device_hw_type if sc is not None else "—"
    _setlbl(self, '_sdrangel_hw_type_val', hw)

    if hasattr(self, '_sdrangel_freq_val'):
        if sc is not None:
            self._sdrangel_freq_val.setText(f"{sc.center_freq_mhz_actual:.6f} MHz")
        else:
            self._sdrangel_freq_val.setText("—")

    _setlbl(self, '_sdrangel_dualpol_val',
            "Yes (H+V)" if is_dual else ("Yes (V offline)" if sc_v is not None else "No"))

    # Use source-level drop count rather than the generic pipeline drop counter.
    _drop_str = f"{sc.drop_count}" if sc is not None else "—"
    _set_stream_vals(self, "_sdrangel", rate_str, sig_str, noise_str, _drop_str)
    _set_queue_label(self, '_sdrangel_queue_val', sc.sample_queue if sc is not None else None)

    now = _time.monotonic()
    cur_count  = getattr(sc, 'recv_count', 0) if sc is not None else 0
    prev_count = getattr(self, '_sdrangel_prev_recv_count', cur_count)
    prev_time  = getattr(self, '_sdrangel_prev_recv_time',  now)
    dt = now - prev_time
    if dt >= 0.5:
        pps = (cur_count - prev_count) / dt if dt > 0 else 0.0
        self._sdrangel_prev_recv_count = cur_count
        self._sdrangel_prev_recv_time  = now
        _setlbl(self, '_sdrangel_pkt_rate_val',
                f"{pps:.0f} pkt/s" if pps > 0 else ("— pkt/s" if sc is not None else "—"))
    elif not hasattr(self, '_sdrangel_prev_recv_count'):
        self._sdrangel_prev_recv_count = cur_count
        self._sdrangel_prev_recv_time  = now
        _setlbl(self, '_sdrangel_pkt_rate_val', "—")

    # RF 0 (H) signal levels — use the shared IQ magnitude buffer.
    _ndb = _noise_floor_db(self)
    _peak_raw_db   = _compute_peak_db(self, '_td_mag_buf_raw')
    _peak_clean_db = _compute_peak_db(self, '_td_mag_buf')
    _peak_raw_str, _pr_color = _compute_peak_dbfs(self, '_td_mag_buf_raw')
    _peak_clean_str, _pc_color = _compute_peak_dbfs(self, '_td_mag_buf')
    _, noise_str_h = _compute_dbfs(self)
    _setlbl(self, '_sdrangel_noise_dbfs_h_val', noise_str_h)
    lbl = getattr(self, '_sdrangel_peak_raw_h_val', None)
    if lbl is not None:
        lbl.setText(_peak_raw_str); lbl.setStyleSheet(
            f"QLabel {{ color: {_pr_color}; font-family: monospace; }}")
    lbl = getattr(self, '_sdrangel_peak_clean_h_val', None)
    if lbl is not None:
        lbl.setText(_peak_clean_str); lbl.setStyleSheet(
            f"QLabel {{ color: {_pc_color}; font-family: monospace; }}")
    bar = getattr(self, '_sdrangel_blanker_bar', None)
    if bar is not None:
        bar.update_values(_ndb, _peak_clean_db, _peak_raw_db)

    # RF 1 (V) signal levels — show group when dual-pol active.
    rf1_grp = getattr(self, '_sdrangel_rf1_grp', None)
    if rf1_grp is not None:
        if is_dual and rf1_grp.isHidden():
            rf1_grp.show()
        elif not is_dual and not rf1_grp.isHidden():
            rf1_grp.hide()
    if is_dual:
        _peak_raw_v_db   = _compute_peak_db(self, '_td_mag_buf_raw_v')
        _peak_clean_v_db = _compute_peak_db(self, '_td_mag_buf_v')
        _peak_raw_v_str, _prv_color = _compute_peak_dbfs(self, '_td_mag_buf_raw_v')
        _peak_clean_v_str, _pcv_color = _compute_peak_dbfs(self, '_td_mag_buf_v')
        _ndb_v = _noise_floor_db(self, channel='v')
        _, noise_str_v = _compute_dbfs(self, channel='v')
        _setlbl(self, '_sdrangel_noise_dbfs_v_val', noise_str_v)
        lbl = getattr(self, '_sdrangel_peak_raw_v_val', None)
        if lbl is not None:
            lbl.setText(_peak_raw_v_str); lbl.setStyleSheet(
                f"QLabel {{ color: {_prv_color}; font-family: monospace; }}")
        lbl = getattr(self, '_sdrangel_peak_clean_v_val', None)
        if lbl is not None:
            lbl.setText(_peak_clean_v_str); lbl.setStyleSheet(
                f"QLabel {{ color: {_pcv_color}; font-family: monospace; }}")
        bar_v = getattr(self, '_sdrangel_blanker_bar_v', None)
        if bar_v is not None:
            bar_v.update_values(_ndb_v, _peak_clean_v_db, _peak_raw_v_db)


# ── USRP live control handlers ────────────────────────────────────────────────

def on_usrp_gain_changed(self, value):
    from .visualizer import _SETTINGS
    from ..processing  import reset_detection_baseline
    self._usrp_gain_db = float(value)
    if hasattr(self, '_usrp_gain_label'):
        self._usrp_gain_label.setText(f"{value:.0f} dB")
    _SETTINGS.setValue('usrp_gain_db', float(value))
    uc = getattr(self, 'usrp_client', None)
    if uc is not None and getattr(uc, '_usrp', None) is not None:
        try:
            uc._usrp.set_rx_gain(float(value), 0)
        except Exception:
            log.warning('failed to set USRP RX gain on channel 0', exc_info=True)
    # A gain change shifts every channel's power; the percentile baseline
    # lags ~7 s and would false-trigger the sustained-signal lockout.
    reset_detection_baseline(self)


def on_usrp_antenna_changed(self, text):
    from .visualizer import _SETTINGS
    from ..processing  import reset_detection_baseline
    _SETTINGS.setValue('usrp_antenna', text)
    uc = getattr(self, 'usrp_client', None)
    if uc is not None and getattr(uc, '_usrp', None) is not None:
        try:
            uc._usrp.set_rx_antenna(text, 0)
            uc.antenna = text
        except Exception:
            log.warning('failed to set USRP RX antenna on channel 0', exc_info=True)
    reset_detection_baseline(self)


def on_usrp_antenna_ch1_changed(self, text):
    from .visualizer import _SETTINGS
    from ..processing  import reset_detection_baseline
    _SETTINGS.setValue('usrp_antenna_ch1', text)
    uc = getattr(self, 'usrp_client', None)
    if uc is not None and getattr(uc, '_usrp', None) is not None and getattr(uc, 'dual_channel', False):
        try:
            uc._usrp.set_rx_antenna(text, 1)
        except Exception:
            log.warning('failed to set USRP RX antenna on channel 1', exc_info=True)
    reset_detection_baseline(self)


def on_usrp_gain_ch1_changed(self, value):
    from .visualizer import _SETTINGS
    from ..processing  import reset_detection_baseline
    self._usrp_gain_db_ch1 = float(value)
    if hasattr(self, '_usrp_gain_label_ch1'):
        self._usrp_gain_label_ch1.setText(f"{value:.0f} dB")
    _SETTINGS.setValue('usrp_gain_db_ch1', float(value))
    uc = getattr(self, 'usrp_client', None)
    if uc is not None and getattr(uc, '_usrp', None) is not None and getattr(uc, 'dual_channel', False):
        try:
            uc._usrp.set_rx_gain(float(value), 1)
        except Exception:
            log.warning('failed to set USRP RX gain on channel 1', exc_info=True)
    reset_detection_baseline(self)


# ── Auto show/hide radio windows on source change ─────────────────────────────


# ── Window: KiwiSDR ──────────────────────────────────────────────────────────

def setup_kiwi_window(self, view_action):
    """Build the KiwiSDR source window: host, port, and per-slot enable/tune."""
    from .ui import _PanelWindow
    from ..sources.control.kiwi import _load_kiwi_plan
    from ..sources.kiwi_slots import PRESET_LABELS, MAX_SLOTS, MIN_FREQ_MHZ, MAX_FREQ_MHZ

    win = _PanelWindow("WS Skim — KiwiSDR", view_action, self, 'kiwi_geometry')
    win.setMinimumSize(620, 520)
    layout = QtWidgets.QVBoxLayout(win)
    layout.setContentsMargins(8, 8, 8, 8)
    layout.setSpacing(6)
    self._kiwi_win = win
    plan = _load_kiwi_plan(self)
    self._kiwi_plan = plan

    help_lbl = QtWidgets.QLabel(
        "WS Skim talks to the KiwiSDR over the network and asks for IQ from "
        "each slot you enable.  It does not use the KiwiSDR web page.  Each "
        "slot is about 12 kHz wide and can be tuned anywhere from 0 to 30 MHz.  "
        "\u201cCentred\u201d bands put the middle of that 12 kHz between the FT8 "
        "and FT4 sub-bands where both fit (80, 30, 20, 17 and 12 m), and on FT8 "
        "where they are too far apart (40, 15 and 10 m).  Type a centre "
        "frequency, or drag the band left or right in Band Activity: the two "
        "stay in step.  All enabled slots decode at once, but the Kiwi has only "
        "so many channels and other users share them, so WS Skim only lets you "
        "turn on as many slots as are free.  Click-to-work still uses your "
        "transceiver, not these slots.")
    help_lbl.setWordWrap(True)
    help_lbl.setStyleSheet("QLabel { color: #444444; }")
    layout.addWidget(help_lbl)

    conn_grp, conn_form = _form_group("Settings")
    self._kiwi_host_edit = QtWidgets.QLineEdit(plan.host)
    self._kiwi_host_edit.setToolTip("KiwiSDR address, for example kiwisdr.local or 192.168.1.198")
    self._kiwi_host_edit.editingFinished.connect(lambda: _apply_kiwi_settings(self))
    conn_form.addRow("Host:", self._kiwi_host_edit)
    self._kiwi_port_spin = QtWidgets.QSpinBox()
    self._kiwi_port_spin.setRange(1, 65535)
    self._kiwi_port_spin.setValue(plan.port)
    self._kiwi_port_spin.setToolTip("KiwiSDR web port (8073 unless you changed it)")
    self._kiwi_port_spin.editingFinished.connect(lambda: _apply_kiwi_settings(self))
    conn_form.addRow("Port:", self._kiwi_port_spin)
    self._kiwi_pass_edit = QtWidgets.QLineEdit(plan.password)
    self._kiwi_pass_edit.setEchoMode(QtWidgets.QLineEdit.Password)
    self._kiwi_pass_edit.setToolTip("User password, if this Kiwi requires one.  Leave blank if it does not.")
    self._kiwi_pass_edit.editingFinished.connect(lambda: _apply_kiwi_settings(self))
    conn_form.addRow("Password:", self._kiwi_pass_edit)
    self._kiwi_tlimit_edit = QtWidgets.QLineEdit(plan.tlimit_password)
    self._kiwi_tlimit_edit.setEchoMode(QtWidgets.QLineEdit.Password)
    self._kiwi_tlimit_edit.setToolTip(
        "Time-limit password, if this Kiwi cuts off visitors after a number of minutes.  "
        "A Kiwi on your own network usually does not need one.")
    self._kiwi_tlimit_edit.editingFinished.connect(lambda: _apply_kiwi_settings(self))
    conn_form.addRow("Time-limit password:", self._kiwi_tlimit_edit)
    from ..sources.kiwi_source import DEFAULT_MAN_GAIN, MAN_GAIN_MAX, MAN_GAIN_MIN
    self._kiwi_agc_cb = QtWidgets.QCheckBox("On")
    self._kiwi_agc_cb.setChecked(bool(plan.agc))
    self._kiwi_agc_cb.setToolTip(
        "Leave this off so the band noise stays at a steady level when strong "
        "FT8 or FT4 signals appear in the slot.  Every slot then uses the same "
        "fixed gain, set below.  Tick it only if you want the Kiwi to turn the "
        "gain down around strong signals, which also drops the noise floor.")
    self._kiwi_agc_cb.toggled.connect(lambda _on: _on_kiwi_agc(self))
    conn_form.addRow("AGC:", self._kiwi_agc_cb)
    self._kiwi_gain_spin = QtWidgets.QSpinBox()
    self._kiwi_gain_spin.setRange(MAN_GAIN_MIN, MAN_GAIN_MAX)
    self._kiwi_gain_spin.setSuffix(" dB")
    self._kiwi_gain_spin.setValue(int(plan.man_gain))
    self._kiwi_gain_spin.setEnabled(not bool(plan.agc))
    self._kiwi_gain_spin.setToolTip(
        "Fixed gain for every slot, in dB, used when AGC is off.  "
        "%d dB is the Kiwi's usual manual setting.  Raise it if the "
        "waterfall is too quiet, lower it if strong signals clip."
        % DEFAULT_MAN_GAIN)
    self._kiwi_gain_spin.editingFinished.connect(lambda: _on_kiwi_agc(self))
    conn_form.addRow("Manual gain:", self._kiwi_gain_spin)
    layout.addWidget(conn_grp)

    slots_grp = QtWidgets.QGroupBox("Receive channels")
    grid = QtWidgets.QGridLayout(slots_grp)
    grid.setContentsMargins(8, 8, 8, 8)
    grid.setHorizontalSpacing(8)
    grid.setVerticalSpacing(4)
    for col, title in enumerate(("Ch", "On", "Band", "Centre (MHz)", "Status")):
        hdr = QtWidgets.QLabel(title)
        hdr.setStyleSheet("QLabel { color: #444444; }")
        grid.addWidget(hdr, 0, col)
    self._kiwi_slot_rows = []
    for i in range(MAX_SLOTS):
        slot = plan.slots[i]
        chan = QtWidgets.QLabel("\u2014")
        chan.setAlignment(QtCore.Qt.AlignCenter)
        chan.setToolTip("The Kiwi's receive channel number (0 to 7).")
        chan.setStyleSheet("QLabel { color: #444444; }")
        enable = QtWidgets.QCheckBox()
        enable.setChecked(slot.enabled)
        enable.setToolTip("Use this KiwiSDR receive channel.  Each enabled slot "
                          "holds one of the Kiwi's channels, shared with every "
                          "other user, including the Kiwi's own web page.")
        enable.toggled.connect(lambda _checked, idx=i: _on_kiwi_slot_enable(self, idx))
        preset = QtWidgets.QComboBox()
        preset.addItems(list(PRESET_LABELS))
        preset.setCurrentText(slot.preset_label())
        preset.setToolTip("\u201cCentred\u201d puts the band's FT8 (and FT4, where it fits "
                          "in 12 kHz) sub-bands in the middle of the slot.  The other "
                          "entries tune exactly to a standard FT8 or FT4 dial.  Custom "
                          "means a frequency you typed or dragged.")
        preset.currentTextChanged.connect(lambda label, idx=i: _on_kiwi_slot_preset(self, idx, label))
        freq = QtWidgets.QDoubleSpinBox()
        freq.setDecimals(6)
        freq.setRange(MIN_FREQ_MHZ, MAX_FREQ_MHZ)
        freq.setSingleStep(0.001)
        freq.setValue(slot.freq_mhz)
        freq.setToolTip("The frequency in the middle of the slot's 12 kHz, in megahertz.  "
                        "A stock Kiwi covers 0 to 30 MHz.  Dragging the waterfall in "
                        "Band Activity changes this too.")
        freq.editingFinished.connect(lambda idx=i: _on_kiwi_slot_freq(self, idx))
        status = QtWidgets.QLabel("Off")
        status.setWordWrap(True)
        status.setMinimumWidth(200)
        grid.addWidget(chan, i + 1, 0)
        grid.addWidget(enable, i + 1, 1)
        grid.addWidget(preset, i + 1, 2)
        grid.addWidget(freq, i + 1, 3)
        grid.addWidget(status, i + 1, 4)
        self._kiwi_slot_rows.append({
            "chan": chan, "enable": enable, "preset": preset, "freq": freq,
            "status": status,
        })

    layout.addWidget(slots_grp)
    self._kiwi_status_val = QtWidgets.QLabel("")
    self._kiwi_status_val.setWordWrap(True)
    self._kiwi_status_val.setStyleSheet("QLabel { color: #444444; }")
    layout.addWidget(self._kiwi_status_val)
    layout.addStretch()
    _sync_kiwi_slot_rows(self)


def _kiwi_slot_index_for_row(self, index: int) -> int | None:
    """The plan slot behind a window row, or None if the row is not ours to change."""
    plan = getattr(self, "_kiwi_plan", None)
    if plan is None or index < 0:
        return None
    rows = plan.channel_rows()
    if index >= len(rows) or rows[index].kind == "other":
        return None
    return rows[index].slot_index


def _on_kiwi_slot_enable(self, index: int) -> None:
    from ..sources.control.kiwi import _save_kiwi_plan, _reconcile_kiwi_slots
    plan = getattr(self, "_kiwi_plan", None)
    rows = getattr(self, "_kiwi_slot_rows", None)
    if plan is None or not rows:
        return
    slot_index = _kiwi_slot_index_for_row(self, index)
    if slot_index is None:
        rows[index]["enable"].blockSignals(True)
        rows[index]["enable"].setChecked(False)
        rows[index]["enable"].blockSignals(False)
        _sync_kiwi_slot_rows(self)
        return
    wanted = rows[index]["enable"].isChecked()
    if not plan.set_enabled(slot_index, wanted):
        # Refused: the Kiwi has no free channel.  The row's status says why.
        rows[index]["enable"].blockSignals(True)
        rows[index]["enable"].setChecked(False)
        rows[index]["enable"].blockSignals(False)
    _save_kiwi_plan(self, plan)
    if getattr(self, "source_mode", "") == "kiwi":
        _reconcile_kiwi_slots(self)
    _sync_kiwi_slot_rows(self)


def _on_kiwi_slot_preset(self, index: int, label: str) -> None:
    from ..sources.kiwi_slots import CUSTOM_LABEL
    from ..sources.control.kiwi import _save_kiwi_plan, _reconcile_kiwi_slots
    plan = getattr(self, "_kiwi_plan", None)
    rows = getattr(self, "_kiwi_slot_rows", None)
    slot_index = _kiwi_slot_index_for_row(self, index)
    if plan is None or not rows or slot_index is None or label == CUSTOM_LABEL:
        return
    plan.set_preset(slot_index, label)
    row = rows[index]
    row["freq"].blockSignals(True)
    row["freq"].setValue(plan.slots[slot_index].freq_mhz)
    row["freq"].blockSignals(False)
    _save_kiwi_plan(self, plan)
    if getattr(self, "source_mode", "") == "kiwi":
        _reconcile_kiwi_slots(self)
    _sync_kiwi_slot_rows(self)


def _on_kiwi_slot_freq(self, index: int) -> None:
    from ..sources.control.kiwi import _save_kiwi_plan, _reconcile_kiwi_slots
    plan = getattr(self, "_kiwi_plan", None)
    rows = getattr(self, "_kiwi_slot_rows", None)
    slot_index = _kiwi_slot_index_for_row(self, index)
    if plan is None or not rows or slot_index is None:
        return
    value = rows[index]["freq"].value()
    ok = plan.set_freq_mhz(slot_index, value)
    if not ok:
        rows[index]["freq"].blockSignals(True)
        rows[index]["freq"].setValue(plan.slots[slot_index].freq_mhz)
        rows[index]["freq"].blockSignals(False)
    else:
        rows[index]["preset"].blockSignals(True)
        rows[index]["preset"].setCurrentText(plan.slots[slot_index].preset_label())
        rows[index]["preset"].blockSignals(False)
    _save_kiwi_plan(self, plan)
    if ok and getattr(self, "source_mode", "") == "kiwi":
        _reconcile_kiwi_slots(self)
    _sync_kiwi_slot_rows(self)


def retune_kiwi_slot(self, index: int, freq_mhz: float) -> bool:
    """Move slot ``index`` to a new centre (Band Activity drag).  The Kiwi
    window's frequency box follows, and the Kiwi channel is retuned."""
    from ..sources.control.kiwi import _save_kiwi_plan, _reconcile_kiwi_slots
    plan = getattr(self, "_kiwi_plan", None)
    if plan is None:
        return False
    freq = round(float(freq_mhz), 4)             # 100 Hz steps
    if abs(freq - plan.slots[index].freq_mhz) < 1e-9:
        return True
    if not plan.set_freq_mhz(index, freq):
        return False
    _save_kiwi_plan(self, plan)
    if getattr(self, "source_mode", "") == "kiwi":
        _reconcile_kiwi_slots(self)
    _sync_kiwi_slot_rows(self)
    return True


def _on_kiwi_agc(self) -> None:
    """Save the AGC checkbox and manual gain, and apply them to live slots."""
    from ..sources.control.kiwi import _save_kiwi_plan, _apply_kiwi_agc
    from ..sources.kiwi_source import clamp_man_gain
    plan = getattr(self, "_kiwi_plan", None)
    if plan is None:
        return
    plan.agc = bool(self._kiwi_agc_cb.isChecked())
    plan.man_gain = clamp_man_gain(self._kiwi_gain_spin.value())
    self._kiwi_gain_spin.setEnabled(not plan.agc)
    _save_kiwi_plan(self, plan)
    _apply_kiwi_agc(self)


def _apply_kiwi_settings(self) -> None:
    from ..sources.control.kiwi import _load_kiwi_plan, _save_kiwi_plan, _reconcile_kiwi_slots, _stop_kiwi_source

    plan = getattr(self, "_kiwi_plan", None) or _load_kiwi_plan(self)
    self._kiwi_plan = plan
    plan.host = self._kiwi_host_edit.text().strip() or plan.host
    plan.port = int(self._kiwi_port_spin.value())
    plan.password = self._kiwi_pass_edit.text()
    plan.tlimit_password = self._kiwi_tlimit_edit.text()
    _save_kiwi_plan(self, plan)
    if getattr(self, "source_mode", "") == "kiwi":
        # Host or password changes need a fresh connection.
        _stop_kiwi_source(self)
        _reconcile_kiwi_slots(self)
    _sync_kiwi_slot_rows(self)


def _sync_kiwi_slot_rows(self) -> None:
    """Refresh slot-row widgets from the plan, without looping signals."""
    plan = getattr(self, "_kiwi_plan", None)
    rows = getattr(self, "_kiwi_slot_rows", None)
    if plan is None or not rows:
        return
    agc_cb = getattr(self, "_kiwi_agc_cb", None)
    gain = getattr(self, "_kiwi_gain_spin", None)
    if agc_cb is not None and agc_cb.isChecked() != bool(plan.agc):
        agc_cb.blockSignals(True)
        agc_cb.setChecked(bool(plan.agc))
        agc_cb.blockSignals(False)
    if gain is not None:
        if gain.value() != int(plan.man_gain) and not gain.hasFocus():
            gain.blockSignals(True)
            gain.setValue(int(plan.man_gain))
            gain.blockSignals(False)
        gain.setEnabled(not bool(plan.agc))
    views = plan.channel_rows()
    for i, row in enumerate(rows):
        visible = i < len(views)
        for w in row.values():
            w.setVisible(visible)
        if not visible:
            continue
        view = views[i]
        chan = row.get("chan")
        if chan is not None:
            chan.setText(view.channel_label())
            if view.channel is None:
                chan.setToolTip(
                    "The Kiwi assigns a channel number when the slot connects.  "
                    "It is shown once the users list has been read.")
            else:
                chan.setToolTip(
                    "Kiwi receive channel %d (channels are numbered 0 to %d)."
                    % (view.channel, plan.users_max - 1))
        if view.kind == "other":
            row["enable"].blockSignals(True)
            row["enable"].setChecked(False)
            row["enable"].blockSignals(False)
            row["enable"].setEnabled(False)
            row["enable"].setToolTip(
                "This channel is in use by another user, including the Kiwi's "
                "own web page.  " + plan.load_text())
            row["preset"].setVisible(False)
            row["freq"].setVisible(False)
            row["status"].setText(view.other_status())
            row["status"].setStyleSheet("QLabel { color: #8b1a1a; }")
            continue
        row["preset"].setVisible(True)
        row["freq"].setVisible(True)
        slot = plan.slots[view.slot_index] if view.slot_index is not None else None
        enabled = bool(slot and slot.enabled)
        if row["enable"].isChecked() != enabled:
            row["enable"].blockSignals(True)
            row["enable"].setChecked(enabled)
            row["enable"].blockSignals(False)
        can_turn_on = enabled or view.kind == "free" or plan.free_slots() > 0
        row["enable"].setEnabled(can_turn_on and view.slot_index is not None)
        if enabled:
            row["enable"].setToolTip("Use this KiwiSDR receive channel.  Untick to free it.")
        elif not can_turn_on:
            row["enable"].setToolTip(
                "The Kiwi has no free channel.  " + plan.load_text()
                + "  Untick another slot, or close a browser tab using the Kiwi.")
        else:
            row["enable"].setToolTip(
                "Use this KiwiSDR receive channel.  " + plan.load_text())
        if slot is not None:
            label = slot.preset_label()
            if row["preset"].currentText() != label:
                row["preset"].blockSignals(True)
                row["preset"].setCurrentText(label)
                row["preset"].blockSignals(False)
            if not row["freq"].hasFocus() and abs(row["freq"].value() - slot.freq_mhz) > 1e-9:
                row["freq"].blockSignals(True)
                row["freq"].setValue(slot.freq_mhz)
                row["freq"].blockSignals(False)
            text_status = slot.message or (
                "Receiving" if slot.status == "receiving" else
                "Connecting" if slot.status == "connecting" else
                "Free" if view.kind == "free" else
                "Off" if slot.status == "off" else slot.status
            )
            row["status"].setText(text_status)
            if slot.status == "error" or slot.message:
                row["status"].setStyleSheet("QLabel { color: #8b1a1a; }")
            elif slot.status == "receiving":
                row["status"].setStyleSheet("QLabel { color: #1a6b1a; }")
            else:
                row["status"].setStyleSheet("QLabel { color: #444444; }")
        else:
            row["enable"].setEnabled(False)
            row["status"].setText("Free")
            row["status"].setStyleSheet("QLabel { color: #444444; }")


def _update_kiwi_window(self) -> None:
    from ..sources.control.kiwi import _refresh_kiwi_slot_status, _kiwi_poll_if_due
    _kiwi_poll_if_due(self)
    _refresh_kiwi_slot_status(self)
    _sync_kiwi_slot_rows(self)
    plan = getattr(self, "_kiwi_plan", None)
    if plan is None:
        return
    enabled = len(plan.enabled_indices())
    self._kiwi_status_val.setText(f"{plan.load_text()}  {enabled} enabled in WS Skim.")
    self._kiwi_status_val.setToolTip(
        "Counts come from the Kiwi's own status page, so they include browser "
        "tabs and other programs using it as well as WS Skim.")


_RADIO_WINDOWS = ('_flex_win', '_usrp_win', '_airspy_win', '_rtlsdr_win', '_sdrangel_win',
                  '_sdrconnect_win', '_kiwi_win')
_SOURCE_WINDOW  = {
    'radio':    '_flex_win',
    'usrp':     '_usrp_win',
    'airspy':   '_airspy_win',
    'rtlsdr':   '_rtlsdr_win',
    'sdrangel': '_sdrangel_win',
    'sdrconnect': '_sdrconnect_win',
    'kiwi':     '_kiwi_win',
}


def show_source_window(self, source_mode):
    """Show the window for *source_mode*, hide all other radio windows."""
    target_attr = _SOURCE_WINDOW.get(source_mode)
    for attr in _RADIO_WINDOWS:
        win = getattr(self, attr, None)
        if win is None:
            continue
        if attr == target_attr:
            win.show()
            win.raise_()
        else:
            if win.isVisible():
                win._save_geometry()
                win.hide()
            # Keep the View menu action in sync
            va = getattr(win, '_view_action', None)
            if va is not None:
                va.setChecked(False)
    if target_attr is not None:
        win = getattr(self, target_attr, None)
        if win is not None:
            va = getattr(win, '_view_action', None)
            if va is not None:
                va.setChecked(True)


# ── Display update ────────────────────────────────────────────────────────────

def update_source_windows(self):
    """Update all visible source windows. Called from update_displays at 10 Hz."""
    sig_str, noise_str = _compute_dbfs(self, channel='h')
    rate_str  = f"{self.sample_rate / 1000:.0f} kHz"
    drops_str = "—"   # per-source drop tracking not yet implemented for SDR sources

    # IQ / Noise Blanker (always)
    iq_nb_win = getattr(self, '_iq_nb_win', None)
    if iq_nb_win is not None and iq_nb_win.isVisible():
        _update_iq_nb_window(self)

    # Reporting (always — stats update even when window hidden)
    from .reporting_window import update_reporting_window
    update_reporting_window(self)
    from .map65_window import update_map65_window
    update_map65_window(self)

    # Radio windows — only update if visible
    if getattr(self, '_flex_win',   None) is not None and self._flex_win.isVisible():
        _update_flex_window(self, sig_str, noise_str, rate_str, drops_str)
    if getattr(self, '_usrp_win',   None) is not None and self._usrp_win.isVisible():
        _update_usrp_window(self, sig_str, noise_str, rate_str, drops_str)
    if getattr(self, '_airspy_win', None) is not None and self._airspy_win.isVisible():
        _update_airspy_window(self, sig_str, noise_str, rate_str, drops_str)
    if getattr(self, '_rtlsdr_win',    None) is not None and self._rtlsdr_win.isVisible():
        _update_rtlsdr_window(self, sig_str, noise_str, rate_str, drops_str)
    if getattr(self, '_sdrangel_win', None) is not None and self._sdrangel_win.isVisible():
        _update_sdrangel_window(self, sig_str, noise_str, rate_str, drops_str)
    if getattr(self, '_sdrconnect_win', None) is not None and self._sdrconnect_win.isVisible():
        _update_sdrconnect_window(self, sig_str, noise_str, rate_str, drops_str)
    if getattr(self, '_kiwi_win', None) is not None and self._kiwi_win.isVisible():
        _update_kiwi_window(self)
    _sdrconnect_status_bar(self)


def _sdrconnect_status_bar(self):
    """Put the SDRconnect problem in the status bar once each time it changes."""
    sc = getattr(self, 'sdrconnect_client', None)
    if getattr(self, 'source_mode', None) != 'sdrconnect' or sc is None:
        self._sdrc_last_status = None
        return
    key = (sc.status, sc.status_text)
    if key == getattr(self, '_sdrc_last_status', None):
        return
    self._sdrc_last_status = key
    if sc.status in ('unreachable', 'out_of_span', 'error', 'launching'):
        try:
            self.statusBar().showMessage(sc.status_text, 15000)
        except Exception:
            log.debug('%s: ignored error', '_sdrconnect_status_bar', exc_info=True)


def _update_iq_nb_window(self):
    from ..processing import NB_FFT_SIZE

    _dual = getattr(self, 'dual_pol', False)

    # Show/hide V plots based on dual_pol
    td_v   = getattr(self, 'td_plot_v',      None)
    nb_v   = getattr(self, 'nb_spec_plot_v', None)
    if td_v is not None:
        if _dual and not td_v.isVisible():
            td_v.show()
        elif not _dual and td_v.isVisible():
            td_v.hide()
    if nb_v is not None:
        if _dual and not nb_v.isVisible():
            nb_v.show()
        elif not _dual and nb_v.isVisible():
            nb_v.hide()
    # K V slider row follows the same dual-pol rule as the V plots above.
    kv_row = getattr(self, '_nb_factor_v_row', None)
    if kv_row is not None:
        if _dual and kv_row.isHidden():
            kv_row.show()
        elif not _dual and not kv_row.isHidden():
            kv_row.hide()

    # IQ magnitude plot — update at 5 Hz (every other 10 Hz tick)
    if hasattr(self, 'td_curve') and self._noise_floor_ctr % 2 == 0:
        span_ms = float(getattr(self, 'td_span_ms', 200.0))
        x_axis  = None

        def _td_display(buf, pos):
            n = len(buf)
            if pos == 0:
                full = buf
            else:
                full = np.empty(n, dtype=np.float32)
                full[:n - pos] = buf[pos:]
                full[n - pos:] = buf[:pos]
            span_n = min(int(span_ms * self.sample_rate / 1000.0), n)
            return full[-span_n:], span_n

        display, span_n = _td_display(self._td_mag_buf, self._td_mag_pos)
        x_axis = np.linspace(0.0, span_ms, span_n, endpoint=False)
        self.td_plot.setXRange(0.0, span_ms, padding=0)
        if hasattr(self, 'td_curve_raw'):
            raw_display, _ = _td_display(self._td_mag_buf_raw, self._td_mag_pos_raw)
            self.td_curve_raw.setData(x_axis, raw_display)
        self.td_curve.setData(x_axis, display)

        nb_floor_h = getattr(self, '_nb_floor', None)
        if nb_floor_h is not None:
            nb_k_h = float(getattr(self, 'nb_factor', 6))
            self.td_thresh_line.setValue(nb_k_h * float(nb_floor_h))
        if _dual and hasattr(self, 'td_thresh_line_v'):
            nb_floor_v = getattr(self, '_nb_floor_v', None) or nb_floor_h
            if nb_floor_v is not None:
                nb_k_v = float(getattr(self, 'nb_factor_v',
                                       getattr(self, 'nb_factor', 6)))
                self.td_thresh_line_v.setValue(nb_k_v * float(nb_floor_v))

        if _dual and hasattr(self, 'td_curve_v'):
            display_v, span_n_v = _td_display(self._td_mag_buf_v, self._td_mag_pos_v)
            if x_axis is None or len(x_axis) != span_n_v:
                x_axis_v = np.linspace(0.0, span_ms, span_n_v, endpoint=False)
            else:
                x_axis_v = x_axis
            self.td_plot_v.setXRange(0.0, span_ms, padding=0)
            if hasattr(self, 'td_curve_raw_v'):
                raw_display_v, _ = _td_display(self._td_mag_buf_raw_v, self._td_mag_pos_raw_v)
                self.td_curve_raw_v.setData(x_axis_v, raw_display_v)
            self.td_curve_v.setData(x_axis_v, display_v)

        _td_ruler = getattr(self, 'td_ruler', None)
        if _td_ruler is not None:
            _td_ruler.setXRange(0.0, span_ms, padding=0)

    # Blanker spectrum — floor, current block, threshold curves.
    # Gate to 2 Hz: the floor and threshold are slowly-adapting averages that
    # do not benefit from more frequent redraws, and these three paint() calls
    # showed up as 32% of wall time in the profiler during noise pulse events.
    if hasattr(self, 'nb_floor_curve') and self._noise_floor_ctr % 5 == 0:
        nb_k  = float(getattr(self, 'nb_factor', 6.0))
        ref   = 10.0 * np.log10(NB_FFT_SIZE)   # 10*log10(N): normalises per-bin power to dBFS
        _freqs = np.fft.fftshift(np.fft.fftfreq(NB_FFT_SIZE, 1.0 / 48000)) / 1000.0

        def _update_nb_curves(spec_avg, last_P, last_blanked_P,
                              floor_c, blanked_c, block_c, thresh_c):
            if spec_avg is not None:
                floor_db = np.fft.fftshift(
                    10.0 * np.log10(np.maximum(spec_avg, 1e-30)) - ref
                ).astype(np.float32)
                floor_c.setData(_freqs, floor_db)
                thresh_c.setData(_freqs, floor_db + 20.0 * np.log10(max(nb_k, 1.0)))
            if last_P is not None:
                block_db = np.fft.fftshift(
                    10.0 * np.log10(np.maximum(last_P, 1e-30)) - ref
                ).astype(np.float32)
                block_c.setData(_freqs, block_db)
            if last_blanked_P is not None:
                blanked_db = np.fft.fftshift(
                    10.0 * np.log10(np.maximum(last_blanked_P, 1e-30)) - ref
                ).astype(np.float32)
                blanked_c.setData(_freqs, blanked_db)

        _update_nb_curves(
            getattr(self, '_nb_spec_avg', None), getattr(self, '_nb_last_P', None),
            getattr(self, '_nb_last_blanked_P', None),
            self.nb_floor_curve, self.nb_blanked_curve,
            self.nb_block_curve, self.nb_thresh_curve,
        )
        if _dual and hasattr(self, 'nb_floor_curve_v'):
            _update_nb_curves(
                getattr(self, '_nb_spec_avg_v', None), getattr(self, '_nb_last_P_v', None),
                getattr(self, '_nb_last_blanked_P_v', None),
                self.nb_floor_curve_v, self.nb_blanked_curve_v,
                self.nb_block_curve_v, self.nb_thresh_curve_v,
            )

    # Status row.  Decay the blanker counters when they grow past ~5 s of
    # samples so the displayed "% blanked" reflects recent behaviour
    # (responds quickly to K/gain changes) instead of the session-wide
    # average.  Halving both total and blanked preserves the ratio but
    # caps the effective window — new samples then weigh ~equally with
    # past ~5 s worth, so tweaks become visible within a second or two.
    if hasattr(self, '_nb_count_val'):
        _rate = float(getattr(self, 'sample_rate', 48000)) or 48000.0
        _window_n = int(5.0 * _rate) * (2 if getattr(self, 'dual_pol', False) else 1)
        if getattr(self, '_nb_total_count', 0) > _window_n:
            self._nb_total_count   //= 2
            self._nb_blanked_count //= 2
        _nb_t = getattr(self, '_nb_total_count', 0)
        _nb_b = getattr(self, '_nb_blanked_count', 0)
        _nb_pct = (100.0 * _nb_b / _nb_t) if _nb_t > 0 else 0.0
        self._nb_count_val.setText(f"{_nb_pct:.2f}%")

    if hasattr(self, '_nb_hot_val'):
        hot = getattr(self, '_nb_last_hot', 0)
        self._nb_hot_val.setText(f"{hot}/{NB_FFT_SIZE}")


def _update_flex_window(self, sig_str, noise_str, rate_str, drops_str):
    rc   = getattr(self, 'radio_client', None)
    tcp  = rc._tcp       if rc else None
    dax  = rc._dax_setup if rc else None
    vita = rc._vita      if rc else None

    # Status
    if rc is None:
        _err = getattr(self, '_flex_last_error', '')
        status, color = (_err, "#b71c1c") if _err else ("Idle", "#555555")
    elif getattr(rc, 'owned_error', None):
        status, color = rc.owned_error, "#b71c1c"
    elif tcp is None:
        status, color = "Discovering...", "#c76000"
    elif not getattr(tcp, '_running', False):
        status, color = "TCP disconnected", "#b71c1c"
    elif vita is None:
        status, color = "Configuring DAXIQ...", "#c76000"
    elif getattr(vita, '_running', False):
        if getattr(rc, 'transmitting', False):
            status, color = "Transmitting", "#cc4400"
        else:
            status, color = "Receiving", "#1a6b1a"
    else:
        status, color = "VITA stopped", "#b71c1c"
    lbl = getattr(self, '_flex_status_val', None)
    if lbl is not None:
        lbl.setText(status)
        lbl.setStyleSheet(f"QLabel {{ color: {color}; font-family: monospace; }}")

    # IF stream (DAX IQ DC = digital IF reference frequency)
    if hasattr(self, '_flex_freq_val'):
        freq = None
        if dax is not None:
            freq = dax.pan_frequency_mhz or dax.slice_frequency_mhz
        if freq:
            self._flex_freq_val.setText(f"{freq * 1000:.3f} kHz")
            offset_hz = abs(freq - self.center_freq_mhz) * 1e6
            freq_color = "#b71c1c" if offset_hz > 2000 else "#1a6b1a"
        else:
            self._flex_freq_val.setText(f"{self.center_freq_mhz * 1000:.3f} kHz (req)")
            freq_color = "#1a6b1a"
        self._flex_freq_val.setStyleSheet(
            f"QLabel {{ color: {freq_color}; font-family: monospace; }}"
        )
        pan_mhz = float(freq) if freq else float(self.center_freq_mhz)
        if hasattr(self, '_flex_msk_span_val'):
            from ..dsp.channel_plan import msk144_rf_usb_span_edges_mhz, JT9_AUDIO_CENTER_HZ

            ch_offset = getattr(getattr(self, '_ch_state', None), 'channel_offset_hz', 0.0)
            rf_lo, rf_hi, k_lo, k_hi = msk144_rf_usb_span_edges_mhz(
                pan_mhz, channel_offset_hz=ch_offset
            )
            if k_lo < 0 or k_hi < 0:
                self._flex_msk_span_val.setText("—")
            else:
                dial_lo = rf_lo - JT9_AUDIO_CENTER_HZ / 1e6
                dial_hi = rf_hi - JT9_AUDIO_CENTER_HZ / 1e6
                # Round to integer kHz: low side up, high side down
                dial_lo_khz = int(dial_lo * 1000 + 0.9999)   # ceil
                dial_hi_khz = int(dial_hi * 1000)             # floor
                self._flex_msk_span_val.setText(
                    f"{dial_lo_khz} – {dial_hi_khz} kHz"
                )
    _set_stream_vals(self, "_flex", rate_str, sig_str, noise_str, drops_str)

    # Radio identity
    if tcp is not None:
        radio = getattr(tcp, 'radio', None)
        if radio is not None:
            _setlbl(self, '_flex_model_val',    radio.model or "—")
            _setlbl(self, '_flex_serial_val',   radio.serial or "—")
            _setlbl(self, '_flex_firmware_val', radio.version or "—")
            _setlbl(self, '_flex_ip_val',       f"{radio.ip}:{radio.port}")

    # DAXIQ stream
    if dax is not None:
        _setlbl(self, '_flex_dax_ch_val', str(dax.dax_channel))
        sid = dax.stream_id
        _setlbl(self, '_flex_stream_id_val', f"0x{sid:08x}" if sid else "—")
        _setlbl(self, '_flex_udp_port_val',  str(dax.listen_port))
        slice_id = dax.slice_id
        _owned = getattr(rc, 'owned', None)
        if _owned is not None and _owned.pan_id:
            mode = f"Own pan, {(_owned.rate or 48000) // 1000} kHz"
        elif slice_id is None:
            mode = "—"
        elif slice_id == 0:
            mode = "Panadapter"
        else:
            mode = f"Slice {slice_id}"
        _setlbl(self, '_flex_mode_val', mode)

    if vita is not None:
        total    = vita.packet_count
        missed   = vita.missed_count
        loss_pct = (missed / total * 100) if total > 0 else 0.0
        prev     = getattr(self, '_flex_prev_pkt_count', total)
        rate     = (total - prev) * 10   # update_displays runs at 10 Hz
        self._flex_prev_pkt_count = total
        _setlbl(self, '_flex_pkt_rate_val', f"{rate:,} /s")
        _setlbl(self, '_flex_loss_val',     f"{loss_pct:.3f}%")
        _set_queue_label(self, '_flex_vita_queue_val', vita.out_q)
    else:
        _setlbl(self, '_flex_pkt_rate_val',   "—")
        _setlbl(self, '_flex_vita_queue_val', "—")
        _setlbl(self, '_flex_loss_val',       "—")

    # IF Stream queue (same underlying queue)
    q = rc.sample_queue if rc is not None else None
    _set_queue_label(self, '_flex_queue_val', q)

    # Radio State: panadapter table (4 fixed rows, indexed by pan number 0-3)
    if hasattr(self, '_flex_pan_table') and dax is not None:
        from PyQt5.QtGui import QColor
        tbl_active   = QColor("#1a6b1a")
        tbl_inactive = QColor("#aaaaaa")
        for row in range(4):
            # Identify pan by its low byte (0x40000000 → 0, 0x40000001 → 1, etc.)
            pid = next((p for p in dax.known_pans if (p & 0xFF) == row), None)
            if pid is not None:
                info   = dax.known_pans[pid]
                center = info.get("center")
                bw_hz  = info.get("bandwidth")
                daxiq  = info.get("daxiq_channel") or ("1" if pid == dax.pan_id else "")
                ant    = info.get("rxant") or info.get("ant") or "?"
                # Fc: integer kHz rounded to nearest
                fc_str = f"{int(round(center * 1000))}" if center is not None else "?"
                bw_str = f"{int(round(bw_hz / 1e3))} kHz" if bw_hz is not None else "?"
                color  = tbl_active
            else:
                fc_str = bw_str = ant = daxiq = "—"
                color  = tbl_inactive
            for col, text in enumerate((fc_str, bw_str, ant, str(daxiq))):
                item = self._flex_pan_table.item(row, col)
                if item:
                    item.setText(text)
                    item.setForeground(color)

    # Radio State: slice table (4 fixed rows A-D, indexed by slice number 0-3)
    if hasattr(self, '_flex_slice_table') and dax is not None:
        from PyQt5.QtGui import QColor
        tbl_active   = QColor("#1a6b1a")
        tbl_daxiq    = QColor("#0044cc")
        tbl_inactive = QColor("#aaaaaa")

        # Build handle -> short owner name from known GUI clients
        gui_clients = tcp.get_gui_clients() if tcp else []
        handle_to_owner = {}
        for c in gui_clients:
            handle = (c.get("handle") or "").lower()
            # Prefer station name, fall back to program, then IP
            name = c.get("station") or c.get("program") or c.get("ip") or handle
            if name.startswith("SmartSDR"):
                name = name[len("SmartSDR"):].lstrip("-").strip() or "SmartSDR"
            handle_to_owner[handle] = name

        for row in range(4):
            info = dax.known_slices.get(row)
            if info is not None:
                freq   = info.get("RF_frequency_mhz")
                mode   = info.get("mode", "?")
                pan_id = info.get("pan_id")
                dax_ch = info.get("dax", 0)
                handle = (info.get("client_handle") or "").lower()
                freq_str  = f"{int(round(freq * 1000))}" if freq is not None else "?"
                pan_str   = str(pan_id & 0xFF) if pan_id else "?"
                dax_str   = str(dax_ch) if dax_ch else "—"
                owner_str = handle_to_owner.get(handle, handle[:10] if handle else "?")
                color = tbl_daxiq if row == dax.slice_id else tbl_active
            else:
                freq_str = mode = pan_str = dax_str = owner_str = "—"
                color = tbl_inactive
            for col, text in enumerate((freq_str, mode, pan_str, dax_str, owner_str)):
                item = self._flex_slice_table.item(row, col)
                if item:
                    item.setText(text)
                    item.setForeground(color)


def _update_usrp_window(self, sig_str, noise_str, rate_str, drops_str):
    import time as _time
    # Per-channel noise floor text — V channel has its own _nb_floor_v
    # since Tier 2.  Computed here so the caller doesn't need to know
    # about V-channel plumbing.
    _, noise_str_v = _compute_dbfs(self, channel='v')
    uc = getattr(self, 'usrp_client', None)
    if hasattr(self, '_usrp_freq_val'):
        freq = uc.center_freq_mhz_actual if uc is not None else self.center_freq_mhz
        self._usrp_freq_val.setText(f"{freq:.6f} MHz")
    _setlbl(self, '_usrp_drops_val', drops_str)
    _set_queue_label(self, '_usrp_queue_val', uc.sample_queue if uc is not None else None)

    # Data rate: recv() calls per second computed from monotonic counter delta.
    now = _time.monotonic()
    cur_count = getattr(uc, 'recv_count', 0) if uc is not None else 0
    prev_count = getattr(self, '_usrp_prev_recv_count', cur_count)
    prev_time  = getattr(self, '_usrp_prev_recv_time',  now)
    dt = now - prev_time
    if dt >= 0.5:   # update at most every 0.5 s to smooth the display
        pps = (cur_count - prev_count) / dt if dt > 0 else 0.0
        self._usrp_prev_recv_count = cur_count
        self._usrp_prev_recv_time  = now
        _setlbl(self, '_usrp_data_rate_val',
                f"{pps:.0f} buf/s" if pps > 0 else ("— buf/s" if uc is not None else "—"))
    elif not hasattr(self, '_usrp_prev_recv_count'):
        self._usrp_prev_recv_count = cur_count
        self._usrp_prev_recv_time  = now
        _setlbl(self, '_usrp_data_rate_val', "—")

    # RF 0 / RF 1 status LEDs
    running = (uc is not None and getattr(uc, '_running', False))
    dual    = (uc is not None and getattr(uc, 'dual_channel', False))
    if hasattr(self, '_usrp_rx0_status_val'):
        lbl = self._usrp_rx0_status_val
        if running:
            lbl.setText("● Active")
            lbl.setStyleSheet("QLabel { color: #66bb6a; font-family: monospace; }")
        else:
            lbl.setText("● Idle")
            lbl.setStyleSheet("QLabel { color: #555555; font-family: monospace; }")
    if hasattr(self, '_usrp_rx1_status_val'):
        lbl = self._usrp_rx1_status_val
        if running and dual:
            lbl.setText("● Active")
            lbl.setStyleSheet("QLabel { color: #66bb6a; font-family: monospace; }")
        else:
            lbl.setText("● Idle")
            lbl.setStyleSheet("QLabel { color: #555555; font-family: monospace; }")

    _setlbl(self, '_usrp_rate_val', rate_str)

    # Signal: use recv-loop RMS directly — reliable regardless of whether
    # process_iq_data is consuming the queue.
    # Noise floor: per-channel, now that Linrad/NR0V maintain independent
    # _nb_floor and _nb_floor_v estimates.
    _setlbl(self, '_usrp_noise_dbfs_val',     noise_str)
    _setlbl(self, '_usrp_noise_dbfs_ch1_val', noise_str_v)
    for _attr, _buf in (
        ('_usrp_peak_raw_dbfs_val',     '_td_mag_buf_raw'),    # pre-blanker H
        ('_usrp_peak_dbfs_val',         '_td_mag_buf'),         # post-blanker H
        ('_usrp_peak_raw_dbfs_ch1_val', '_td_mag_buf_raw_v'),  # pre-blanker V
        ('_usrp_peak_dbfs_ch1_val',     '_td_mag_buf_v'),       # post-blanker V
    ):
        _ps, _pc = _compute_peak_dbfs(self, _buf)
        _setlbl(self, _attr, _ps)
        _lbl = getattr(self, _attr, None)
        if _lbl is not None:
            _lbl.setStyleSheet(f"QLabel {{ color: {_pc}; font-family: monospace; }}")

    # Stacked bar: noise floor / peak-clean / peak-raw — per-channel floor.
    for _bar_attr, _buf_clean, _buf_raw, _ch in (
        ('_usrp_blanker_bar',     '_td_mag_buf',   '_td_mag_buf_raw',   'h'),
        ('_usrp_blanker_bar_ch1', '_td_mag_buf_v', '_td_mag_buf_raw_v', 'v'),
    ):
        _bar = getattr(self, _bar_attr, None)
        if _bar is not None:
            _bar.update_values(_noise_floor_db(self, channel=_ch),
                               _compute_peak_db(self, _buf_clean),
                               _compute_peak_db(self, _buf_raw))

    # Actual gain readback from hardware (once per second — every 10 update cycles)
    if (uc is not None and getattr(uc, '_usrp', None) is not None
            and self._noise_floor_ctr % 10 == 0):
        try:
            actual0 = uc._usrp.get_rx_gain(0)
            if hasattr(self, '_usrp_gain_label'):
                self._usrp_gain_label.setText(f"{actual0:.1f} dB")
        except Exception:
            log.debug('%s: ignored error', '_update_usrp_window', exc_info=True)
        try:
            if getattr(uc, 'dual_channel', False):
                actual1 = uc._usrp.get_rx_gain(1)
                if hasattr(self, '_usrp_gain_label_ch1'):
                    self._usrp_gain_label_ch1.setText(f"{actual1:.1f} dB")
        except Exception:
            log.debug('%s: ignored error', '_update_usrp_window', exc_info=True)

    # Query hardware info once after hardware opens
    if (uc is not None and getattr(uc, '_usrp', None) is not None
            and not getattr(self, '_usrp_serial_queried', False)):
        # Serial number from get_usrp_rx_info dict
        try:
            info = uc._usrp.get_usrp_rx_info(0)
            _setlbl(self, '_usrp_serial_val', info.get('mboard_serial', '—') or '—')
        except Exception:
            _setlbl(self, '_usrp_serial_val', '—')
        # Firmware and FPGA versions from the UHD property tree
        try:
            tree = uc._usrp.get_tree()
            fw = tree.access_str('/mboards/0/fw_version').get()
            _setlbl(self, '_usrp_firmware_val', fw or '—')
        except Exception:
            _setlbl(self, '_usrp_firmware_val', '—')
        try:
            tree = uc._usrp.get_tree()
            fpga = tree.access_str('/mboards/0/fpga_version').get()
            _setlbl(self, '_usrp_fpga_val', fpga or '—')
        except Exception:
            _setlbl(self, '_usrp_fpga_val', '—')
        self._usrp_serial_queried = True


def _update_airspy_window(self, sig_str, noise_str, rate_str, drops_str):
    ac = getattr(self, 'airspy_client', None)
    if hasattr(self, '_airspy_freq_val'):
        freq = ac.center_freq_mhz_actual if ac is not None else self.center_freq_mhz
        self._airspy_freq_val.setText(f"{freq:.6f} MHz")
    _set_stream_vals(self, "_airspy", rate_str, sig_str, noise_str, drops_str)
    _set_queue_label(self, '_airspy_queue_val', ac.sample_queue if ac is not None else None)
    if ac is not None:
        hw_rate = getattr(ac, '_hw_rate', None)
        _setlbl(self, '_airspy_hw_rate_val', f"{hw_rate/1000:.0f} kHz" if hw_rate else "—")
        factor = (hw_rate // ac.target_rate) if hw_rate else None
        _setlbl(self, '_airspy_decim_val', f"{factor}×" if factor else "—")
        _setlbl(self, '_airspy_iq_corr_val', "On")
    else:
        for attr in ('_airspy_hw_rate_val', '_airspy_decim_val', '_airspy_iq_corr_val'):
            _setlbl(self, attr, "—")


def _update_rtlsdr_window(self, sig_str, noise_str, rate_str, drops_str):
    rc = getattr(self, 'rtlsdr_client', None)
    if hasattr(self, '_rtlsdr_freq_val'):
        freq = rc.center_freq_mhz_actual if rc is not None else self.center_freq_mhz
        self._rtlsdr_freq_val.setText(f"{freq:.6f} MHz")
    _set_stream_vals(self, "_rtlsdr", rate_str, sig_str, noise_str, drops_str)
    _set_queue_label(self, '_rtlsdr_queue_val', rc.sample_queue if rc is not None else None)
    if rc is not None:
        from ..sources.rtlsdr_source import _HW_RATE, _DECIMATE
        _setlbl(self, '_rtlsdr_index_val',   str(getattr(rc, 'device_index', 0)))
        _setlbl(self, '_rtlsdr_gain_val',    f"{getattr(rc, 'gain_db', '?')} dB")
        _setlbl(self, '_rtlsdr_hw_rate_val', f"{_HW_RATE/1000:.0f} kHz")
        _setlbl(self, '_rtlsdr_decim_val',   f"{_DECIMATE}×")
    else:
        for attr in ('_rtlsdr_index_val', '_rtlsdr_gain_val',
                     '_rtlsdr_hw_rate_val', '_rtlsdr_decim_val'):
            _setlbl(self, attr, "—")


# ── WSJT-X for WS Skim (Set up WSJT-X button) ────────────────────────────────

def _refresh_skim_wsjtx(self) -> None:
    """Flex window line: WSJT-X for WS Skim state and the transmit-slice warning."""
    lbl = getattr(self, '_skim_wsjtx_val', None)
    if lbl is None:
        return
    try:
        from ..wsjtx import click_to_work
        if getattr(self, 'radio_client', None) is not None:
            click_to_work.apply_dax_audio(self)
        click_to_work.session_tick(self)
        # This line is only for WSJT-X for WS Skim (own pan), not the operator path.
        st = click_to_work._state_own_pan(self)
        rc = getattr(self, 'radio_client', None)
        notice = str(getattr(rc, 'own_pan_notice', '') or '') if rc is not None else ''
        agc_note = _agc_notice(self, rc)
        if agc_note:
            notice = f"{notice}\n{agc_note}" if notice else agc_note
    except Exception as exc:
        lbl.setText(f"WSJT-X for WS Skim: {exc}")
        return
    if not st.get("set_up"):
        lbl.setText(notice)
        return
    text = st.get("text", "") + (f"\n{notice}" if notice else "")
    if st.get("warning"):
        lbl.setText(f"{text}\n{st['warning']}")
        lbl.setStyleSheet(lbl.styleSheet().replace("#333333", "#a03000"))
    else:
        lbl.setText(text)
        lbl.setStyleSheet(lbl.styleSheet().replace("#a03000", "#333333"))


def _agc_notice(self, rc) -> str:
    """Receive-level (AGC-T) note for WS Skim's own slice; a new note also
    goes to the status bar once."""
    if rc is None or not getattr(rc, 'own_pan', False):
        return ''
    note = str(getattr(rc, 'agc_notice', '') or '')
    if note and note != getattr(self, '_agc_note_shown', ''):
        self._agc_note_shown = note
        try:
            self.statusBar().showMessage(note, 15000)
        except Exception:
            log.debug('%s: ignored error', '_agc_notice', exc_info=True)
    return note


def _on_set_up_wsjtx(self) -> None:
    """Write WSJT-X for WS Skim's settings and launcher; explain the result."""
    from ..wsjtx import skim_wsjtx, click_to_work
    from ..wsjtx import wsjtx_udp as _wu
    rc = getattr(self, 'radio_client', None)
    letter = getattr(rc, 'own_slice_letter', None) if rc is not None else None
    if rc is None or not getattr(rc, 'own_pan', False):
        letter = None
    freq_mhz = float(getattr(self, 'calling_freq_mhz', 0.0) or 0.0)
    band = _wu.band_label(freq_mhz * 1e6) if freq_mhz else ""
    dials = click_to_work.standard_dials_hz("FT8", band) if band else []
    dial = dials[0] if dials else None
    try:
        from .roster_window import _station_from_settings
        call, grid = _station_from_settings()
    except Exception:
        call, grid = "", ""
    try:
        plan = skim_wsjtx.plan_setup(letter, int(dial or freq_mhz * 1e6 or 14_074_000), "FT8",
                                     my_call=call, my_grid=grid)
        done = skim_wsjtx.set_up(plan)
    except skim_wsjtx.SetupError as exc:
        QtWidgets.QMessageBox.information(self._flex_win, "Set up WSJT-X", str(exc))
        return
    except OSError as exc:
        QtWidgets.QMessageBox.warning(self._flex_win, "Set up WSJT-X",
                                      f"WS Skim could not write the WSJT-X settings: {exc}")
        return
    click_to_work.apply_dax_audio(self)
    click_to_work.link(self)
    QtWidgets.QMessageBox.information(self._flex_win, "Set up WSJT-X",
                                      skim_wsjtx.summary(plan, done))
