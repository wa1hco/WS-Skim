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
"""Analysis Window — offline IQ capture viewer.

Layout (top to bottom)
----------------------
  Info bar     filename | source | duration | centre freq | # detections
  Spectrogram  48 kHz bilateral waterfall, ±24 kHz, 15 s
  Heatmap      per-channel detection SNR, same axes as live Tone Detection SNR
  Controls     NB enable checkbox | NB factor slider | Re-run button
  Status bar   running / done / error
"""

from pathlib import Path

from PyQt5 import QtCore, QtWidgets

from ...user_paths import SETTINGS as _USER_SETTINGS
import pyqtgraph as pg


import logging
from .compute import _find_launch_for_wav
from .layout import _LayoutMixin
from .render import _RenderMixin
from .decoding import _DecodeMixin

log = logging.getLogger(__name__)

# Light-mode plot styling — must be set BEFORE any PlotWidget is constructed.
# Heatmap colormaps below stay the same (they're explicit), only the axes,
# titles, and curve foreground swap from dark→light.
pg.setConfigOption('background', 'w')
pg.setConfigOption('foreground', 'k')


class AnalysisWindow(_LayoutMixin, _RenderMixin, _DecodeMixin, QtWidgets.QWidget):
    """Standalone offline analysis window for a single IQ capture file."""

    _SETTINGS = _USER_SETTINGS

    def __init__(self, wav_path: Path, reporter=None, parent=None):
        super().__init__(None, QtCore.Qt.Window)
        self._wav_path      = Path(wav_path)
        self._reporter      = reporter   # optional Reporter; None = reporting disabled

        # Read manifest JSON (generated alongside test WAVs).
        # callsigns=False means diagnostic test messages — never report.
        manifest_path = self._wav_path.with_suffix('.json')
        self._callsigns_wav = True  # default: allow reporting if reporter present
        if manifest_path.exists():
            import json
            try:
                manifest = json.loads(manifest_path.read_text())
                self._callsigns_wav = bool(manifest.get('callsigns', True))
            except Exception:
                log.debug('%s: ignored error', '__init__', exc_info=True)
        self._worker        = None
        self._decode_worker = None
        self._engine        = None   # kept alive after replay for manual_decode
        self._results       = None
        self._drain_timer   = None   # polls _engine._decode_queue after replay
        self._n_pending     = 0      # jt9 threads still outstanding

        self.setWindowTitle(f"MSK144 Analysis — {self._wav_path.name}")
        self.setMinimumSize(900, 800)

        self._build_ui()
        self._restore_settings()
        self._load_and_run()

    # ── UI construction ────────────────────────────────────────────────────────


    # ── Replay ─────────────────────────────────────────────────────────────────

    def _load_and_run(self):
        from ...sources.capture import load_capture
        from .replay import AnalysisEngine, AnalysisWorker

        self._rerun_btn.setEnabled(False)
        self._lbl_pending.setText("Running replay…")
        self._decode_list.clear()
        self._progress_bar.setValue(0)
        self._progress_bar.show()

        # Stop any previous worker.
        if self._worker is not None:
            self._worker.quit()
            self._worker.wait(2000)
            self._worker = None

        try:
            iq, meta = load_capture(self._wav_path)

            engine = AnalysisEngine(iq, meta)
            self._engine = engine   # keep alive for manual_decode
            self._worker = AnalysisWorker(engine)
            self._worker.finished.connect(self._on_replay_done)
            self._worker.error.connect(self._on_replay_error)
            self._worker.progress.connect(
                lambda f: self._progress_bar.setValue(int(f * 100))
            )
            self._worker.start()

            # Update info bar from metadata (available before replay completes).
            self._update_info_bar(meta, detections=None)

        except Exception as exc:
            self._lbl_pending.setText(f"Error: {exc}")
            self._rerun_btn.setEnabled(True)
            import traceback
            print(f"[analysis] load/start error:\n{traceback.format_exc()}", flush=True)

    def _on_replay_done(self, results: dict):
        self._results  = results
        self._n_pending = results.get('n_launched', 0)
        self._rerun_btn.setEnabled(True)
        self._progress_bar.setValue(100)
        self._progress_bar.hide()

        markers = results.get('jt9_markers', [])
        _n_sup   = sum(1 for m in markers if m.get('outcome') == 'suppressed')
        _n_blank = len(results.get('blanked_times_s', []))
        self._update_info_bar(results['meta'],
                              detections=sum(1 for m in markers if m.get('outcome') != 'suppressed'))
        self._update_status()

        # Phase 2 step 1: locate this WAV's entry in launches.jsonl and
        # surface the live-runtime detector metrics so the operator can
        # compare them against the offline TFMF / sq_det / WSJT-X views.
        self._launch_entry = _find_launch_for_wav(self._wav_path)
        self._update_launch_info_bar()

        # Compute per-candidate coherence for the new sync-phase row.
        # MAP144's _sync_phase_features wants 12 kHz channelized baseband
        # of NSPM samples at the sync onset.  For each TFMF candidate we
        # mix the 48 kHz IQ to DC at the candidate's freq, decimate to
        # 12 kHz, take NSPM samples starting at the refined sync onset,
        # then run the existing within-frame coherence ratio.  Cached on
        # self._cand_coherences so slider re-renders don't recompute.
        self._cand_coherences = self._compute_candidate_coherences(results)

        self._render(results)

        # Start a 250 ms timer to drain jt9 decode results as they arrive.
        if self._n_pending > 0:
            if self._drain_timer is None:
                self._drain_timer = QtCore.QTimer(self)
                self._drain_timer.timeout.connect(self._drain_decode_queue)
            self._drain_timer.start(250)
        else:
            self._update_status()

    def _on_replay_error(self, msg: str):
        self._rerun_btn.setEnabled(True)
        self._progress_bar.hide()
        self._lbl_pending.setText(f"Replay error: {msg[:120]}")
        print(f"[analysis] replay error:\n{msg}", flush=True)

    def _update_status(self):
        """Refresh the status count labels."""
        if self._results is None:
            return
        markers   = self._results.get('jt9_markers', [])
        n_decoded = sum(1 for m in markers if m.get('outcome') == 'decoded')
        n_no_dec  = sum(1 for m in markers if m.get('outcome') in ('no_decode', 'timeout', 'error'))
        n_sup     = sum(1 for m in markers if m.get('outcome') == 'suppressed')
        n_blank   = len(self._results.get('blanked_times_s', []))
        pending   = self._n_pending
        self._lbl_decoded.setText(   f"decoded:     {n_decoded}")
        self._lbl_nodecode.setText(  f"no-decode:   {n_no_dec}")
        self._lbl_suppressed.setText(f"suppressed:  {n_sup}")
        self._lbl_blanked.setText(   f"blanked:     {n_blank}")
        self._lbl_pending.setText(   f"jt9 running: {pending}" if pending > 0 else "")


    # ── Rendering ──────────────────────────────────────────────────────────────


    # ── Manual decode ──────────────────────────────────────────────────────────

    def _on_spec_click(self, event):
        """Click on IQ spectrogram → decode at the IQ frequency offset clicked."""
        if self._engine is None or self._results is None:
            return
        if event.button() != QtCore.Qt.LeftButton:
            return
        vb  = self._spec_plot.getViewBox()
        pos = vb.mapSceneToView(event.scenePos())
        t_s     = float(pos.x())
        iq_khz  = float(pos.y())   # IQ offset kHz (not dial offset)
        duration = self._results.get('duration_secs', 15.0)
        if not (0.0 <= t_s <= duration):
            return
        # IQ offset kHz → DSP fc_hz in Hz
        fc_hz = iq_khz * 1000.0
        self._trigger_decode(fc_hz, t_s)

    def _on_spec_click_v(self, event):
        """Click on V IQ spectrogram → decode at the frequency offset clicked."""
        if self._engine is None or self._results is None:
            return
        if event.button() != QtCore.Qt.LeftButton:
            return
        vb  = self._spec_plot_v.getViewBox()
        pos = vb.mapSceneToView(event.scenePos())
        t_s    = float(pos.x())
        iq_khz = float(pos.y())
        duration = self._results.get('duration_secs', 15.0)
        if not (0.0 <= t_s <= duration):
            return
        self._trigger_decode(iq_khz * 1000.0, t_s)

    def _on_heatmap_click(self, event):
        """Click on the H detection heatmap → trigger a new decode at the click position."""
        if self._engine is None or self._results is None:
            return
        if event.button() != QtCore.Qt.LeftButton:
            return
        vb  = self._det_plot.getViewBox()
        pos = vb.mapSceneToView(event.scenePos())
        t_s    = float(pos.x())
        fc_khz = float(pos.y())    # dial offset kHz
        duration = self._results.get('duration_secs', 15.0)
        if not (0.0 <= t_s <= duration):
            return
        self._trigger_decode(fc_khz * 1000.0 + 1500.0, t_s)

    def _on_heatmap_click_v(self, event):
        """Click on the V detection heatmap → trigger a new decode at the click position."""
        if self._engine is None or self._results is None:
            return
        if event.button() != QtCore.Qt.LeftButton:
            return
        vb  = self._det_plot_v.getViewBox()
        pos = vb.mapSceneToView(event.scenePos())
        t_s    = float(pos.x())
        fc_khz = float(pos.y())
        duration = self._results.get('duration_secs', 15.0)
        if not (0.0 <= t_s <= duration):
            return
        self._trigger_decode(fc_khz * 1000.0 + 1500.0, t_s, force_v=True)


        # Y range is linked to _audio_plot, so setYRange on audio drives both.


    def _on_report_selected(self):
        """Report all successful decodes in the list to PSKReporter / WSJT-X UDP."""
        if self._reporter is None:
            return
        reported = []
        for i in range(self._decode_list.count()):
            result = self._decode_list.item(i).data(QtCore.Qt.UserRole)
            if result and result.get('outcome') == 'decoded':
                self._reporter.report_decode(result)
                reported.append(f"{result.get('message','?')} @ {result.get('radio_khz',0.0):.3f} kHz")
        if reported:
            self._lbl_pending.setText(f"Reported {len(reported)}: {', '.join(reported)}")
        else:
            self._lbl_pending.setText("No successful decodes to report")

    # ── Slider callbacks ───────────────────────────────────────────────────────

    def _on_level_changed(self):
        if self._results is not None:
            lvl = [self._vmin_slider.value(), self._vmax_slider.value()]
            self._spec_img.setLevels(lvl)
            self._spec_img_v.setLevels(lvl)

    def _on_det_level_changed(self):
        if self._results is not None:
            lvl = [self._det_vmin_slider.value(), self._det_vmax_slider.value()]
            self._det_img.setLevels(lvl)
            self._det_img_v.setLevels(lvl)

    def _on_tfmf_level_changed(self):
        if self._results is not None:
            lvl = [self._tfmf_vmin_slider.value(), self._tfmf_vmax_slider.value()]
            self._tfmf_img.setLevels(lvl)
            self._tfmf_img_v.setLevels(lvl)

    def _on_audio_level_changed(self):
        self._audio_img.setLevels([self._audio_vmin_slider.value(), self._audio_vmax_slider.value()])

    def _on_env_y_changed(self):
        # Env slider adjusts the viewbox Y range (not image levels).
        self._env_plot.setYRange(self._env_ymin_slider.value(),
                                 self._env_ymax_slider.value(),
                                 padding=0)

    def _on_epoch_thresh_changed(self):
        # Both coherence and SNR thresholds gate which TFMF candidates
        # render on the epoch plot.  Re-render from cached results.
        if self._results is not None:
            self._render_epoch_row()

    def _on_ift_thresh_changed(self):
        # Enforce the invariant low ≤ high.  If the user drags the LOW
        # slider above HIGH, bump HIGH up to match (and vice-versa).  Block
        # signals during the corrective move so we don't recurse.
        lo = self._ift_thresh_low.value()
        hi = self._ift_thresh_high.value()
        if lo > hi:
            sender = self.sender()
            if sender is self._ift_thresh_low:
                self._ift_thresh_high.blockSignals(True)
                self._ift_thresh_high.setValue(lo)
                self._ift_thresh_high.blockSignals(False)
                self._ift_thresh_high_label.setText(str(lo))
            else:
                self._ift_thresh_low.blockSignals(True)
                self._ift_thresh_low.setValue(hi)
                self._ift_thresh_low.blockSignals(False)
                self._ift_thresh_low_label.setText(str(hi))
        # Re-classify scatter dots, but only if we have cached freq/env
        # data from the last render to re-bucket.
        if self._results is not None:
            self._reclassify_ift_dots()


    # ── Info bar ───────────────────────────────────────────────────────────────


    # ── Settings persistence ───────────────────────────────────────────────────


    def closeEvent(self, event):
        self._save_settings()
        if self._drain_timer is not None:
            self._drain_timer.stop()
        if self._worker is not None:
            self._worker.quit()
            self._worker.wait(2000)
        if self._decode_worker is not None:
            self._decode_worker.quit()
            self._decode_worker.wait(2000)
        event.accept()
