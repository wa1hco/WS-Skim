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
"""Source runtime: background thread loop, tuned-frequency readout and shutdown.

This module owns the boundary between raw IQ sources (the SDR Manager slice
or a WAV file) and the DSP pipeline in ``processing.py``.  Its functions are
mixed into ``WSSkimVisualizer`` and cover three concerns: source lifecycle
management, sample ingress normalisation, and clean shutdown.

The SDR Manager connect / start / stop functions live in
``ws_skim/sources/control/sdrmanager.py`` (shared helpers in ``common.py``);
the WAV loader and replay step are in ``ws_skim/sources/control/wav.py``.

Signal-level conventions
------------------------
The internal dBFS reference is ±1.0 (0 dBFS = ±1.0 float).  Every source is
normalised to this convention at ingress:

    SDR Manager slice
        Delivered as complex64 in [-1, 1] (cs16 payloads are scaled in the
        source).  No further scaling is needed.

    WAV files
        ``_load_wav_complex`` already normalises to [-1, 1] (int16 ÷ 32768,
        float32 clipped to ±1, etc.).  No further scaling is needed.

Functions
---------
setup_radio_client(self)
    Starts a ``QtCore.QThread`` running ``run_radio_source``.

run_radio_source(self)
    Background thread main loop.  Polls ``source_mode`` on every iteration:

    * **"sdrmanager"** — starts the SDR Manager slice (once), keeps its
      48/96 kHz rate in step with the modes, drains packets from
      ``sdrmanager_client.sample_queue`` and calls ``process_iq_data``.
    * **"wav"** — calls ``_process_wav_source_step`` which loads (or reloads)
      the WAV file, feeds one chunk per real-time sleep, and wraps the file
      when exhausted.

    The loop is tolerant of transient errors (prints traceback, sleeps briefly,
    retries) and exits cleanly when ``self.running`` is set to False by
    ``closeEvent``.

_get_tuned_frequency_mhz(self)
    Returns a 3-tuple ``(freq_mhz, source_label, bandwidth_hz)`` for the
    SDR Manager slice or the WAV file.  Called by ``displays.py`` on every
    refresh to keep frequency axis labels and the window title current.

closeEvent(self, event)
    Qt close handler: persists window geometry and dB-scale slider values to
    ``QSettings``, sets ``self.running = False`` to stop the background thread,
    stops the SDR Manager slice, waits for the thread to exit, then accepts
    the event.
"""

from .sources import rates
import logging
import queue
import time

logger = logging.getLogger(__name__)

import numpy as np

from PyQt5 import QtCore

from .sources.control.sdrmanager import (_reconcile_sdrmanager_rate, _start_sdrmanager_source, _stop_sdrmanager_source)
from .sources.control.wav import (_polarization_combine, _process_wav_source_step)


def setup_radio_client(self):
    """Start the runtime thread that reads the SDR Manager slice or WAV file."""

    self.client_thread = QtCore.QThread()
    self.client_thread.run = self.run_radio_source
    self.client_thread.setTerminationEnabled(True)
    self.client_thread.start()


def run_radio_source(self):
    """Run the selected source (SDR Manager slice or WAV file) and feed the pipeline."""
    while self.running:
        try:
            # Only SDR Manager switches to 96 kHz (FT8/FT4); WAV playback runs
            # at 48 kHz, so put the engine back there first.
            if not rates.is_wide_source(self) and int(self.sample_rate) != rates.BASE_RATE:
                self.set_sample_rate(rates.BASE_RATE)

            # SDR Manager slice: stop it whenever the WAV file is picked.
            if self.source_mode != "sdrmanager" and getattr(self, '_sdrmanager_started', False):
                _stop_sdrmanager_source(self)

            if self.source_mode == "sdrmanager":
                if not _start_sdrmanager_source(self):
                    time.sleep(1.0)
                    continue
                _reconcile_sdrmanager_rate(self)
                try:
                    drained = 0
                    while drained < 64 and self.source_mode == "sdrmanager":
                        try:
                            packet = self.sdrmanager_client.sample_queue.get_nowait()
                        except queue.Empty:
                            if drained == 0:
                                try:
                                    packet = self.sdrmanager_client.sample_queue.get(timeout=1.0)
                                except queue.Empty:
                                    break
                            else:
                                break
                        _rate = getattr(packet, 'rate', None)
                        if _rate and int(_rate) != int(self.sample_rate):
                            self.set_sample_rate(int(_rate))
                        chunk = _polarization_combine(np.asarray(packet.samples, dtype=np.complex64))
                        self.process_iq_data(chunk, packet.timestamp_int, packet.timestamp_frac)
                        drained += 1
                except Exception as exc:
                    print(f"[sdrmanager] queue/process error: {exc}", flush=True)
                    import traceback; traceback.print_exc()
                continue

            if self.source_mode == "wav":
                _process_wav_source_step(self)
                continue

            # idle (no source picked yet)
            time.sleep(0.1)

        except Exception as exc:
            print(f"Source loop error: {exc}", flush=True)
            import traceback
            traceback.print_exc()
            time.sleep(0.25)

    _stop_sdrmanager_source(self)


def _get_tuned_frequency_mhz(self):
    """Return current tuned frequency and source label.

    Returns (freq_mhz, source_label, bandwidth_hz).  In WAV mode returns
    (center_freq_mhz, "WAV", None); for the SDR Manager slice the slice
    centre (or the calling frequency before it is known).
    """
    if self.source_mode == "wav":
        return self.center_freq_mhz, "WAV", None
    if self.source_mode == "sdrmanager":
        sc = getattr(self, 'sdrmanager_client', None)
        freq = getattr(sc, 'center_freq_mhz', None) if sc is not None else None
        return (float(freq) if freq else self.calling_freq_mhz), "SDR Manager", None
    return self.center_freq_mhz, None, None


def closeEvent(self, event):
    """Clean up on window close."""
    from .gui.visualizer import _SETTINGS

    # Signal panel windows that this is a real shutdown so their closeEvent
    # does not ignore the event and block teardown.
    self._app_closing = True

    if not getattr(self, '_sdrmanager_launch', None):
        # A Skimmer Manager launch leaves the operator's saved receiver alone.
        _SETTINGS.setValue('source_mode',      self.source_mode)
    _SETTINGS.setValue('selected_wav_path',    self.selected_wav_path or '')
    _SETTINGS.setValue('status_window_geometry', self.saveGeometry())
    _SETTINGS.setValue('min_level',            self.min_level)
    _SETTINGS.setValue('max_level',            self.max_level)
    _SETTINGS.setValue('detect_min_level_f',   self.detect_min_level)
    _SETTINGS.setValue('detect_max_level_f',   self.detect_max_level)
    _SETTINGS.setValue('sync_detect_min_level_f', getattr(self, 'sync_detect_min_level', -5.0))
    _SETTINGS.setValue('sync_detect_max_level_f', getattr(self, 'sync_detect_max_level', 20.0))
    _SETTINGS.setValue('nb_factor',            self.nb_factor)
    _SETTINGS.setValue('nb_factor_v',          getattr(self, 'nb_factor_v', self.nb_factor))
    _td_sl = getattr(self, 'td_scale_slider', None)
    _SETTINGS.setValue('td_scale',             _td_sl.value() if _td_sl else 10)
    _SETTINGS.setValue('td_span',              int(getattr(self, 'td_span_ms', 200)))

    for win, geo_key, vis_key in [
        (getattr(self, '_fast_graph_win', None), 'fast_graph_geometry', 'fast_graph_visible'),
        (getattr(self, '_detect_win',     None), 'detect_geometry',     'detect_visible'),
        (getattr(self, '_sync_detect_win',None), 'sync_detect_geometry','sync_detect_visible'),
        (getattr(self, '_cand_map_win',   None), 'cand_map_geometry',   'cand_map_visible'),
        (getattr(self, '_iq_nb_win',      None), 'iq_nb_geometry',      'iq_nb_visible'),
        (getattr(self, '_reporting_win',  None), 'reporting_geometry',  'reporting_visible'),
        (getattr(self, '_trx_win',        None), 'trx_geometry',        'trx_visible'),
        (getattr(self, '_map65_win',      None), 'map65_geometry',      'map65_visible'),
        (getattr(self, '_band_map_win',   None), 'band_map_geometry',   'band_map_visible'),
        (getattr(self, '_roster_win',     None), 'roster_geometry',     'roster_visible'),
        (getattr(self, '_band_activity_win', None), 'band_activity_geometry', None),
        (getattr(self, '_sdrmanager_win', None), 'sdrmanager_geometry', None),
        (getattr(self, '_screenshot_win', None), 'screenshot_geometry', None),
    ]:
        if win is not None:
            # The browser Roster has no Qt geometry; it saves its own.
            if hasattr(win, 'saveGeometry'):
                _SETTINGS.setValue(geo_key, win.saveGeometry())
            if vis_key is not None:
                # A panel a mode switch hid (MSK144 panels in FT8/FT4) was open.
                _SETTINGS.setValue(vis_key, win.isVisible()
                                   or bool(getattr(win, '_hidden_by_mode', False)))

    # Flush settings to disk now, BEFORE source teardown — so window states
    # survive even if a teardown step hangs and the user has to kill the process.
    _SETTINGS.sync()

    print("Shutting down...")
    self.running = False

    # WSJT-X for WS Skim lives for the WS Skim session; close it (only it).
    try:
        from .wsjtx import click_to_work
        click_to_work.stop(self)
    except Exception as exc:
        print(f"Could not close WSJT-X for WS Skim: {exc}", flush=True)

    if hasattr(self, 'update_timer'):
        self.update_timer.stop()

    if getattr(self, '_sdrmanager_started', False):
        _stop_sdrmanager_source(self)

    if hasattr(self, 'client_thread') and self.client_thread.isRunning():
        self.client_thread.quit()
        if not self.client_thread.wait(2000):
            print("Thread did not exit cleanly, terminating...")
            self.client_thread.terminate()
            self.client_thread.wait()

    # Stop reporter (flushes pending PSKReporter spots, closes UDP socket)
    rpt = getattr(self, 'reporter', None)
    if rpt is not None:
        rpt.stop()

    # Close all panel windows explicitly.  Since _PanelWindow is now a true
    # top-level window (parent=None), quitOnLastWindowClosed will not fire
    # until every top-level window is closed.  _app_closing=True above ensures
    # their closeEvent accepts rather than ignoring the event.
    for _attr in ('_fast_graph_win', '_detect_win', '_sync_detect_win', '_cand_map_win',
                  '_iq_nb_win',
                  '_reporting_win', '_band_map_win',
                  '_sdrmanager_win', '_screenshot_win'):
        _w = getattr(self, _attr, None)
        if _w is not None:
            _w.close()

    # Safety net so a future top-level panel can't silently re-introduce the
    # "open window blocks quitOnLastWindowClosed -> shutdown hangs" bug: close
    # any remaining visible _PanelWindow that wasn't in the list above.
    try:
        from PyQt5 import QtWidgets as _QtW
        from .gui.panel_window import _PanelWindow as _PW
        for _w in _QtW.QApplication.topLevelWidgets():
            if isinstance(_w, _PW) and _w.isVisible():
                _w.close()
    except Exception:
        logger.debug('%s: ignored error', 'closeEvent', exc_info=True)

    # Close any open analysis windows (saves their settings automatically via closeEvent).
    for _w in list(getattr(self, '_analysis_windows', [])):
        try:
            _w.close()
        except Exception:
            logger.debug('%s: ignored error', 'closeEvent', exc_info=True)

    # Join TFMF / extract_and_decode / block-runtime workers so native
    # work is finished before the process exits. Leaving them running
    # can abort at interpreter shutdown (exit 134).
    stop = getattr(self, 'stop_background_workers', None)
    if callable(stop):
        stop(timeout_s=15.0)

    print("Shutdown complete")
    event.accept()
