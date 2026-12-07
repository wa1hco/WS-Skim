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
"""View → IQ / Noise Blanker window: blanker controls, blanking bar and IQ levels.
"""

import numpy as np
from PyQt5 import QtWidgets, QtCore
import pyqtgraph as pg
from ..plot_style import (
    AXIS_LEFT_WIDTH, RULER_MAX_HEIGHT, RULER_MIN_HEIGHT, style_plot,
)
import logging


log = logging.getLogger(__name__)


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


def setup_iq_nb_window(self, view_action):
    """Build the IQ magnitude + noise blanker panel window."""
    from ..ui import _PanelWindow
    from ..visualizer import _SETTINGS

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
    from ...processing import NB_FFT_SIZE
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
    from ...dsp.noise_blanker import available as _nb_available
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


def _update_iq_nb_window(self):
    from ...processing import NB_FFT_SIZE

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
