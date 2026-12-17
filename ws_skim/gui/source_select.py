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
"""Receiver and band selection from the Receiver Source picker and the band pulldown: switch receiver, retune, apply a band.
"""

from PyQt5 import QtWidgets
from .bands import _bands, band_setting_key, set_band_list


def _sync_source_ui(self, source: str) -> None:
    """Keep the Receiver section Source picker (and any legacy action) in step."""
    act = getattr(self, f"source_{source}_action", None)
    if act is not None:
        act.setChecked(True)
    from .status_panel import sync_source_controls
    sync_source_controls(self, source)


def on_select_source_airspy(self):
    _restore_receiver_context(self, "airspy")
    from ..sources.control.airspy import _connect_airspy_client
    from .source_windows import show_source_window
    _connect_airspy_client(self)
    self.source_mode = "airspy"
    self.selected_wav_path = None
    _sync_source_ui(self, "airspy")
    show_source_window(self, "airspy")
    self._receiver_label.setText("Airspy HF+")


def on_select_source_rtlsdr(self):
    _restore_receiver_context(self, "rtlsdr")
    from ..sources.control.rtlsdr import _connect_rtlsdr_client
    from .source_windows import show_source_window
    _connect_rtlsdr_client(self)
    self.source_mode = "rtlsdr"
    self.selected_wav_path = None
    _sync_source_ui(self, "rtlsdr")
    show_source_window(self, "rtlsdr")
    self._receiver_label.setText("RTL-SDR")


def on_select_source_usrp(self):
    _restore_receiver_context(self, "usrp")
    from ..sources.control.usrp import _connect_usrp_client
    from .source_windows import show_source_window
    _connect_usrp_client(self)
    self.source_mode = "usrp"
    self.selected_wav_path = None
    _sync_source_ui(self, "usrp")
    show_source_window(self, "usrp")
    self._receiver_label.setText("USRP B210")


def on_select_source_radio(self):
    _restore_receiver_context(self, "radio")
    from .source_windows import show_source_window
    self._connect_radio_client()
    self.source_mode = "radio"
    self.selected_wav_path = None
    _sync_source_ui(self, "radio")
    show_source_window(self, "radio")
    self._receiver_label.setText("Flex Radio")


def on_select_source_wav(self):
    from .source_windows import show_source_window
    from ..user_paths import simulations_dir, program_root
    _sim = simulations_dir()
    _legacy_sim = program_root() / "MSK144" / "simulations"
    if _sim.is_dir():
        _default_dir = str(_sim)
    elif _legacy_sim.is_dir():
        _default_dir = str(_legacy_sim)
    else:
        _default_dir = ""
    file_path, _ = QtWidgets.QFileDialog.getOpenFileName(
        self,
        "Select Simulation WAV File",
        _default_dir,
        "WAV Files (*.wav);;All Files (*)",
    )

    if not file_path:
        return

    self.source_mode = "wav"
    self.selected_wav_path = file_path
    self._wav_load_nonce = getattr(self, '_wav_load_nonce', 0) + 1
    self._wav_done = False
    _sync_source_ui(self, "wav")
    show_source_window(self, "wav")   # hides all radio windows
    self._receiver_label.setText("Simulation")
    # WAV has embedded freq metadata — band combo doesn't apply
    if hasattr(self, '_band_combo'):
        self._band_combo.setEnabled(False)


def on_select_source_sdrangel(self):
    _restore_receiver_context(self, "sdrangel")
    from ..sources.control.sdrangel import _connect_sdrangel_client
    from .source_windows import show_source_window
    _connect_sdrangel_client(self)
    self.source_mode = "sdrangel"
    self.selected_wav_path = None
    _sync_source_ui(self, "sdrangel")
    show_source_window(self, "sdrangel")
    self._receiver_label.setText("SDRangel")


def on_select_source_sdrconnect(self):
    _restore_receiver_context(self, "sdrconnect")
    from ..sources.control.sdrconnect import _connect_sdrconnect_client
    from .source_windows import show_source_window
    _connect_sdrconnect_client(self)
    self.source_mode = "sdrconnect"
    self.selected_wav_path = None
    _sync_source_ui(self, "sdrconnect")
    show_source_window(self, "sdrconnect")
    self._receiver_label.setText("SDRplay")


def on_select_source_kiwi(self):
    _restore_receiver_context(self, "kiwi")
    from ..sources.control.kiwi import _connect_kiwi_client
    from .source_windows import show_source_window
    _connect_kiwi_client(self)
    self.source_mode = "kiwi"
    self.selected_wav_path = None
    _sync_source_ui(self, "kiwi")
    show_source_window(self, "kiwi")
    self._receiver_label.setText("KiwiSDR")


def _retune_active_source(self, freq_mhz: float):
    """Retune the currently streaming source to freq_mhz, if it supports it."""
    mode = getattr(self, 'source_mode', 'idle')
    if mode == 'usrp':
        uc = getattr(self, 'usrp_client', None)
        if uc is not None and getattr(self, '_usrp_started', False):
            uc.retune(freq_mhz)
    elif mode == 'rtlsdr':
        rc = getattr(self, 'rtlsdr_client', None)
        if rc is not None and getattr(self, '_rtlsdr_started', False):
            rc.retune(freq_mhz)
    elif mode == 'airspy':
        ac = getattr(self, 'airspy_client', None)
        if ac is not None and getattr(self, '_airspy_started', False):
            ac.retune(freq_mhz)
    elif mode == 'sdrangel':
        sc = getattr(self, 'sdrangel_client', None)
        if sc is not None and getattr(self, '_sdrangel_started', False):
            # UDP Sink output is centered on calling_freq; no center_freq override needed.
            sc.retune(freq_mhz)
    elif mode == 'sdrconnect':
        sc = getattr(self, 'sdrconnect_client', None)
        if sc is not None:
            # Output stays centred on calling_freq; the worker retunes the LO if needed.
            sc.retune(freq_mhz)
    elif mode == 'kiwi':
        # Slot frequencies are set in the KiwiSDR window, not by the band pulldown.
        pass
    elif mode == 'radio':
        # Following SmartSDR's panadapter: the radio sets the centre.  With
        # WS Skim's own panadapter, steer it to the new band.
        rc = getattr(self, 'radio_client', None)
        if rc is not None and getattr(rc, 'own_pan', False):
            from ..sources import flex_pan
            flex_pan.reconcile(self)


def _restore_receiver_context(self, source: str) -> None:
    """Called as a receiver is picked, before it connects: show the bands it
    reaches and go back to the one it last used (frequency, per Mode)."""
    from ..sources.receiver_context import select_receiver
    select_receiver(self, source)   # before the band moves: a late block of the old receiver must not undo it
    set_band_list(self, getattr(self, 'mode', 'MSK144'), source=source, force=True)


def on_band_changed(self, idx: int):
    """Band pulldown choice: set the frequency, retune the active receiver and
    remember the band for that receiver."""
    _apply_band(self, idx)


def _apply_band(self, idx: int, switching_to: str | None = None):
    """Apply band ``idx``.  ``switching_to`` names a receiver being picked:
    the band is remembered for it and the receiver that is still active is
    not retuned (the new one reads the frequency when it connects)."""
    from .visualizer import _SETTINGS as _VS
    from ..sources import receiver_context as rc
    bands = _bands(self)
    if not 0 <= idx < len(bands):
        return
    _label, freq, supported = bands[idx]

    # Update engine state
    self.calling_freq_mhz = freq
    self.center_freq_mhz  = freq
    self._rebuild_channelizer_state()
    self.display_center_freq_mhz = -1.0   # force freq-axis refresh on next display update

    # Receivers stay selectable on every band; the pulldown only lists the
    # bands the active receiver reaches (set_band_list), so nothing greys out.
    active = switching_to or getattr(self, 'source_mode', 'idle')

    # Retune the active source if it supports the new band
    if switching_to is None and active in supported:
        _retune_active_source(self, freq)

    # Re-enable band combo (may have been disabled by WAV mode)
    if hasattr(self, '_band_combo') and active != 'wav':
        self._band_combo.setEnabled(True)

    # Persist (per mode: the MSK144 calling frequency keeps its old key), and
    # as the receiver's own last band.
    _mode_name = getattr(self, 'mode', 'MSK144')
    _VS.setValue(band_setting_key(_mode_name), freq)
    rc.save_band(active, _mode_name, freq)

    # Mode → MSK144 is offered only on 6 m, 2 m and 1.25 m.
    from .ft8_window import update_msk144_action, update_average_labels
    update_msk144_action(self)
    update_average_labels(self)
    # Tuner 2's default band follows Tuner 1 until one is picked.
    from .rx2_controls import refresh_bands
    refresh_bands(self)
