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
"""Analysis Window drawing: the spectrogram, heatmaps, epoch row, TFMF dots, audio spectrogram and info bars.
"""

import numpy as np
from PyQt5 import QtCore
import pyqtgraph as pg
from .compute import _audio_spectrogram, _wav_start_within_period


class _RenderMixin:
    """Analysis Window drawing: the spectrogram, heatmaps, epoch row, TFMF dots, audio spectrogram and info bars."""

    def _render(self, results: dict):
        meta      = results['meta']
        spec      = results['spectrogram_data']      # (max_history, fft_size)
        spec_v    = results.get('spectrogram_data_v')
        _hm       = results['ch_snr_history']         # (N_SNR_HIST, N_CH)
        _hm_v     = results.get('ch_snr_history_v')
        dual      = bool(results.get('dual_pol', False))
        markers   = results['jt9_markers']
        _blanked  = results['blanked_times_s']
        duration  = float(results['duration_secs'])
        rate      = int(meta.get('sample_rate', 48000))
        fc_mhz    = float(meta.get('center_freq_mhz', 50.260))

        vmin = self._vmin_slider.value()
        vmax = self._vmax_slider.value()

        # Show/hide V panes based on dual-pol; grow window on first dual-pol load.
        _prev_dual = getattr(self, '_dual_shown', None)
        if dual:
            if not self._spec_plot_v.isVisible():
                self._spec_plot_v.show()
            if not self._det_plot_v.isVisible():
                self._det_plot_v.show()
            if not self._tfmf_plot_v.isVisible():
                self._tfmf_plot_v.show()
            # H pane: hide time axis (V pane below has it)
            self._spec_plot.getAxis('bottom').hide()
            self._det_plot.getAxis('bottom').hide()
            self._tfmf_plot.getAxis('bottom').hide()
            # On transition to dual-pol: grow window height and equalize H/V splits.
            if not _prev_dual:
                self._dual_shown = True
                new_h = max(self.height(), int(self.height() * 1.5), 1100)
                self.resize(self.width(), new_h)
                # Give H and V equal space in each inner splitter.
                # Defer until the event loop has processed the resize — calling
                # setSizes immediately reads pre-resize heights and halves H.
                def _equalize():
                    for spl in (self._row0_specs, self._row_tfmf_specs,
                                 self._row1_hms):
                        spl.setSizes([10000, 10000])   # equal large values → 50/50
                QtCore.QTimer.singleShot(0, _equalize)
        else:
            self._dual_shown = False
            self._spec_plot_v.hide()
            self._det_plot_v.hide()
            self._tfmf_plot_v.hide()
            self._spec_plot.getAxis('bottom').show()
            self._det_plot.getAxis('bottom').show()
            self._tfmf_plot.getAxis('bottom').show()

        # ── Spectrogram image ─────────────────────────────────────────────────
        # Y axis: frequency offset in kHz, ±rate/2 kHz.  For audio-burst
        # sources (a 12 kHz mono WAV Hilbert+upsampled here) the only
        # physical content sits in 0..3 kHz; zoom in so the operator can
        # actually see it rather than a sliver in the middle of ±24 kHz.
        _is_audio = bool(results.get('source_was_audio'))
        half_rate_khz = rate / 2000.0    # e.g. 24.0 kHz for 48 kHz

        # Time-axis offset to put the X axis in "time within 15-s period"
        # coordinates: t=0 is the WSJT period start (the :00/:15/:30/:45
        # boundary that contains this burst), not the WAV start.
        #
        # Preferred source: launches.jsonl t_sec — sub-second precise.  The
        # filename-derived path (HHMMSS rounded to integer) loses up to
        # 1 s of precision, which manifested as a visible ~0.7 s shift of
        # the detection-time line vs the actual burst (the fractional part
        # of t_sec gets dropped).  Use the matched launch entry if found.
        _lentry = getattr(self, '_launch_entry', None)
        _t_offset = None
        if _is_audio:
            if _lentry is not None and _lentry.get('t_sec') is not None:
                _pre = 0.6 if float(duration) < 2.5 else 1.6
                try:
                    _t_offset = float(_lentry['t_sec']) - _pre
                except (TypeError, ValueError):
                    _t_offset = None
            if _t_offset is None:
                _t_offset = _wav_start_within_period(self._wav_path, float(duration))
        if _t_offset is None:
            _t_offset = 0.0
        self._t_offset = _t_offset

        # X axis spans the WAV duration in period-time coords.  No upper
        # cap — both burst saves (~1.9/2.9 s) and full WSJT-X period saves
        # (15 s) should render at their natural extent.
        _x_lo  = float(_t_offset)
        _x_hi  = float(_t_offset) + float(duration)
        _x_default = _x_hi - _x_lo
        self._x_min = _x_lo
        self._x_max = _x_hi

        def _trim_valid(arr, idle: float = 0.0):
            """Return the leading slice of ``arr`` along axis 0 that contains
            rows the engine actually wrote.  ``spec_staging`` is initialised
            to **-130.0** (dB) and ``_ch_snr_history`` to **-999.0** by
            Engine.__init__; pre-fix this function checked != 0 and treated
            every initial-sentinel row as populated, leaving the actual data
            squashed into the leftmost ~20 % of the plot width on a 2.9-s
            burst sitting in a 15-s-period buffer."""
            n_rows = arr.shape[0]
            flat = arr.reshape(n_rows, -1)
            is_idle_row = np.all(np.abs(flat - idle) < 0.01, axis=1)
            nz = ~is_idle_row
            if not nz.any():
                return arr
            last = int(np.where(nz)[0].max()) + 1
            return arr[:last]

        def _set_spec(plot, img, arr):
            # Keep the full freq resolution (was [:, ::4] — that quartered the
            # display freq bins to 93.75 Hz/bin and made the audio band look
            # blocky).  Time resolution is set by the engine FFT hop (1024 sa
            # at 48 kHz = 21.3 ms / row) — to refine time, repeat each row
            # _rep cols wide so the image stretches smoothly to the plot
            # width rather than rendering as fat blocks.
            arr_v = _trim_valid(arr, idle=-130.0)
            n_t = arr_v.shape[0]
            _dw  = max(plot.width(), 1)
            _rep = max(1, -(-_dw // n_t))
            img.setImage(np.repeat(arr_v, _rep, axis=0),
                         autoLevels=False, levels=[vmin, vmax])
            # Map the image's full time extent to [0, t_filled] where
            # t_filled = n_t * hop / rate is the audio time actually covered
            # by the FFT rows that got written.  Using ``duration`` here
            # would stretch e.g. 134 FFT rows of a 2.86-s audio span across
            # the 2.9-s plot, putting the data at the wrong x positions and
            # making the IQ spec drift relative to TFMF below.
            hop = 1024   # engine FFT hop at 48 kHz (fft_size // 2)
            t_filled = n_t * hop / float(rate)
            img.setRect(QtCore.QRectF(_t_offset, -half_rate_khz,
                                       t_filled, 2 * half_rate_khz))
            plot.setXRange(_x_lo, _x_hi, padding=0)
            if _is_audio:
                plot.setYRange(0, 3, padding=0)             # audio band only
            else:
                plot.setYRange(-half_rate_khz, half_rate_khz, padding=0)
            # Defensive: re-disable auto in case the operator toggled X-Auto
            # / Y-Auto from the right-click menu — otherwise pyqtgraph would
            # immediately auto-fit and undo the setXRange above.
            plot.getViewBox().disableAutoRange()

        # Top wideband-IQ spec stays visible for all source types — it's the
        # primary, consistent (time, freq) view across captures.  Operator
        # decision 2026-05-29: prefer one consistent IQ-based view at the
        # top over a separate 12 kHz audio spectrogram at the bottom (the
        # latter is dropped — see ``_audio_plot.hide()`` below).
        _set_spec(self._spec_plot, self._spec_img, spec)
        if dual and spec_v is not None:
            _set_spec(self._spec_plot_v, self._spec_img_v, spec_v)

        # Blanker overlay disabled in the analysis window: for bursty audio
        # the blanker fires many times per second (often dozens of strokes
        # inside the burst envelope), and with semi-transparent red those
        # overlapping strokes painted a continuous dull-red band across
        # 0–0.6 s that hid the spectrogram beneath.  The blanker is a
        # diagnostic for live runs; in a forensic single-burst view it just
        # obscures the signal we're trying to inspect.
        self._blank_bars.setData(x=[], y=[])

        # ── sq_det squared-signal spectrogram (replaces the channel-SNR HM) ─
        # The image's freq axis is the FULL spectrum from the squared-spec
        # function (0..rate/2 for real input, ±rate/2 for complex IQ); the
        # display viewbox zooms to 0..6 kHz where the squared MSK144 tones
        # actually sit (2·(fc±500) = 2000 and 4000 Hz for fc=1500).
        _sq_db    = results.get('sq_spec_db')
        _sq_freq  = results.get('sq_spec_freq_hz')
        _sq_t     = results.get('sq_spec_time_s')
        _dlvl     = [self._det_vmin_slider.value(), self._det_vmax_slider.value()]

        def _set_sq_spec(plot, img, spec_db, freq_hz_axis, t_arr):
            if spec_db is None or spec_db.size == 0 or freq_hz_axis is None:
                img.setImage(np.zeros((1, 1), dtype=np.float32),
                             autoLevels=False, levels=_dlvl)
                return
            # Display freq axis in kHz; rect spans the actual freq range.
            f_lo_khz = float(freq_hz_axis[0])  / 1000.0
            f_hi_khz = float(freq_hz_axis[-1]) / 1000.0
            n_t, n_f = spec_db.shape
            # Per-bin pct25 normalization (same convention TFMF uses below).
            # Each frequency column gets its own noise reference computed
            # across time, so silent bins and busy-bins both end up at "0 dB
            # above own noise floor" — producing a smooth gradient that the
            # 0..50 dB sliders can render as useful contrast.  The earlier
            # global-pct25 form gave a bimodal display: the squared-FFT
            # epsilon floor (1e-20 → −200 dB) dominated the global pct25,
            # leaving the actual noise/signal continuum collapsed into the
            # all-black or all-white extremes the operator was seeing.
            _clipped = np.maximum(spec_db, -130.0).astype(np.float32)
            _bin_ref = np.percentile(_clipped, 25, axis=0).astype(np.float32)
            spec_db_norm = (_clipped - _bin_ref[None, :])
            _dw  = max(plot.width(), 1)
            _rep = max(1, -(-_dw // n_t))
            img.setImage(np.repeat(spec_db_norm, _rep, axis=0),
                         autoLevels=False, levels=_dlvl)
            # Honest time scale: each FFT column is placed at its center
            # time t_arr[k], and the image spans the half-stride margins
            # on either side.  Previous code placed col-0 at x=0 and col
            # n-1 at x=t_arr[-1] — that compressed the data by one stride
            # and shifted everything left by ~9 ms.  Live ch_detect_img
            # uses the same convention (rect spans the actual buffer
            # extent, see displays.py:392).  For an msk144spd run on a
            # 1.9-s WAV: t_arr[0]=36 ms, t_arr[-1]=1.854 s, stride=18 ms,
            # so the image now spans 27 ms .. 1.863 s — the genuine
            # time extent of the FFT windows that produced this data.
            if t_arr is not None and len(t_arr) > 1:
                stride_s = float(t_arr[1] - t_arr[0])
            else:
                stride_s = 0.018   # WSJT-X msk144spd default stride at 12 kHz
            t_left  = float(t_arr[0]) - stride_s / 2.0
            t_width = stride_s * float(n_t)
            img.setRect(QtCore.QRectF(_t_offset + t_left, f_lo_khz,
                                       t_width, f_hi_khz - f_lo_khz))
            plot.setXRange(_x_lo, _x_hi, padding=0)
            plot.setYRange(0, 6, padding=0)   # 0..6 kHz audio (squared band)
            plot.getViewBox().disableAutoRange()

        _set_sq_spec(self._det_plot, self._det_img, _sq_db, _sq_freq, _sq_t)
        if dual:
            _set_sq_spec(self._det_plot_v, self._det_img_v, _sq_db, _sq_freq, _sq_t)

        # ── TFMF surface (H, optionally V) ────────────────────────────────────
        # _tfmf_surface_* is (n_windows, n_freq_bins) float32 SNR-dB; axis 0
        # is time (col-major image → X axis), axis 1 is freq fftshifted (DC
        # in middle).  ±24 kHz on the 48 kHz IQ.
        from ...processing import (_TFMF_FREQ_MIN_KHZ as _TF_F_MIN,
                                  _TFMF_FREQ_SPAN_KHZ as _TF_F_SPAN,
                                  _TFMF_DISP_STRIDE as _TF_STRIDE,
                                  _TFMF_DISP_FS_HZ as _TF_FS)
        _tfmf_lvl = [self._tfmf_vmin_slider.value(), self._tfmf_vmax_slider.value()]
        _tfmf_pan_offset_khz = (50.260 - fc_mhz) * 1000.0  # 0 when fc_mhz IS calling
        # NB: AnalysisEngine sets center_freq_mhz to the calling freq, so the
        # TFMF freq axis (relative to pan centre) lines up with the call-freq
        # offset axis here.  No further translation needed for the rect.

        def _set_tfmf(plot, img, scatter, surf, cands):
            if surf is None:
                img.setImage(np.zeros((1, 1), dtype=np.float32),
                             autoLevels=False, levels=_tfmf_lvl)
                scatter.setData(x=[], y=[])
                return
            n_win = surf.shape[0]
            t_span = n_win * _TF_STRIDE / _TF_FS
            _rect = QtCore.QRectF(_t_offset, _TF_F_MIN, t_span, _TF_F_SPAN)
            img.setImage(surf, autoLevels=False, levels=_tfmf_lvl)
            img.setRect(_rect)
            plot.setXRange(_x_lo, _x_hi, padding=0)
            if _is_audio:
                # Same audio-band zoom as the IQ spectrogram for visual
                # alignment.  The image still extends across ±24 kHz; the
                # viewbox just shows the 0–3 kHz slice.
                plot.setYRange(0, 3, padding=0)
            else:
                plot.setYRange(_TF_F_MIN - 0.5, _TF_F_MIN + _TF_F_SPAN + 0.5,
                                padding=0)
            plot.getViewBox().disableAutoRange()
            if cands:
                scatter.setData(x=[c.time_s + _t_offset for c in cands],
                                y=[c.freq_hz / 1000.0 for c in cands])
            else:
                scatter.setData(x=[], y=[])

        _set_tfmf(self._tfmf_plot, self._tfmf_img, self._tfmf_scatter,
                   results.get('tfmf_surface_h'), results.get('tfmf_candidates_h', []))
        if dual:
            _set_tfmf(self._tfmf_plot_v, self._tfmf_img_v, self._tfmf_scatter_v,
                       results.get('tfmf_surface_v'), results.get('tfmf_candidates_v', []))

        # ── Freq-vs-time + envelope traces (derived from TFMF surface) ─────
        _ift_f   = results.get('inst_freq_audio')
        _ift_t   = results.get('inst_freq_t')
        _env_db  = results.get('env_db')
        if _ift_f is not None and _ift_t is not None and _ift_t.size > 0:
            # Envelope (top sub-plot).  Y fixed 0..25 dB — covers the
            # interesting range (17.3 dB threshold visible, room above it
            # for strong-burst peaks) without auto-fit-driven re-zoom that
            # made cross-burst comparisons hard.
            self._env_curve.setData(_ift_t + _t_offset, _env_db)
            self._env_plot.setXRange(_x_lo, _x_hi, padding=0)
            # Y range comes from the env Y sliders (operator-adjustable on
            # the right of row 4-5).  Default 0..25 dB at slider construction
            # time covers the 17.3 dB TFMF threshold + room above.
            self._env_plot.setYRange(self._env_ymin_slider.value(),
                                     self._env_ymax_slider.value(),
                                     padding=0)
            self._env_plot.getViewBox().disableAutoRange()

            # Three-tier classification driven by the two Thresh-dB sliders
            # on the right of rows 4-5.  See _reclassify_ift_dots for the
            # bucket math; this just calls into it.
            self._reclassify_ift_dots()
            self._ift_plot.setXRange(_x_lo, _x_hi, padding=0)
            # Y range fixed at 0..3 kHz (MSK144 audio carrier band).
            self._ift_plot.setYRange(0, 3, padding=0)
            self._ift_plot.getViewBox().disableAutoRange()
        else:
            self._env_curve.setData([], [])
            self._ift_scatter_sub.setData(x=[], y=[])
            self._ift_scatter_burst.setData(x=[], y=[])
            self._ift_scatter_strong.setData(x=[], y=[])
            self._ift_chain_line.setData(x=[], y=[])

        # ── Audio spectrogram (row 1, audio-burst mode) ───────────────────
        # Reinstated 2026-05-29 with the new row order: audio spec is now
        # the TOP row, computed from the NATIVE 12 kHz mono audio (no
        # Hilbert/resample), per-bin pct25 normalised, displayed 0..6 kHz.
        # For 48 kHz IQ captures (no native_audio in meta), leave the
        # audio panel empty — the wideband IQ spec (row 6) takes its place
        # and that branch is what 48 kHz captures should look at.
        _native_audio    = results.get('native_audio')
        _native_audio_sr = results.get('native_audio_sr')
        if _native_audio is not None and _native_audio_sr:
            self._show_audio_spectrogram(np.asarray(_native_audio, dtype=np.float32))
        else:
            self._audio_img.setImage(np.zeros((1, 1), dtype=np.float32),
                                      autoLevels=False,
                                      levels=[self._audio_vmin_slider.value(),
                                              self._audio_vmax_slider.value()])

        # Show audio-spec (row 1) for audio-burst sources, hide the IQ spec
        # (row 0 → repositioned to bottom by the setup_ui reorder).  When a
        # true 48 kHz IQ capture arrives, swap which row container is shown.
        # V scaffolding stays inside whichever row is visible so future
        # dual-pol captures can light it up.
        if _is_audio:
            self._row_iq_spec.hide()
            self._row_audio_spec.show()
        else:
            self._row_iq_spec.show()
            self._row_audio_spec.hide()

        # ── Row 6: sync frame phase + (eventually) coherence ──────────────
        # Computed from TFMF candidates' refined sync onset.  Each candidate
        # has a sub-sample-refined sample index that, mod NSPM_48k, gives
        # the frame-phase fingerprint — constant across frames from a
        # single transmitter, scrambled across stations.
        self._render_epoch_row()

        # ── Marker circles ────────────────────────────────────────────────────
        r_y = 2.5   # kHz radius
        px_x, px_y = self._det_plot.getViewBox().viewPixelSize()
        r_x = r_y * (px_x / px_y) if px_y > 0 else r_y * 0.1
        theta = np.linspace(0, 2 * np.pi, 33)

        def _circle_path(mlist):
            xs, ys = [], []
            for m in mlist:
                xs.append(m.get('t', 0.0)        + r_x * np.cos(theta))
                ys.append(m.get('freq_khz', 0.0) + r_y * np.sin(theta))
                xs.append([np.nan])
                ys.append([np.nan])
            return np.concatenate(xs), np.concatenate(ys)

        def _split_pol(mlist):
            """Split markers to H or V pane.

            Primary: theta_deg >= 45° → V (polarization search result).
            Fallback when theta_deg is None: det_pol == 'v' → V (detecting channel).
            """
            h, v = [], []
            for m in mlist:
                th = m.get('theta_deg')
                if dual and th is not None:
                    (v if th >= 45.0 else h).append(m)
                elif dual and m.get('det_pol') == 'v':
                    v.append(m)
                else:
                    h.append(m)
            return h, v

        decoded    = [m for m in markers if m.get('outcome') == 'decoded']
        no_decode  = [m for m in markers if m.get('outcome') in
                      ('no_decode', 'timeout', 'error', 'launched')]
        dec_h,  dec_v  = _split_pol(decoded)
        nod_h,  nod_v  = _split_pol(no_decode)

        # Clear the green/orange marker curves on the sq_det row.  Their
        # ``freq_khz`` is "dial offset from calling" (where 0 = the
        # calling-freq channel), inherited from the channel-SNR HM layout.
        # That coordinate doesn't align with the squared-spec Y axis here
        # (which is 2·audio_carrier kHz; signal at audio 1.5 kHz lives at
        # 3 kHz, not 0).  Leave the curves empty until we rewire the marker
        # freq to squared-spec coordinates.
        for curve in (self._det_curve_green, self._det_curve_orange):
            curve.setData(x=[], y=[])
        if dual:
            for curve in (self._det_curve_green_v, self._det_curve_orange_v):
                curve.setData(x=[], y=[])

    def _render_epoch_row(self):
        """Populate row 6 with one dot per TFMF candidate.

        Each candidate exposes a sub-stride-refined sync onset:
            refined_sample = c.time_sample - N//2 + c.sample_epoch_offset_samples
        Y = ``refined_sample % NSPM_48k`` (converted to ms; range 0..72).
        Same-station candidates cluster at one Y (their per-path delay is
        constant within a 15-s period); different stations land at
        different Ys.  Color (currently SNR; coherence added next pass)
        separates real-signal dots from threshold-edge noise candidates.

        Operator sliders (SNR threshold + coherence threshold) gate which
        candidates render.  Coherence not yet computed per-candidate, so
        the coherence threshold is a no-op for now (placeholder UI).
        """
        r = self._results or {}
        cands = r.get('tfmf_candidates_h') or []
        if not cands:
            self._epoch_scatter.setData(x=[], y=[])
            return
        # TFMF constants — N (template length) = 1536; NSPM at 48 kHz = 864*4.
        from ...processing import _TFMF_DISP_FS_HZ as _FS
        NSPM_48K = 864 * 4
        N_TPL    = 1536
        snr_thr_db   = float(self._epoch_snr_thresh.value())
        coh_thr_pct  = float(self._epoch_coh_thresh.value())  # 0..100 → 0..1
        coh_thr      = coh_thr_pct / 100.0
        t_offset     = float(getattr(self, '_t_offset', 0.0))
        coh_list     = getattr(self, '_cand_coherences', [None] * len(cands))
        # Build the scatter spots — one per candidate that passes both
        # SNR and coherence thresholds.  Color by COHERENCE (the actual
        # noise-vs-signal discriminator), size by SNR.
        spots = []
        for i, c in enumerate(cands):
            if float(c.snr_db) < snr_thr_db:
                continue
            coh = coh_list[i] if i < len(coh_list) else None
            if coh is not None and coh < coh_thr:
                continue
            refined = (int(c.time_sample) - N_TPL // 2
                       + float(c.sample_epoch_offset_samples))
            frame_phase_samples = refined % NSPM_48K
            frame_phase_ms = frame_phase_samples / _FS * 1000.0
            x = float(c.time_s) + t_offset
            # Coherence → brush color.  Grey-orange (low, ≈ noise) →
            # bright green (high, ≈ real MSK144).  Equal luminance match
            # to the in-burst green used on row 5.  Unknown coh → grey.
            if coh is None:
                br = pg.mkBrush(160, 160, 160, 180)
            else:
                _n = max(0.0, min(1.0, (coh - 0.2) / 0.7))   # map 0.2..0.9 → 0..1
                r8 = int(220 - _n * (220 - 60))    # 220 → 60
                g8 = int(160 + _n * (220 - 160))   # 160 → 220
                b8 = int(80  + _n * (80  - 80))    # 80
                br = pg.mkBrush(r8, g8, b8, 220)
            # Size → SNR (small near threshold, large for strong).
            _ns = max(0.0, min(1.0, (float(c.snr_db) - 17.0) / 23.0))
            size = 5 + int(_ns * 7)   # 5 (threshold) .. 12 (40+ dB)
            spots.append({
                'pos':   (x, frame_phase_ms),
                'brush': br,
                'size':  size,
            })
        self._epoch_scatter.setData(spots=spots)

        # Live-detector cross marker — from launches.jsonl entry if present.
        # X = t_sec (period-time, no offset adjustment — already absolute).
        # Y = sync_t_sample_h / 12 ms  (channelizer is at 12 kHz, so the
        #     sample-domain peak index in [0, NSPM=864) directly converts
        #     to a 0..72 ms frame phase via /12000 × 1000).
        # Fill color reflects live sync_phase_coherence_h (same colormap
        # as the TFMF dots so visual comparison is direct).
        le = getattr(self, '_launch_entry', None)
        if le is not None:
            try:
                _lt   = float(le.get('t_sec'))
                _lsmp = float(le.get('sync_t_sample_h'))
                _lcoh = le.get('sync_phase_coherence_h')
                _lphase_ms = _lsmp / 12.0
                if _lcoh is None:
                    _br = pg.mkBrush(160, 160, 160, 0)   # outline only
                else:
                    _nc = max(0.0, min(1.0, (float(_lcoh) - 0.2) / 0.7))
                    r8 = int(220 - _nc * (220 - 60))
                    g8 = int(160 + _nc * (220 - 160))
                    b8 = 80
                    _br = pg.mkBrush(r8, g8, b8, 200)
                self._epoch_live_marker.setData(
                    [{'pos': (_lt, _lphase_ms), 'brush': _br, 'size': 18}])
            except (TypeError, ValueError):
                self._epoch_live_marker.setData([])
        else:
            self._epoch_live_marker.setData([])

        self._epoch_plot.setXRange(self._x_min, self._x_max, padding=0)
        self._epoch_plot.setYRange(0, 72, padding=0)
        self._epoch_plot.getViewBox().disableAutoRange()

    def _reclassify_ift_dots(self):
        """Bucket the TFMF peak-freq scatter dots into three colors based on
        the operator's two threshold sliders.  Reads ift_t / ift_f / env_db
        from the most-recent results dict; freq is converted Hz → kHz so the
        Y axis stays consistent with the other rows' kHz convention."""
        r = self._results or {}
        _t   = r.get('inst_freq_t')
        _f   = r.get('inst_freq_audio')
        _env = r.get('env_db')
        if _t is None or _f is None or _env is None or _t.size == 0:
            self._ift_scatter_sub.setData(x=[], y=[])
            self._ift_scatter_burst.setData(x=[], y=[])
            self._ift_scatter_strong.setData(x=[], y=[])
            self._ift_chain_line.setData(x=[], y=[])
            return
        lo = float(self._ift_thresh_low.value())
        hi = float(self._ift_thresh_high.value())
        if hi < lo:
            hi = lo   # defensive: high slider crossed below low
        f_khz = _f / 1000.0   # all vertical axes in kHz
        # Apply the period-time offset to the X coords (same convention
        # the other rows use).  _t_offset is set in _render.
        _t_disp = _t + getattr(self, '_t_offset', 0.0)
        is_sub    = _env <  lo
        is_strong = _env >= hi
        is_mid    = ~is_sub & ~is_strong
        self._ift_scatter_sub.setData   (x=_t_disp[is_sub],    y=f_khz[is_sub])
        self._ift_scatter_burst.setData (x=_t_disp[is_mid],    y=f_khz[is_mid])
        self._ift_scatter_strong.setData(x=_t_disp[is_strong], y=f_khz[is_strong])
        # Chain line through above-threshold dots (mid + strong).  NaN at
        # sub-threshold positions → pyqtgraph breaks the line over gaps
        # (connect='finite').  Same convention as the matplotlib 'o-' plot
        # in freqtime_*.png reference figure.
        _above = is_mid | is_strong
        _y_chain = np.where(_above, f_khz, np.nan).astype(np.float32)
        self._ift_chain_line.setData(x=_t_disp, y=_y_chain)

    def _show_audio_spectrogram(self, audio: np.ndarray, label: str = ""):
        """Compute and display 12 kHz audio spectrogram in the audio panel."""
        spec = _audio_spectrogram(audio.astype(np.float32))   # (n_frames, n_bins)
        print(f"[audio spec] shape={spec.shape}  min={spec.min():.1f}  max={spec.max():.1f}  "
              f"mean={spec.mean():.1f}  median={float(np.median(spec)):.1f}  dBNF", flush=True)
        n_frames, n_bins = spec.shape
        _DECODE_RATE = 12000
        win_size, hop = 256, 128
        duration = (n_frames * hop + win_size) / _DECODE_RATE
        # Each rfft bin k has center frequency k × (fs/win_size).
        # setRect must place pixel k center at that frequency; shifting y0 by
        # -bin_hz/2 achieves this: center of pixel k = -bin_hz/2 + (k+0.5)*bin_hz = k*bin_hz.
        bin_hz   = _DECODE_RATE / win_size          # 46.875 Hz per bin
        rect_h   = n_bins * bin_hz                  # 129 × 46.875 = 6046.875 Hz
        vmin = self._audio_vmin_slider.value()
        vmax = self._audio_vmax_slider.value()
        self._audio_img.setImage(spec, autoLevels=False, levels=[vmin, vmax])
        # Image rect is in kHz on the Y axis (matches the operator's request
        # 2026-05-29: all vertical axes in kHz for uniformity).
        bin_khz = bin_hz / 1000.0
        rect_h_khz = rect_h / 1000.0
        # Apply the period-time offset (set in _render) so the audio image
        # lands at the same X coords as the other rows.  Falls back to 0
        # for cases where _t_offset hasn't been set yet (e.g. manual-decode
        # click before any _render has run).
        _t_off = getattr(self, '_t_offset', 0.0)
        self._audio_img.setRect(QtCore.QRectF(_t_off, -bin_khz / 2.0,
                                              duration, rect_h_khz))
        _x_lo = getattr(self, '_x_min', _t_off)
        _x_hi = getattr(self, '_x_max', _t_off + duration)
        self._audio_plot.setXRange(_x_lo, _x_hi, padding=0)
        self._audio_plot.setYRange(0, 3, padding=0)
        self._audio_plot.getViewBox().disableAutoRange()
        if label:
            self._audio_plot.setTitle(f"12 kHz Audio Spectrogram  —  {label}")

        # Tone spectrum: max dB above noise floor across all time frames, per bin.
        # Using max (not mean) highlights the brief ping peaks over the noise baseline.
        power_lin = 10.0 ** (spec / 10.0)           # linear power (n_frames, n_bins)
        tone_db   = 10.0 * np.log10(np.sum(power_lin, axis=0))  # integrated over all frames
        freq_axis = np.arange(n_bins) * bin_hz      # bin k center = k × bin_hz
        self._tone_curve.setData(x=tone_db, y=freq_axis)
        self._tone_plot.setXRange(float(np.min(tone_db)), float(np.max(tone_db)), padding=0.05)

    def _update_info_bar(self, meta: dict, detections):
        src      = meta.get('source', 'unknown')
        dur      = meta.get('duration_secs', 0.0)
        fc_mhz   = meta.get('center_freq_mhz', 0.0)
        ts       = meta.get('timestamp_utc', '')[:19].replace('T', ' ')
        det_str  = f"  |  detections: {detections}" if detections is not None else ""
        self._info_label.setText(
            f"{self._wav_path.name}   source: {src}   {ts} UTC   "
            f"fc: {fc_mhz:.4f} MHz   duration: {dur:.1f} s{det_str}"
        )

    def _update_launch_info_bar(self):
        """Render the matched launches.jsonl entry's key metrics into the
        second info row.  Hidden when no match (test WAVs, manually-loaded
        captures not from the live runtime, etc.).  Also positions the
        per-plot detection-time vertical lines."""
        r = getattr(self, '_launch_entry', None)
        if not r:
            self._launch_info_label.setVisible(False)
            for _ln in getattr(self, '_det_time_lines', ()):
                _ln.setVisible(False)
            return
        # Place the detection-time marker at the live runtime's t_sec
        # (already in within-15-s-period coordinates).  Same coordinate
        # system as the plots after the period-time offset applied in
        # _render, so a single x value works for all five plots.
        try:
            _t_det = float(r.get('t_sec'))
        except (TypeError, ValueError):
            _t_det = None
        for _ln in getattr(self, '_det_time_lines', ()):
            if _t_det is not None:
                _ln.setPos(_t_det)
                _ln.setVisible(True)
            else:
                _ln.setVisible(False)
        def _f(key, fmt='%.2f', default='—'):
            v = r.get(key)
            if v is None:
                return default
            try:
                return fmt % float(v)
            except (TypeError, ValueError):
                return str(v)
        parts = [
            f"LIVE   t={_f('t_sec', '%5.2f')}s",
            f"radio={_f('radio_khz', '%.1f')}kHz",
            f"ch={r.get('ch_signed', '—')}",
            f"src={r.get('det_source', '—')}",
            f"outcome={r.get('outcome', '—')}",
            f"sq={_f('sq_metric_db_h', '%.1f')}dB",
            f"sync={_f('sync_metric_db_h', '%.1f')}dB",
            f"pair={_f('pair_metric_db_h', '%.1f')}dB",
            f"coh={_f('sync_phase_coherence_h', '%.2f')}",
            f"fc_off={_f('sync_freq_offset_hz_h', '%+.1f')}Hz",
            f"clust={r.get('n_cluster_chan', '—')}ch",
            f"jt9_snr={_f('jt9_snr_db', '%+d')}",
        ]
        self._launch_info_label.setText("  ".join(parts))
        self._launch_info_label.setVisible(True)
