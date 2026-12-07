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
"""Analysis Window decoding: the replay decode queue, manual decodes on click, and candidate coherence.
"""

import numpy as np
from PyQt5 import QtCore, QtWidgets
from ..displays import _align_msk144_message


class _DecodeMixin:
    """Analysis Window decoding: the replay decode queue, manual decodes on click, and candidate coherence."""

    def _drain_decode_queue(self):
        """Poll engine decode queue; update marker outcomes and redraw circles."""
        from PyQt5.QtGui import QColor
        if self._engine is None or self._results is None:
            if self._drain_timer:
                self._drain_timer.stop()
            return

        markers      = self._results.get('jt9_markers', [])
        marker_by_id = {m['id']: m for m in markers}
        dq           = self._engine._decode_queue
        changed      = False
        meta         = self._results['meta']
        fc_mhz       = float(meta.get('center_freq_mhz', 50.260))

        while not dq.empty():
            try:
                result = dq.get_nowait()
            except Exception:
                break
            mid = result.get('marker_id', -1)
            if mid in marker_by_id:
                m       = marker_by_id[mid]
                outcome = result.get('outcome', 'no_decode')
                # Store audio on marker so heatmap click can display it later.
                if result.get('audio') is not None:
                    m['audio'] = result['audio']
                # theta_deg is always available (computed before jt9 runs).
                if result.get('theta_deg') is not None:
                    m['theta_deg'] = result.get('theta_deg')
                if outcome == 'decoded' or result.get('decoded'):
                    m['outcome']   = 'decoded'
                    m['decoded']   = True
                    m['message']   = result.get('message')
                    # Add to decode list
                    t_s      = m.get('t', 0.0)
                    freq_khz = m.get('freq_khz', 0.0)
                    radio_mhz = fc_mhz + (freq_khz / 1000.0)
                    _th = m.get('theta_deg')
                    _th_str = f"{_th:4.0f}°" if _th is not None else "   —"
                    item = QtWidgets.QListWidgetItem(
                        f"  {t_s:5.1f}   {radio_mhz * 1000:9.3f}   {'?':>6}   {_th_str}  {_align_msk144_message(m['message'] or '')}"
                    )
                    item.setForeground(QColor('#80ff80'))
                    item.setData(QtCore.Qt.UserRole, result)
                    self._decode_list.addItem(item)
                else:
                    m['outcome'] = outcome
                self._n_pending = max(0, self._n_pending - 1)
                changed = True

        if changed:
            self._render(self._results)
        self._update_status()

        if self._n_pending <= 0:
            if self._drain_timer:
                self._drain_timer.stop()

    def _trigger_decode(self, fc_hz: float, t_s: float, force_v: bool = False):
        """Common decode trigger used by both spectrogram and heatmap clicks.

        force_v=True means the user clicked on the V pane; the result circle
        will appear on the V heatmap regardless of measured theta_deg.
        """
        from .replay import ManualDecodeWorker

        # Build jt9 args from Ftol and depth fields.
        try:
            ftol  = int(self._jt9_fields['ftol'].text().strip())
            depth = int(self._jt9_fields['depth'].text().strip())
            jt9_args = [
                'jt9', '--msk144',
                '-L', str(1500 - ftol), '-H', str(1500 + ftol),
                '-F', str(ftol), '-d', str(depth),
            ]
        except Exception:
            jt9_args = None   # fall back to JT9_BASE_ARGS

        # Stop any running decode worker.
        if self._decode_worker is not None:
            self._decode_worker.quit()
            self._decode_worker.wait(1000)

        self._manual_click_force_v = force_v   # remembered by _on_decode_done
        dial_khz = (fc_hz - 1500.0) / 1000.0
        self._lbl_pending.setText(f"Decoding at {dial_khz:+.1f} kHz dial, t={t_s:.1f} s …")

        worker = ManualDecodeWorker(self._engine, fc_hz=fc_hz, t_click_s=t_s,
                                    jt9_args=jt9_args)
        worker.finished.connect(self._on_decode_done)
        worker.error.connect(self._on_decode_error)
        self._decode_worker = worker
        worker.start()

    def _clear_manual_decodes(self):
        """Clear all circles (auto-detect and manual) and the decode result list."""
        for c in (self._det_curve_green, self._det_curve_orange,
                  self._det_curve_manual_green, self._det_curve_manual_orange,
                  self._det_curve_green_v, self._det_curve_orange_v,
                  self._det_curve_manual_green_v, self._det_curve_manual_orange_v):
            c.setData(x=[], y=[])
        self._decode_list.clear()

    def _on_decode_done(self, result: dict):
        from PyQt5.QtGui import QColor
        outcome   = result.get('outcome', '?')
        message   = result.get('message', '')
        snr       = result.get('jt9_snr')
        t_s       = result.get('t_s', 0.0)
        radio_khz = result.get('radio_khz', 0.0)
        snr_str   = f"{snr:+d} dB" if snr is not None else "  ?"
        color = {'decoded': '#80ff80', 'no_decode': '#aaaaaa',
                 'timeout': '#ffaa44', 'error': '#ff6060'}.get(outcome, '#cccccc')
        theta_deg = result.get('theta_deg')
        th_str    = f"{theta_deg:4.0f}°" if theta_deg is not None else "   —"
        item = QtWidgets.QListWidgetItem(
            f"  {t_s:5.1f}   {radio_khz:9.3f}   {snr_str:>6}   {th_str}  "
            f"{_align_msk144_message(message) if message else f'({outcome})'}"
        )
        item.setForeground(QColor(color))
        item.setData(QtCore.Qt.UserRole, result)
        self._decode_list.insertItem(0, item)
        self._lbl_pending.setText(
            f"Decode: {outcome}  {message}  @ {radio_khz:.3f} kHz  SNR {snr_str}"
        )

        # Display the 12 kHz audio spectrogram for this decode.
        audio = result.get('audio')
        if audio is not None and len(audio) > 0:
            fc_khz = (result.get('fc_hz', 1500.0) - 1500.0) / 1000.0
            self._show_audio_spectrogram(
                audio,
                label=f"click  t={t_s:.1f}s  dial {fc_khz:+.1f} kHz  {outcome}",
            )

        # Add a circle marker on the correct heatmap pane.
        # Manual clicks: honour the pane the user clicked (force_v).
        # Auto-detected circles use theta_deg routing in _render/_split_pol.
        _dual   = bool(self._results.get('dual_pol', False)) if self._results else False
        _use_v  = _dual and getattr(self, '_manual_click_force_v', False)
        if _use_v:
            curve = (self._det_curve_manual_green_v
                     if outcome == 'decoded'
                     else self._det_curve_manual_orange_v)
            ref_plot = self._det_plot_v
        else:
            curve = (self._det_curve_manual_green
                     if outcome == 'decoded'
                     else self._det_curve_manual_orange)
            ref_plot = self._det_plot

        r_y = 2.5
        px_x, px_y = ref_plot.getViewBox().viewPixelSize()
        r_x = r_y * (px_x / px_y) if px_y > 0 else r_y * 0.1
        circ   = np.linspace(0, 2 * np.pi, 33)
        fc_khz = (result.get('fc_hz', 1500.0) - 1500.0) / 1000.0   # → dial offset kHz
        t_val  = result.get('t_s', 0.0)
        xs = np.concatenate([t_val  + r_x * np.cos(circ), [np.nan]])
        ys = np.concatenate([fc_khz + r_y * np.sin(circ), [np.nan]])
        prev_x, prev_y = curve.getData()
        if prev_x is not None and len(prev_x) > 0:
            xs = np.concatenate([prev_x, xs])
            ys = np.concatenate([prev_y, ys])
        curve.setData(xs, ys, connect='finite')

    def _on_decode_error(self, msg: str):
        self._lbl_pending.setText(f"Decode error: {msg[:120]}")
        print(f"[analysis] decode error:\n{msg}", flush=True)

    def _compute_candidate_coherences(self, results: dict) -> list:
        """For each TFMF candidate, return coherence ∈ [0, 1] (or None).

        Channelizes the 48 kHz IQ to 12 kHz at the candidate's freq,
        extracts NSPM=864 samples starting at the refined sync onset, and
        calls MAP144's :func:`_sync_phase_features` (the same function
        that produces ``sync_phase_coherence_h`` in launches.jsonl).
        Real MSK144 → coh ≈ 1; impulse noise → ≈ 0.1.
        """
        cands = results.get('tfmf_candidates_h') or []
        if not cands:
            return []
        iq_h = results.get('iq_h_arr')
        if iq_h is None:
            # iq_h_arr isn't in results today — we'll pull it from the
            # engine instance below (kept after replay for manual_decode).
            iq_h = getattr(self._engine, '_iq_data', None)
            if iq_h is not None and iq_h.ndim == 2:
                iq_h = iq_h[:, 0]
        if iq_h is None:
            return [None] * len(cands)
        from scipy.signal import decimate
        from ...decode.msk144_spd import (_sync_phase_features, _sync_correlate_batch,
                                  NSPM)
        FS = 48000
        N_TPL = 1536
        PRE_PAD_48K  = 200       # filter pre-pad (50 samples at 12 kHz)
        POST_PAD_48K = 100
        NEED = NSPM * 4 + PRE_PAD_48K + POST_PAD_48K
        pre_pad_12k = PRE_PAD_48K // 4
        coherences = []
        for c in cands:
            refined_onset = int(round(
                c.time_sample - N_TPL // 2 + c.sample_epoch_offset_samples))
            start = refined_onset - PRE_PAD_48K
            if start < 0 or start + NEED > len(iq_h):
                coherences.append(None)
                continue
            seg = iq_h[start:start + NEED]
            t = np.arange(len(seg), dtype=np.float32) / FS
            seg_dc = (seg * np.exp(-2j * np.pi * float(c.freq_hz) * t)
                      ).astype(np.complex64)
            try:
                seg_12k = decimate(seg_dc, 4, ftype='fir', zero_phase=True
                                   ).astype(np.complex64)
                if len(seg_12k) < pre_pad_12k + NSPM:
                    coherences.append(None)
                    continue
                c_window = seg_12k[pre_pad_12k:pre_pad_12k + NSPM].astype(np.complex64)
                # Locate sync in-window first; ish_best=0 is only valid when
                # refined_onset is sub-stride accurate — not for spurious
                # candidates.  See processing._tfmf_candidate_coherence for
                # the empirical justification.
                _xcc, _peak, _ish = _sync_correlate_batch(c_window[np.newaxis, :])
                ish_best = int(_ish[0])
                coh, _ts, _foff = _sync_phase_features(c_window, ish_best)
                coherences.append(float(coh))
            except Exception:
                coherences.append(None)
        return coherences
