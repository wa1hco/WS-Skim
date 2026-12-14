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
"""Captures and decode history: save a capture from the Fast Graph, open it in the Analysis Window, browse captures, and refill the decode panel at start-up.
"""


def _save_state_snapshot(self):
    """Diagnostics → Save State Snapshot — dumps the engine's internal
    arrays (rolling pct25 history, current pct25, blanker state, the
    detection-heatmap buffer) to a timestamped ``.npz`` file.  Used to
    diagnose live-engine behaviour that doesn't reproduce in offline
    tests.
    """
    from datetime import datetime
    from ..user_paths import diagnostics_dir
    out_dir = diagnostics_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = out_dir / f"state_snapshot_{stamp}.npz"
    try:
        self.dump_diagnostic_state(str(path))
        self.statusBar().showMessage(f"State snapshot saved: {path.name}", 4000)
    except Exception as exc:
        self.statusBar().showMessage(
            f"State snapshot failed: {exc}", 6000,
        )


def _on_fast_graph_click(self, x_sec, y_mhz, modifiers, window='current'):
    """Handle click on realtime or spectrogram image — save capture, optionally open analysis."""
    from PyQt5.QtCore import Qt
    from ..sources.capture import collect_capture_iq, save_capture

    # MSK144 alongside FT8/FT4: the detections are the MSK144 engine's.  A click
    # on one opens it in the Analysis Window; any other click captures the
    # MSK144 engine's 15 s (48 kHz), which is what the Analysis Window reads.
    from . import fast_graph_marks
    comp = getattr(self, '_msk_companion', None) or fast_graph_marks.primary_view(self)
    src = self
    if comp is not None:
        plot = self.realtime_plot if window == 'current' else self.spectrogram_plot
        hit = fast_graph_marks.marker_near(comp, plot, window, x_sec, y_mhz)
        if hit is not None:
            fast_graph_marks.open_detection(self, comp, hit)
            return
        src = comp.engine_at(y_mhz)         # the slice nearest the click

    iq = collect_capture_iq(src, window=window)
    if iq.size == 0:
        self.statusBar().showMessage("Capture failed: ring buffer not yet full", 3000)
        return

    mode = getattr(self, 'source_mode', 'unknown')
    src_wav = getattr(self, 'selected_wav_path', None)
    is_test = mode == 'wav'
    _source_labels = {
        'radio':  'Flex Radio',
        'airspy': 'Airspy HF+',
        'rtlsdr': 'RTL-SDR',
        'usrp':   'USRP B210',
        'sdrconnect': 'SDRplay (SDRconnect)',
    }
    if mode == 'wav' and src_wav:
        from pathlib import Path as _Path
        source_label = f"WAV: {_Path(src_wav).name}"
    else:
        source_label = _source_labels.get(mode, mode)

    wav_path, json_path = save_capture(
        iq,
        sample_rate     = int(src.sample_rate),
        center_freq_mhz = float(src.display_center_freq_mhz),
        source          = source_label,
        nb_factor       = float(getattr(self, 'nb_factor', 6.0)),
        nb_enabled      = True,
        is_test_wav     = is_test,
        source_wav_path = src_wav,
    )

    msg = f"Capture saved: {wav_path.name}"
    self.statusBar().showMessage(msg, 5000)
    print(f"[capture] {msg}", flush=True)

    if modifiers & Qt.ShiftModifier:
        _open_analysis_window(self, wav_path)


def _restore_decode_history(self, n: int = 200) -> None:
    """Populate ``self.decode_panel`` with the last ``n`` decoded entries
    from ``decodes.jsonl`` on startup.

    Without this, every restart wipes the panel and the operator loses
    right-click access to the saved-burst WAVs that were generated in
    previous sessions (the WAVs are still on disk in the recordings
    folder — only the panel state is volatile).  We
    reconstruct each item using the same display format as the live
    add-on path in ``displays.py``, and stash the reconstructed WAV path
    on the item so the context-menu lookup works for restored entries
    too.

    Restored rows keep the decode's own time (status counts and right-click
    use it) but are NOT fed to the live roster: they were heard in an earlier
    session, and stamping them with this launch's clock made old, often false,
    calls show up as a few seconds old after every restart.
    """
    import json
    import re
    from datetime import datetime, timezone
    from ..decode.msk144_detection import production_output_dir

    log_path = production_output_dir() / 'decodes.jsonl'
    if not log_path.exists():
        return
    try:
        with log_path.open() as f:
            lines = f.readlines()
    except OSError:
        return
    if not lines:
        return

    recent = lines[-n:]
    calling_khz = float(self.calling_freq_mhz) * 1000.0

    # Insert items in REVERSE-chronological order from the panel's
    # perspective (insertItem(0, …) puts new ones on top), so we walk
    # from oldest to newest and insertItem(0) each.
    for raw in recent:
        try:
            r = json.loads(raw)
        except json.JSONDecodeError:
            continue
        msg = r.get('message') or ''
        if not msg:
            continue
        ts_str    = r.get('timestamp', '')
        radio_khz = r.get('radio_khz')
        if radio_khz is None:
            continue
        snr       = r.get('jt9_snr_db')
        theta_deg = r.get('theta_deg')

        # Parse timestamp once for both display and WAV-path components.
        try:
            ts_dt = datetime.strptime(ts_str, "%Y-%m-%d_%H:%M:%S.%f").replace(
                tzinfo=timezone.utc)
        except ValueError:
            try:
                ts_dt = datetime.strptime(ts_str, "%Y-%m-%d_%H:%M:%S").replace(
                    tzinfo=timezone.utc)
            except ValueError:
                continue

        utc_time = ts_dt.strftime('%H:%M:%S')
        mode     = str(r.get('mode') or 'MSK144')
        if mode != 'MSK144' and r.get('audio_hz') is not None:
            df_hz = int(round(float(r['audio_hz'])))
        else:
            df_hz = int(round((float(radio_khz) - calling_khz) * 1000))
        epoch = ts_dt.timestamp()

        # Reconstruct the saved-burst WAV path so the right-click menu
        # works on restored entries.  Path template matches msk144_detection.py:
        #   YYYYMMDD_HHMMSSZ_<rf_int>kHz_<msg_safe>.wav
        wav = None
        if mode == 'MSK144':
            ts_file = ts_dt.strftime('%Y%m%d_%H%M%SZ')
            msg_safe = re.sub(r'[^A-Za-z0-9]+', '_', msg).strip('_')
            rf_int = int(round(float(radio_khz)))
            wav_path = (production_output_dir() /
                        f"{ts_file}_{rf_int}kHz_{msg_safe}.wav")
            if wav_path.exists():
                wav = str(wav_path)

        self.decode_panel.add_decode(
            epoch=epoch, utc_time=utc_time, mode=mode, radio_khz=float(radio_khz),
            df_hz=df_hz, message=msg, snr=int(snr) if snr is not None else None,
            theta_deg=theta_deg, wav_path=wav, observe=False)


def _open_analysis_window(self, wav_path):
    """Launch the analysis window with the given capture WAV.

    Each call opens a fresh independent window (multiple captures can be
    analysed side-by-side).  If wav_path is None, opens a file dialog first.
    """
    from pathlib import Path
    from PyQt5.QtCore import Qt
    from ..sources.capture import browse_captures
    from .analysis.window import AnalysisWindow

    if wav_path is None:
        wav_path = browse_captures(self)
        if wav_path is None:
            return

    reporter = getattr(self, 'reporter', None)
    win = AnalysisWindow(Path(wav_path), reporter=reporter, parent=self)
    # Keep a reference so Python/Qt don't garbage-collect it.
    if not hasattr(self, '_analysis_windows'):
        self._analysis_windows = []
    self._analysis_windows.append(win)
    win.setAttribute(Qt.WA_DeleteOnClose)
    win.destroyed.connect(lambda: self._analysis_windows.remove(win)
                          if win in self._analysis_windows else None)
    win.show()


def _on_open_capture(self):
    """File → Captures → Open Capture..."""
    from ..sources.capture import browse_captures
    wav_path = browse_captures(self)
    if wav_path:
        _open_analysis_window(self, wav_path)


def _on_browse_captures(self):
    """File → Captures → Browse Captures Folder."""
    import subprocess as _sp
    from ..user_paths import captures_dir
    d = captures_dir()
    d.mkdir(parents=True, exist_ok=True)
    try:
        _sp.Popen(['xdg-open', str(d)])
    except Exception:
        from PyQt5 import QtWidgets
        QtWidgets.QMessageBox.information(self, "Captures Folder", str(d))
