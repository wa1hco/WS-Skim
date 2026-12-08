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
"""Analysis Window layout: builds every widget, and saves and restores the window's settings.
"""

from PyQt5 import QtCore, QtWidgets
import pyqtgraph as pg
from ...dsp.channelizer import N_CHANNELS
from ...decode.msk144_detection import BURST_WAV_MAX_DURATION_S
from .plotting import _COLORMAP, _plot


class _LayoutMixin:
    """Analysis Window layout: builds every widget, and saves and restores the window's settings."""

    def _build_ui(self):
        # ── Outer: info bar | main area | jt9 args | status ──────────────────
        outer_vbox = QtWidgets.QVBoxLayout(self)
        outer_vbox.setContentsMargins(4, 4, 4, 4)
        outer_vbox.setSpacing(4)

        self._info_label = QtWidgets.QLabel("Loading…")
        self._info_label.setStyleSheet(
            "QLabel { background: #2a2a2a; color: #cccccc; padding: 3px 6px; }"
        )
        outer_vbox.addWidget(self._info_label)
        # Second info row: live-runtime detection metrics for this WAV
        # (parsed from launches.jsonl by _find_launch_for_wav and filled in
        # during _render).  Empty / hidden until a match is found.
        self._launch_info_label = QtWidgets.QLabel("")
        self._launch_info_label.setStyleSheet(
            "QLabel { background: #233a26; color: #d0eedd; padding: 3px 6px; "
            "font-family: monospace; font-size: 11px; }"
        )
        self._launch_info_label.setVisible(False)
        outer_vbox.addWidget(self._launch_info_label)

        # ── Main area: rows_vsplit | right_col ───────────────────────────────
        # rows_vsplit: 3 rows, each is an h-splitter (plot | controls/plot)
        # right_col:   decode list | NB + buttons
        main_h = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        self._main_h = main_h
        outer_vbox.addWidget(main_h, stretch=1)

        rows_vsplit = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        self._rows_vsplit = rows_vsplit
        right_col   = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        self._right_col = right_col
        main_h.addWidget(rows_vsplit)
        main_h.addWidget(right_col)
        main_h.setStretchFactor(0, 5)
        main_h.setStretchFactor(1, 1)

        # ── Helper: vertical min/max slider widget ────────────────────────────
        def _vslider_pane(title, min_attr, min_range, min_default,
                          max_attr, max_range, max_default, callback):
            w = QtWidgets.QWidget()
            vbox = QtWidgets.QVBoxLayout(w)
            vbox.setContentsMargins(4, 4, 4, 4)
            vbox.setSpacing(2)
            lbl = QtWidgets.QLabel(f"<b>{title}</b>")
            lbl.setAlignment(QtCore.Qt.AlignCenter)
            vbox.addWidget(lbl)
            hbox = QtWidgets.QHBoxLayout()
            hbox.setSpacing(6)
            for attr, rng, default, side in (
                (min_attr, min_range, min_default, "min"),
                (max_attr, max_range, max_default, "max"),
            ):
                col_w = QtWidgets.QWidget()
                col_v = QtWidgets.QVBoxLayout(col_w)
                col_v.setContentsMargins(0, 0, 0, 0)
                col_v.setSpacing(1)
                val_lbl = QtWidgets.QLabel(str(default))
                val_lbl.setAlignment(QtCore.Qt.AlignCenter)
                setattr(self, attr + '_label', val_lbl)
                sl = QtWidgets.QSlider(QtCore.Qt.Vertical)
                sl.setMinimum(rng[0]); sl.setMaximum(rng[1])
                sl.setValue(default)
                sl.setInvertedAppearance(True)
                sl.valueChanged.connect(callback)
                sl.valueChanged.connect(lambda v, l=val_lbl: l.setText(str(v)))
                setattr(self, attr, sl)
                col_v.addWidget(val_lbl)
                col_v.addWidget(sl, stretch=1)
                col_v.addWidget(QtWidgets.QLabel(side))
                hbox.addWidget(col_w)
            vbox.addLayout(hbox, stretch=1)
            return w

        # ── Row 0: IQ spectrograms (H always; V hidden until dual-pol loaded) ──
        # Both plots share the IQ color sliders via a sub-vertical splitter.
        row0 = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        self._row_iq_spec = row0           # row-container handle for show/hide
        row0_specs = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        self._row0_specs = row0_specs   # stored for dual-pol resize

        self._spec_plot = _plot(title="Wideband IQ Spectrogram")
        self._spec_plot.setLabel('left',   'H  Freq offset (kHz)')
        self._spec_plot.getAxis('bottom').hide()
        self._spec_img = pg.ImageItem(axisOrder='col-major')
        self._spec_img.setColorMap(_COLORMAP)
        self._spec_plot.addItem(self._spec_img)
        self._spec_plot.setAspectLocked(False)
        self._spec_plot.getViewBox().disableAutoRange()
        self._blank_bars = pg.PlotCurveItem(pen=pg.mkPen((255, 80, 80, 100), width=4))
        self._spec_plot.addItem(self._blank_bars)
        self._spec_plot.scene().sigMouseClicked.connect(self._on_spec_click)
        row0_specs.addWidget(self._spec_plot)

        self._spec_plot_v = _plot()
        self._spec_plot_v.setLabel('left',   'V  Freq offset (kHz)')
        self._spec_plot_v.setLabel('bottom', 'Time (s)')
        self._spec_img_v = pg.ImageItem(axisOrder='col-major')
        self._spec_img_v.setColorMap(_COLORMAP)
        self._spec_plot_v.addItem(self._spec_img_v)
        self._spec_plot_v.setAspectLocked(False)
        self._spec_plot_v.getViewBox().disableAutoRange()
        self._spec_plot_v.scene().sigMouseClicked.connect(self._on_spec_click_v)
        self._spec_plot_v.hide()
        row0_specs.addWidget(self._spec_plot_v)

        row0.addWidget(row0_specs)
        row0.addWidget(_vslider_pane(
            "IQ Color",
            '_vmin_slider', (-150, -20), -110,
            '_vmax_slider', (-100,   0), -70,
            self._on_level_changed,
        ))
        row0.setStretchFactor(0, 1); row0.setStretchFactor(1, 0)
        rows_vsplit.addWidget(row0)

        # ── Row TFMF: TFMF wideband matched-filter SNR surface ──────────────
        # Image: (time × freq), ±24 kHz audio range, SNR-dB above per-bin
        # pct25 noise floor.  Yellow circles overlay the peak-picked
        # candidates (post all the live-runtime filters).
        row_tfmf = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        row_tfmf_specs = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        self._row_tfmf_specs = row_tfmf_specs

        self._tfmf_plot = _plot(title="TFMF Spectrum")
        self._tfmf_plot.setLabel('left',   'H  Freq offset (kHz)')
        self._tfmf_plot.getAxis('bottom').hide()
        self._tfmf_img = pg.ImageItem(axisOrder='col-major')
        self._tfmf_img.setColorMap(_COLORMAP)
        self._tfmf_plot.addItem(self._tfmf_img)
        self._tfmf_plot.setAspectLocked(False)
        self._tfmf_plot.getViewBox().disableAutoRange()
        self._tfmf_scatter = pg.ScatterPlotItem(
            size=8, pen=pg.mkPen('y', width=1.5), brush=pg.mkBrush(None),
            symbol='o',
        )
        self._tfmf_plot.addItem(self._tfmf_scatter)
        row_tfmf_specs.addWidget(self._tfmf_plot)

        self._tfmf_plot_v = _plot()
        self._tfmf_plot_v.setLabel('left',   'V  Freq offset (kHz)')
        self._tfmf_plot_v.setLabel('bottom', 'Time (s)')
        self._tfmf_img_v = pg.ImageItem(axisOrder='col-major')
        self._tfmf_img_v.setColorMap(_COLORMAP)
        self._tfmf_plot_v.addItem(self._tfmf_img_v)
        self._tfmf_plot_v.setAspectLocked(False)
        self._tfmf_plot_v.getViewBox().disableAutoRange()
        self._tfmf_scatter_v = pg.ScatterPlotItem(
            size=8, pen=pg.mkPen('y', width=1.5), brush=pg.mkBrush(None),
            symbol='o',
        )
        self._tfmf_plot_v.addItem(self._tfmf_scatter_v)
        self._tfmf_plot_v.hide()
        row_tfmf_specs.addWidget(self._tfmf_plot_v)

        row_tfmf.addWidget(row_tfmf_specs)
        row_tfmf.addWidget(_vslider_pane(
            "TFMF dB",
            '_tfmf_vmin_slider', (-5, 25),   0,
            '_tfmf_vmax_slider', ( 5, 40),  20,
            self._on_tfmf_level_changed,
        ))
        row_tfmf.setStretchFactor(0, 1); row_tfmf.setStretchFactor(1, 0)
        rows_vsplit.addWidget(row_tfmf)

        # ── Row 1: Detection heatmaps (H always; V hidden until dual-pol) ─────
        row1 = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        row1_hms = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        self._row1_hms = row1_hms   # stored for dual-pol resize

        _half_ch = N_CHANNELS // 2
        self._det_freq_min_khz  = -float(_half_ch) - 0.5
        self._det_freq_span_khz =  float(N_CHANNELS)
        self._det_plot = _plot(title="Squared Detection Spectrum")
        self._det_plot.setLabel('left',   'H  Squared-spec freq (kHz)')
        self._det_plot.getAxis('bottom').hide()
        self._det_img = pg.ImageItem(axisOrder='col-major')
        self._det_img.setColorMap(_COLORMAP)
        self._det_plot.addItem(self._det_img)
        self._det_plot.setAspectLocked(False)
        self._det_plot.getViewBox().disableAutoRange()
        self._det_curve_green         = pg.PlotCurveItem(pen=pg.mkPen('g',           width=1.5))
        self._det_curve_orange        = pg.PlotCurveItem(pen=pg.mkPen((255, 140,  0), width=1.5))
        self._det_curve_manual_green  = pg.PlotCurveItem(pen=pg.mkPen((0, 255, 128), width=2.0))
        self._det_curve_manual_orange = pg.PlotCurveItem(pen=pg.mkPen((255, 140,  0), width=2.0))
        self._det_plot.addItem(self._det_curve_green)
        self._det_plot.addItem(self._det_curve_orange)
        self._det_plot.addItem(self._det_curve_manual_green)
        self._det_plot.addItem(self._det_curve_manual_orange)
        self._det_plot.scene().sigMouseClicked.connect(self._on_heatmap_click)
        row1_hms.addWidget(self._det_plot)

        self._det_plot_v = _plot()
        self._det_plot_v.setLabel('left',   'V  Squared-spec freq (kHz)')
        self._det_plot_v.setLabel('bottom', 'Time (s)')
        self._det_img_v = pg.ImageItem(axisOrder='col-major')
        self._det_img_v.setColorMap(_COLORMAP)
        self._det_plot_v.addItem(self._det_img_v)
        self._det_plot_v.setAspectLocked(False)
        self._det_plot_v.getViewBox().disableAutoRange()
        self._det_curve_green_v         = pg.PlotCurveItem(pen=pg.mkPen('g',           width=1.5))
        self._det_curve_orange_v        = pg.PlotCurveItem(pen=pg.mkPen((255, 140,  0), width=1.5))
        self._det_curve_manual_green_v  = pg.PlotCurveItem(pen=pg.mkPen((0, 255, 128), width=2.0))
        self._det_curve_manual_orange_v = pg.PlotCurveItem(pen=pg.mkPen((255, 140,  0), width=2.0))
        self._det_plot_v.addItem(self._det_curve_green_v)
        self._det_plot_v.addItem(self._det_curve_orange_v)
        self._det_plot_v.addItem(self._det_curve_manual_green_v)
        self._det_plot_v.addItem(self._det_curve_manual_orange_v)
        self._det_plot_v.scene().sigMouseClicked.connect(self._on_heatmap_click_v)
        self._det_plot_v.hide()
        row1_hms.addWidget(self._det_plot_v)

        row1.addWidget(row1_hms)
        row1.addWidget(_vslider_pane(
            "Heatmap",
            '_det_vmin_slider', (0, 30),  0,
            '_det_vmax_slider', (1, 50), 15,
            self._on_det_level_changed,
        ))
        row1.setStretchFactor(0, 1); row1.setStretchFactor(1, 0)
        rows_vsplit.addWidget(row1)

        # ── Row FT: envelope + instantaneous carrier-freq trace ─────────────
        # Mirrors docs/figures/freq_vs_time_corpus/freqtime_*.png — the
        # squared-FFT carrier estimator shows fine-grained freq vs time
        # so dual-Doppler paths (a ping with two reflection components at
        # different velocities) become visually obvious.
        row_ft = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        self._row_ft = row_ft
        self._env_plot = _plot(title="TFMF Peak SNR per frame")
        self._env_plot.setLabel('left', 'dB')
        self._env_plot.getAxis('bottom').hide()
        self._env_plot.setAspectLocked(False)
        self._env_plot.getViewBox().disableAutoRange()
        self._env_curve = pg.PlotCurveItem(pen=pg.mkPen((100, 180, 255), width=1.5),
                                            connect='finite')
        self._env_plot.addItem(self._env_curve)
        # Burst threshold reference line = TFMF's own detector threshold
        # (17.3 dB above pct25 = same FA rate as 13.5 dB above median on
        # AWGN).  A peak crossing this line is what TFMF itself would have
        # flagged as a candidate at that instant.
        self._env_thresh_line = pg.InfiniteLine(
            pos=17.3, angle=0,
            pen=pg.mkPen('r', width=1, style=QtCore.Qt.DashLine),
        )
        self._env_plot.addItem(self._env_thresh_line)
        row_ft.addWidget(self._env_plot)

        self._ift_plot = _plot(title="TFMF Peak Frequency plot")
        self._ift_plot.setLabel('left',   'Freq (kHz)')
        self._ift_plot.setLabel('bottom', 'Time within 15-s period (s)')
        self._ift_plot.setAspectLocked(False)
        self._ift_plot.getViewBox().disableAutoRange()
        # X-link the envelope and inst-freq plots so they pan/zoom together.
        self._env_plot.getViewBox().setXLink(self._ift_plot.getViewBox())
        # Three-tier classification (operator request 2026-05-29):
        #   below low_thresh         → grey  (noise / sub-threshold)
        #   low_thresh..high_thresh  → green (in-burst, confirmed signal)
        #   above high_thresh        → magenta-pink (very strong signal, distinct
        #                              hue from green but similar luminance per
        #                              operator's "not pure red, same luminance"
        #                              spec — RGB (220,100,200) lum ≈ 148, green
        #                              (60,220,80) lum ≈ 156, near-match).
        self._ift_scatter_sub = pg.ScatterPlotItem(
            size=4, pen=pg.mkPen(None),
            brush=pg.mkBrush((180, 180, 180, 200)), symbol='o',
        )
        self._ift_scatter_burst = pg.ScatterPlotItem(
            size=6, pen=pg.mkPen('g', width=1.5),
            brush=pg.mkBrush((60, 220, 80, 180)), symbol='o',
        )
        self._ift_scatter_strong = pg.ScatterPlotItem(
            size=7, pen=pg.mkPen((220, 100, 200), width=1.5),
            brush=pg.mkBrush((220, 100, 200, 200)), symbol='o',
        )
        self._ift_plot.addItem(self._ift_scatter_sub)
        self._ift_plot.addItem(self._ift_scatter_burst)
        self._ift_plot.addItem(self._ift_scatter_strong)
        # Connecting line through consecutive in-burst dots.  Modelled on
        # docs/figures/freq_vs_time_corpus/freqtime_*.png — matplotlib's
        # 'o-' with NaN-separated arrays.  Same idea with pyqtgraph: feed
        # a Y array that has NaN at sub-threshold positions; connect='finite'
        # then breaks the line over the gaps.  Lets the operator see the
        # frequency walk (Doppler drift / multi-signal alternation) as a
        # chain rather than just isolated dots.
        self._ift_chain_line = pg.PlotCurveItem(
            pen=pg.mkPen((60, 220, 80, 200), width=1.2),
            connect='finite',
        )
        # Drawn UNDER the scatters so dots stay on top.  addItem appends to
        # the end of the item list, which is on top; insert at position 0 via
        # zValue instead.
        self._ift_chain_line.setZValue(-1)
        self._ift_plot.addItem(self._ift_chain_line)
        # Zero-line reference (calling freq).
        self._ift_zero_line = pg.InfiniteLine(
            pos=0.0, angle=0,
            pen=pg.mkPen((200, 200, 200, 90), width=1, style=QtCore.Qt.DashLine),
        )
        self._ift_plot.addItem(self._ift_zero_line)
        row_ft.addWidget(self._ift_plot)
        row_ft.setStretchFactor(0, 1); row_ft.setStretchFactor(1, 2)

        # ── Wrap row_ft horizontally so we can add Y-range sliders on the
        # right (operator request 2026-05-29).  Two slider panes stacked
        # vertically — one for env_plot's dB axis, one for ift_plot's
        # freq axis — let the operator align the env / freq plots against
        # the spectrograms above by trimming the visible Y range.
        row_ft_h = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        row_ft_h.addWidget(row_ft)
        _ft_sliders = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        _ft_sliders.addWidget(_vslider_pane(
            "Env dB",
            '_env_ymin_slider', (-10, 25),  0,
            '_env_ymax_slider', (  5, 60), 25,
            self._on_env_y_changed,
        ))
        # ift sliders now select TWO THRESHOLDS that re-classify the freq
        # scatter dots: below min → grey (noise), min..max → green (burst),
        # above max → magenta-pink (very strong).  Defaults: min=17 dB
        # (TFMF's own per-bin pct25 threshold = 17.3, rounded), max=30 dB.
        _ft_sliders.addWidget(_vslider_pane(
            "Thresh dB",
            '_ift_thresh_low',  (-5, 30), 17,
            '_ift_thresh_high', (10, 60), 30,
            self._on_ift_thresh_changed,
        ))
        # Slider sub-splitter stretches must match the env / ift plot ratio
        # (1 : 2) so the slider columns stay vertically aligned with their
        # plot regions even when the user drags the row_ft vertical splitter.
        _ft_sliders.setStretchFactor(0, 1); _ft_sliders.setStretchFactor(1, 2)
        row_ft_h.addWidget(_ft_sliders)
        row_ft_h.setStretchFactor(0, 1); row_ft_h.setStretchFactor(1, 0)
        rows_vsplit.addWidget(row_ft_h)

        # ── Row epoch: per-candidate sync frame-phase + coherence ───────
        # Operator request 2026-05-29.  Two new dimensions on a single row:
        #   X      time within 15-s period (linked to all other rows)
        #   Y      sync onset modulo NSPM (=72 ms at 12 kHz) — same-signal
        #          frames from a single station cluster at one Y; different
        #          stations / paths separate vertically by sync timing.
        #   color  SNR for now; coherence (= phase-lock quality) once that's
        #          computed per candidate.
        #   dot    one per TFMF peak-picked candidate above the in-burst
        #          threshold.
        # Hypothesis from msk144_spd.py:_sync_phase_features: real signals
        # have coherence ≈ 1, noise ≈ 0.1.  TFMF candidates above SNR-only
        # threshold form a diffuse cloud; coherence is what separates real
        # signal frames from threshold-edge noise.
        self._epoch_plot = _plot(title="Sync Frame Phase + Coherence")
        self._epoch_plot.setLabel('left',   'Frame phase (ms)')
        self._epoch_plot.setLabel('bottom', 'Time within 15-s period (s)')
        self._epoch_plot.setAspectLocked(False)
        self._epoch_plot.getViewBox().disableAutoRange()
        self._epoch_scatter = pg.ScatterPlotItem(
            size=7, pen=pg.mkPen(None), symbol='o',
        )
        self._epoch_plot.addItem(self._epoch_scatter)
        # Live-runtime detector marker.  Cross at (t_sec, sync_t_sample/12)
        # showing where the channelized sq_det placed the burst's sync
        # onset, with the live sync_phase_coherence_h as its fill color.
        # Hidden until a matching launches.jsonl entry is found.  Lets the
        # operator compare TFMF's peak-picker against the live detector
        # at a glance — if TFMF dots cluster around the live cross at high
        # coherence, both agree; if not, TFMF is firing on a different cell.
        self._epoch_live_marker = pg.ScatterPlotItem(
            size=18, pen=pg.mkPen((0, 200, 220), width=2.5),
            brush=pg.mkBrush(None), symbol='+',
        )
        self._epoch_live_marker.setZValue(10)   # on top of TFMF dots
        self._epoch_plot.addItem(self._epoch_live_marker)
        # Wrap in horizontal splitter with a slider stub on the right so
        # column alignment matches the rows above (plot left, sliders right).
        row_epoch_h = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        row_epoch_h.addWidget(self._epoch_plot)
        row_epoch_h.addWidget(_vslider_pane(
            "Coh thresh",
            '_epoch_coh_thresh', (0, 100), 30,
            '_epoch_snr_thresh', (10, 50), 17,
            self._on_epoch_thresh_changed,
        ))
        row_epoch_h.setStretchFactor(0, 1); row_epoch_h.setStretchFactor(1, 0)
        rows_vsplit.addWidget(row_epoch_h)

        # ── Row 2: (audio_plot | tone_plot) | audio_vsliders ─────────────────
        row2 = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        self._row_audio_spec = row2        # row-container handle for show/hide

        _mono9 = self.font()
        _mono9.setFamily("Monospace")
        _mono9.setPointSize(9)

        # Left sub-splitter: audio spectrogram and ping spectrum side by side
        row2_plots = QtWidgets.QSplitter(QtCore.Qt.Horizontal)

        self._audio_plot = _plot(title="Audio Spectrum")
        self._audio_plot.setLabel('left',   'Frequency (kHz)')
        self._audio_plot.setLabel('bottom', 'Time within 15-s period (s)')
        self._audio_img = pg.ImageItem(axisOrder='col-major')
        self._audio_img.setColorMap(_COLORMAP)
        self._audio_plot.addItem(self._audio_img)
        self._audio_plot.setAspectLocked(False)
        self._audio_plot.getViewBox().disableAutoRange()
        row2_plots.addWidget(self._audio_plot)

        # Ping spectrum — Y-linked to audio spectrogram for vertical alignment
        self._tone_plot = _plot(title="Ping Spectrum")
        self._tone_plot.hideAxis('left')
        self._tone_plot.setLabel('bottom', 'dB above noise')
        self._tone_plot.setAspectLocked(False)
        self._tone_plot.getViewBox().disableAutoRange()
        self._tone_plot.getViewBox().setYLink(self._audio_plot.getViewBox())
        self._tone_curve = pg.PlotCurveItem(
            pen=pg.mkPen((100, 200, 255), width=1.5), connect='finite',
        )
        self._tone_plot.addItem(self._tone_curve)
        for tone_hz in (1000.0, 2000.0):
            self._tone_plot.addItem(
                pg.InfiniteLine(pos=tone_hz, angle=0,
                                pen=pg.mkPen((255, 200, 0, 120), width=1,
                                             style=QtCore.Qt.DashLine))
            )
        row2_plots.addWidget(self._tone_plot)
        # Operator request 2026-05-29: hide ping spectrum — gets in the way
        # of the audio spectrogram, which is the actual diagnostic.  The
        # tone_plot widget stays parented so any code that references it
        # (like the Y-link with audio_plot) doesn't break, just invisible.
        self._tone_plot.hide()
        row2_plots.setStretchFactor(0, 1)
        row2_plots.setStretchFactor(1, 0)

        row2.addWidget(row2_plots)
        row2.addWidget(_vslider_pane(
            "Audio dB",
            '_audio_vmin_slider', (-30, 10), -15,
            '_audio_vmax_slider', (  5, 50),  20,
            self._on_audio_level_changed,
        ))
        row2.setStretchFactor(0, 1); row2.setStretchFactor(1, 0)
        rows_vsplit.addWidget(row2)

        # ── Reorder rows for audio-burst-mode display ─────────────────────────
        # Target layout (operator request 2026-05-29):
        #   row 1  audio spectrogram (12 kHz native, 0..6 kHz)
        #   row 2  sq_det squared-spec (WSJT-X-faithful, 12 kHz native)
        #   row 3  TFMF surface
        #   row 4  TFMF peak SNR vs time
        #   row 5  TFMF peak freq scatter (grey / green dots)
        # IQ-spec (row0) is kept in the splitter but hidden — when a true
        # 48 kHz IQ capture file shows up the renderer will reveal it
        # instead of the audio-spec row.  QSplitter.insertWidget moves an
        # already-parented child to the new index, so this just rearranges.
        rows_vsplit.insertWidget(0, row2)         # audio spec   → row 1
        rows_vsplit.insertWidget(1, row1)         # sq_det       → row 2
        rows_vsplit.insertWidget(2, row_tfmf)     # TFMF surface → row 3
        rows_vsplit.insertWidget(3, row_ft_h)     # TFMF env+ift+Y-sliders (rows 4-5)
        rows_vsplit.insertWidget(4, row_epoch_h)  # sync frame phase + coh → row 6
        rows_vsplit.insertWidget(5, row0)         # IQ spec      → row 7 (hidden in audio mode)

        # Lock all six plot X axes together (operator request 2026-05-29).
        # pyqtgraph's setXLink chain propagates pan/zoom from any plot
        # through every other — so when the operator drags time on the
        # audio spec, sq_det / TFMF / env / ift / epoch rows all follow in
        # lockstep.  Routes both directions.
        self._audio_plot.getViewBox().setXLink(self._det_plot.getViewBox())
        self._det_plot.getViewBox().setXLink(self._tfmf_plot.getViewBox())
        self._tfmf_plot.getViewBox().setXLink(self._env_plot.getViewBox())
        self._ift_plot.getViewBox().setXLink(self._epoch_plot.getViewBox())
        # env↔ift link already set in env_plot setup (line ~404).

        # Operator follow-up 2026-05-29: when the analysis window was
        # shrunk horizontally, all rows compressed together EXCEPT
        # sq_det, which kept its tick spacing and ran off under the
        # slider widget on the right.  Cause: pyqtgraph's plot title is
        # a QGraphicsTextItem whose width drives a minimum widget width,
        # and sq_det's title was significantly longer than the others.
        # Titles have been shortened above; also force every plot widget
        # to accept widths down to 0 so the splitter can shrink them in
        # lockstep when the operator drags the window narrower.
        for _p in (self._audio_plot, self._tone_plot,
                   self._spec_plot, self._spec_plot_v,
                   self._det_plot,  self._det_plot_v,
                   self._tfmf_plot, self._tfmf_plot_v,
                   self._env_plot,  self._ift_plot,
                   self._epoch_plot):
            _p.setMinimumWidth(0)

        # ── Detection-time markers (Phase 2 step 2) ──────────────────────
        # A vertical line at the live-runtime's reported detection time
        # (t_sec from launches.jsonl) on every time-locked plot.  Cyan
        # dashed so it's visible on both the dark-image rows and the light
        # line/scatter rows, but doesn't compete with burst content.
        # Hidden until _render finds a matching launches.jsonl entry.
        self._det_time_lines = []
        for _p in (self._audio_plot, self._det_plot, self._tfmf_plot,
                   self._env_plot, self._ift_plot):
            _ln = pg.InfiniteLine(pos=0.0, angle=90,
                                  pen=pg.mkPen((0, 200, 220, 200), width=1.5,
                                               style=QtCore.Qt.DashLine))
            _ln.setVisible(False)
            _p.addItem(_ln)
            self._det_time_lines.append(_ln)

        # Sync all three row splitters so the plot widths stay equal across rows.
        # setSizes does not emit splitterMoved, so no feedback loop.
        def _sync_rows(src, others):
            def _cb():
                sizes = src.sizes()
                for o in others:
                    o.setSizes(sizes)
            return _cb
        # Keep the H/V-split rows in sync so the H pane / V pane heights
        # match across IQ-spec, TFMF-surface, and sq_det-HM rows.
        _sync_row_list = [row0, row_tfmf, row1]
        for _src in _sync_row_list:
            _others = [r for r in _sync_row_list if r is not _src]
            _src.splitterMoved.connect(_sync_rows(_src, _others))

        # Initial row heights for the reordered layout (operator request
        # 2026-05-29 — audio-burst mode):
        #   row 1 audio spec        stretch 3
        #   row 2 sq_det            stretch 3
        #   row 3 TFMF surface      stretch 4   (primary detector view)
        #   row 4-5 env + ift       stretch 4   (two sub-plots)
        #   row 6 sync frame phase  stretch 3
        #   row 7 IQ wideband       stretch 1   (hidden by default, ~0 vertical space)
        for _idx, _f in enumerate((3, 3, 4, 4, 3, 1)):
            rows_vsplit.setStretchFactor(_idx, _f)

        # ── "View All" override: reset to operator default ranges ─────────
        # Default pyqtgraph "View All" fits the viewbox to data bounds with
        # padding from InfiniteLine items.  We snap back to the
        # period-time X range stored on self._x_min/_x_max and a row-specific
        # Y so all five rows stay time-aligned.  Closures read those at
        # click-time so View All tracks whatever file is currently loaded.
        self._x_min = 0.0
        self._x_max = float(BURST_WAV_MAX_DURATION_S)
        def _make_reset_view(plot, y_min, y_max):
            def _reset(*args, **kwargs):
                plot.setXRange(self._x_min, self._x_max, padding=0)
                plot.setYRange(y_min, y_max, padding=0)
            return _reset
        # Fixed-Y override list: plots whose Y range is a fixed operator
        # default.  Stable across renders and View All clicks.
        for plot, ymin, ymax in (
                (self._audio_plot,   0,    3),      # 0..3 kHz audio (kHz units)
                (self._det_plot,     0,    6),      # 0..6 kHz squared
                (self._det_plot_v,   0,    6),
                (self._tfmf_plot,    0,    3),      # 0..3 kHz (audio-band TFMF zoom)
                (self._tfmf_plot_v,  0,    3),
                (self._epoch_plot,   0,   72),      # 0..72 ms (NSPM frame phase, ms)
                # IQ wideband spec: 48 kHz IQ default ±24 kHz (matches the
                # ImageItem rect set in _render).  Hidden in audio-burst mode.
                (self._spec_plot,   -24, 24),
                (self._spec_plot_v, -24, 24),
        ):
            plot.getViewBox().autoRange = _make_reset_view(plot, ymin, ymax)

        # env_plot / ift_plot Y range tracks the operator sliders, so their
        # "View All" reads the current slider values at click-time rather
        # than baking in defaults.  Same X reset (self._x_max), slider Y.
        def _make_reset_view_env(plot):
            def _reset(*args, **kwargs):
                plot.setXRange(self._x_min, self._x_max, padding=0)
                plot.setYRange(self._env_ymin_slider.value(),
                               self._env_ymax_slider.value(), padding=0)
            return _reset
        def _make_reset_view_ift(plot):
            def _reset(*args, **kwargs):
                plot.setXRange(self._x_min, self._x_max, padding=0)
                plot.setYRange(0, 3, padding=0)   # fixed 0..3 kHz
            return _reset
        self._env_plot.getViewBox().autoRange = _make_reset_view_env(self._env_plot)
        self._ift_plot.getViewBox().autoRange = _make_reset_view_ift(self._ift_plot)

        # ── Right col pane 0: status counts + decode list ────────────────────
        _decode_pane = QtWidgets.QWidget()
        _decode_vbox = QtWidgets.QVBoxLayout(_decode_pane)
        _decode_vbox.setContentsMargins(0, 0, 0, 0)
        _decode_vbox.setSpacing(0)

        # Status counts — one line each, updated by _update_status()
        _counts_style = "QLabel { background: #1e1e1e; color: #aaaaaa; padding: 1px 6px; }"
        self._lbl_decoded   = QtWidgets.QLabel("decoded:     —")
        self._lbl_nodecode  = QtWidgets.QLabel("no-decode:   —")
        self._lbl_suppressed= QtWidgets.QLabel("suppressed:  —")
        self._lbl_blanked   = QtWidgets.QLabel("blanked:     —")
        self._lbl_pending   = QtWidgets.QLabel("")
        for lbl in (self._lbl_decoded, self._lbl_nodecode,
                    self._lbl_suppressed, self._lbl_blanked, self._lbl_pending):
            lbl.setFont(_mono9)
            lbl.setStyleSheet(_counts_style)
            _decode_vbox.addWidget(lbl)

        _decode_hdr = QtWidgets.QLabel("  t(s)   Freq(kHz)   SNR    θ    Message")
        _decode_hdr.setFont(_mono9)
        _decode_hdr.setStyleSheet(
            "QLabel { background: #2a2a2a; color: #aaaaaa; "
            "border: 1px solid #555; border-bottom: none; padding: 2px 4px; }"
        )
        self._decode_list = QtWidgets.QListWidget()
        self._decode_list.setFont(_mono9)
        self._decode_list.setStyleSheet(
            "QListWidget { background: #1a1a1a; color: #e0e0e0; border: 1px solid #555; }"
            "QListWidget::item { padding: 2px 4px; }"
        )
        _decode_vbox.addWidget(_decode_hdr)
        _decode_vbox.addWidget(self._decode_list, stretch=1)
        right_col.addWidget(_decode_pane)

        # ── Right col pane 1: buttons + jt9 args ─────────────────────────────

        ctrl_pane = QtWidgets.QWidget()
        ctrl_vbox = QtWidgets.QVBoxLayout(ctrl_pane)
        ctrl_vbox.setContentsMargins(6, 6, 6, 6)
        ctrl_vbox.setSpacing(6)

        self._rerun_btn = QtWidgets.QPushButton("Re-run")
        self._rerun_btn.setEnabled(False)
        self._rerun_btn.clicked.connect(self._load_and_run)
        ctrl_vbox.addWidget(self._rerun_btn)

        self._progress_bar = QtWidgets.QProgressBar()
        self._progress_bar.setRange(0, 100)
        self._progress_bar.setValue(0)
        self._progress_bar.setTextVisible(True)
        self._progress_bar.setFormat("Processing… %p%")
        self._progress_bar.hide()
        ctrl_vbox.addWidget(self._progress_bar)

        self._clear_btn = QtWidgets.QPushButton("Clear Circles")
        self._clear_btn.clicked.connect(self._clear_manual_decodes)
        ctrl_vbox.addWidget(self._clear_btn)

        self._report_btn = QtWidgets.QPushButton("Report All Decodes")
        self._report_btn.setEnabled(self._reporter is not None and self._callsigns_wav)
        _report_tip = (
            "Report all successful decodes in the list to PSKReporter and WSJT-X UDP.\n"
            "WAV decodes are not reported automatically."
            if self._callsigns_wav else
            "Reporting disabled — this WAV was generated without real callsigns."
        )
        self._report_btn.setToolTip(_report_tip)
        self._report_btn.clicked.connect(self._on_report_selected)
        ctrl_vbox.addWidget(self._report_btn)

        # jt9 args as named fields
        from ...decode.msk144_detection import _JT9_FTOL_ANALYSIS, _JT9_DEPTH
        _jt9_field_defs = [
            ('ftol',  'Ftol ± (Hz)',   str(_JT9_FTOL_ANALYSIS)),
            ('depth', 'decode depth',  str(_JT9_DEPTH)),
        ]
        _mono11 = self.font()
        _mono11.setFamily("Monospace")
        _mono11.setPointSize(11)

        _jt9_hdr = QtWidgets.QLabel("<b>jt9 arguments</b>")
        _jt9_hdr.setFont(_mono11)
        ctrl_vbox.addWidget(_jt9_hdr)

        self._jt9_fields = {}   # name → QLineEdit
        for name, label, default in _jt9_field_defs:
            row_w = QtWidgets.QWidget()
            row_h = QtWidgets.QHBoxLayout(row_w)
            row_h.setContentsMargins(0, 0, 0, 0)
            row_h.setSpacing(4)
            lbl = QtWidgets.QLabel(label)
            lbl.setFont(_mono11)
            lbl.setMinimumWidth(120)
            edit = QtWidgets.QLineEdit(default)
            edit.setFont(_mono11)
            edit.setFixedWidth(56)
            self._jt9_fields[name] = edit
            row_h.addWidget(lbl)
            row_h.addWidget(edit)
            ctrl_vbox.addWidget(row_w)

        args_reset_btn = QtWidgets.QPushButton("Reset jt9 args")
        def _reset_jt9():
            self._jt9_fields['ftol'].setText(str(_JT9_FTOL_ANALYSIS))
            self._jt9_fields['depth'].setText(str(_JT9_DEPTH))
        args_reset_btn.clicked.connect(_reset_jt9)
        ctrl_vbox.addWidget(args_reset_btn)
        ctrl_vbox.addStretch(1)

        right_col.addWidget(ctrl_pane)
        right_col.setSizes([400, 300])

    def _restore_settings(self):
        """Restore window geometry, slider values, and splitter positions from QSettings."""
        s = self._SETTINGS
        geom = s.value('analysis_window_geometry')
        if geom is not None:
            self.restoreGeometry(geom)
        for attr, key in (
            ('_main_h',      'analysis_main_h_state'),
            # Bumped to _v2 (2026-05-29) when rows were reordered to
            # audio/sq_det/TFMF/env/ift/IQ.  Restoring a pre-reorder state
            # squashed the new top row (audio) to near-zero height because
            # the old state had IQ spec at index 0 with a small stretch.
            ('_rows_vsplit', 'analysis_rows_vsplit_state_v3'),
            ('_right_col',   'analysis_right_col_state'),
        ):
            state = s.value(key)
            if state is not None:
                getattr(self, attr).restoreState(state)
        try:
            self._vmin_slider.setValue(int(s.value('analysis_vmin', -110)))
            self._vmax_slider.setValue(int(s.value('analysis_vmax', -70)))
            self._det_vmin_slider.setValue(int(s.value('analysis_det_vmin', 0)))
            self._det_vmax_slider.setValue(int(s.value('analysis_det_vmax', 15)))
            self._audio_vmin_slider.setValue(int(s.value('analysis_audio_vmin_v3', -15)))
            self._audio_vmax_slider.setValue(int(s.value('analysis_audio_vmax_v3', 20)))
            from ...decode.msk144_detection import _JT9_FTOL_ANALYSIS, _JT9_DEPTH
            self._jt9_fields['ftol'].setText(str(int(s.value('analysis_jt9_ftol', _JT9_FTOL_ANALYSIS))))
            self._jt9_fields['depth'].setText(str(int(s.value('analysis_jt9_depth', _JT9_DEPTH))))
        except (TypeError, ValueError):
            pass   # leave defaults if settings are malformed

    def _save_settings(self):
        """Persist window geometry, slider values, and splitter positions to QSettings."""
        s = self._SETTINGS
        s.setValue('analysis_window_geometry', self.saveGeometry())
        s.setValue('analysis_main_h_state',      self._main_h.saveState())
        s.setValue('analysis_rows_vsplit_state_v3',  self._rows_vsplit.saveState())
        s.setValue('analysis_right_col_state',    self._right_col.saveState())
        s.setValue('analysis_vmin',         self._vmin_slider.value())
        s.setValue('analysis_vmax',         self._vmax_slider.value())
        s.setValue('analysis_det_vmin',     self._det_vmin_slider.value())
        s.setValue('analysis_det_vmax',     self._det_vmax_slider.value())
        s.setValue('analysis_audio_vmin_v3', self._audio_vmin_slider.value())
        s.setValue('analysis_audio_vmax_v3', self._audio_vmax_slider.value())
        s.setValue('analysis_jt9_ftol',      self._jt9_fields['ftol'].text().strip())
        s.setValue('analysis_jt9_depth',     self._jt9_fields['depth'].text().strip())
