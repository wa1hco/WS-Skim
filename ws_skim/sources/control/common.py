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
"""Receiver lifecycle helpers shared by every receiver: dual-pol switching,
Fast Graph pane sizing and the WSJT-X audio export tap.

The per-receiver modules beside this one hold each receiver's
connect / start / stop functions.  They take the main window (``self``)
as their first argument and are called from ``ws_skim.runtime`` and the
GUI.
"""

from ... import env as _ws_env
import logging
import numpy as np


logger = logging.getLogger(__name__)


def _fg_resize_for_plot_count(self):
    """Resize the Fast Graph window so each pane keeps the same pixel height
    when the set of visible plots changes (e.g. WAV→B210 adds the previous-15s
    pair, doubling the plot count).  Called once at source/dual-pol transitions,
    not on the 100 ms render timer.
    """
    fg_win = getattr(self, '_fast_graph_win', None)
    if fg_win is None:
        return
    dual    = getattr(self, 'dual_pol', False)
    is_live = getattr(self, 'source_mode', 'idle') not in ('idle', 'wav')
    # Count how many stretch=1 plots will be visible after this transition.
    n = 1                          # realtime_plot (H) always visible
    if dual:    n += 1             # realtime_plot_v
    if is_live: n += 1             # spectrogram_plot
    if is_live and dual: n += 1    # spectrogram_plot_v
    # Resize the window so each pane gets a constant target height.
    _pane_h = max(fg_win.height() // max(1, getattr(self, '_fg_last_plot_count', n)), 150)
    self._fg_last_plot_count = n
    from PyQt5.QtCore import QTimer
    QTimer.singleShot(0, lambda: fg_win.resize(fg_win.width(), max(_pane_h * n, 300)))


def _clear_decode_panel_on_source_start(self):
    """Wipe the decode panel on a source start, EXCEPT for the very first
    start of the session.

    setup_ui calls _restore_decode_history to populate the panel with the
    last 200 decodes from disk so right-click → analysis-window survives a
    restart.  Without this gate, the first successful source start (which
    fires shortly after via the deferred QTimer.singleShot in setup_ui)
    would enqueue a panel-clear and wipe the restored history before the
    operator even saw it.  Subsequent source switches still clear, so
    "fresh source = fresh decode list" behaviour is preserved mid-session.
    """
    # Re-anchor the dual-clock TimeBase on this (live) source open so a stale
    # WAV-relative anchor can't leak in (the 1970 TFMF-timestamp bug).  Must run
    # regardless of whether a decode_panel exists (headless engines have none).
    self._timebase_anchor_pending = True
    if not hasattr(self, 'decode_panel'):
        return
    if getattr(self, '_decode_panel_session_started', False):
        # Enqueue a clear sentinel rather than touching the QListWidget from
        # this (worker) thread — the GUI drain loop in displays.py performs
        # the wipe on the GUI thread.  See _reset_wav_timeline.
        dq = getattr(self, '_decode_queue', None)
        if dq is not None:
            dq.put({'clear': True})
    self._decode_panel_session_started = True


def _set_dual_pol(self, enabled: bool):
    """Switch dual_pol mode and reset all pol-dependent buffers.

    Call before the first IQ chunk of a new source arrives so there is no
    stale H/V data in the channeliser or waterfall buffers.
    """
    if getattr(self, 'dual_pol', False) == enabled:
        return
    self.dual_pol = enabled
    # Resize Fast Graph so each pane keeps its pixel height when the V panes
    # appear/disappear.  Do this here (not in the render loop) so it fires once.
    _fg_resize_for_plot_count(self)
    # Reset channeliser buffers for both polarizations.
    self._rebuild_channelizer_state()
    # Reset V-channel waterfall buffer.
    self._sbuf_v_end = 0
    # Reset V-channel spectrograms to blank so stale H data doesn't show.
    if not enabled:
        self.realtime_data_v   = np.full((self.max_history, self.fft_size), -130.0)
        self.spectrogram_data_v = np.full((self.max_history, self.fft_size), -130.0)
        self.spec_staging_v     = np.full((self.max_history, self.fft_size), -130.0)
    print(f"[source] dual_pol={'ON' if enabled else 'OFF'}", flush=True)


def _setup_wsjtx_audio_export(self, dual: bool):
    """Create the MAP144 -> WSJT-X audio exports for the B210 RF ports.

    Default-on for the B210: one export per RF port
        map144.RF0.rx   <- RX0 calling channel
        map144.RF1.rx   <- RX1 calling channel   (dual-channel only)
    Labels are RF0/RF1 (hardware ports), NOT H/V -- the antenna/polarization on
    each port is operator-dependent and may change.

    Transport is platform-specific (PipeWire null-sink on Linux; PortAudio into
    VB-CABLE / BlackHole on Windows/macOS — see wsjtx_audio_export.py).  Opt out
    with MAP144_WSJTX_AUDIO=0.  Never raises: a failed port disables that export
    but must not block source start.
    """
    if getattr(self, '_wsjtx_exports', None):
        return                                      # already built this session
    if _ws_env.getenv("WSJTX_AUDIO", "1") == "0":
        return                                      # explicit opt-out
    from ...wsjtx.wsjtx_audio_export import WsjtxAudioExporter
    n_ports = 2 if dual else 1
    exports = {}
    for rf in range(n_ports):
        # Programmatic name: dotted machine token (never shown in a GUI; matches
        # the `flex.sliceA.tx` convention).  Description: the spaced human label
        # WSJT-X/pavucontrol actually show on Linux -> the operator records
        # "Monitor of <description>".  On Windows/macOS the PortAudio device
        # name is what WSJT-X lists (CABLE Output / BlackHole).  RF0/RF1 =
        # hardware ports, not H/V.
        sink   = f"map144.RF{rf}.rx"
        desc   = f"MAP144 RF{rf} RX -> WSJT-X"
        stream = f"RF{rf} RX 12k->48k feed -> {sink}"
        try:
            exports[rf] = WsjtxAudioExporter(
                sink_name=sink, label=f"RF{rf}",
                description=desc, stream_name=stream,
                index=rf, rf=rf)
        except Exception as exc:                    # never break source start
            logger.warning("[wsjtx-audio] RF%d sink '%s' disabled: %s",
                           rf, sink, exc)
    self._wsjtx_exports = exports
    for rf in sorted(exports):
        exp = exports[rf]
        hint = getattr(getattr(exp, "_transport", None), "wsjtx_input_hint", None)
        if hint:
            logger.info("[wsjtx-audio] RF%d ready -> in WSJT-X set Audio Input = %s",
                        rf, hint)
        else:
            logger.info("[wsjtx-audio] RF%d ready -> in WSJT-X set "
                        "Audio Input = 'Monitor of MAP144 RF%d RX -> WSJT-X'",
                        rf, rf)


def _teardown_wsjtx_audio_export(self):
    """Close the B210 RF-port audio exporters (on source stop / switch away).

    Each exporter's close() also unloads its null sink, so the bridge's
    device disappears from WSJT-X when the B210 is no longer the active
    source (rather than lingering as a silent monitor).
    """
    exports = getattr(self, '_wsjtx_exports', None)
    if not exports:
        return
    for exp in exports.values():
        try:
            exp.close()
        except Exception:
            logger.debug('%s: ignored error', '_teardown_wsjtx_audio_export', exc_info=True)
    self._wsjtx_exports = {}
