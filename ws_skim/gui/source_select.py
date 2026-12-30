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

#: Saved ``source_mode`` values from the direct SDR drivers WS Skim used to
#: have.  They now all mean the SDR Manager slice.
LEGACY_SOURCES = ("radio", "flex", "usrp", "airspy", "rtlsdr", "sdrangel",
                  "sdrconnect", "kiwi")


def normalize_source(saved: str | None) -> str:
    """Map a saved receiver setting to one WS Skim still has.

    ``"wav"`` stays ``"wav"``; SDR Manager, any legacy direct-driver name and
    anything unknown become ``"sdrmanager"``.
    """
    v = str(saved or "").strip().lower()
    if v == "wav":
        return "wav"
    return "sdrmanager"


def _sync_source_ui(self, source: str) -> None:
    """Keep the Receiver section Source picker (and any legacy action) in step."""
    act = getattr(self, f"source_{source}_action", None)
    if act is not None:
        act.setChecked(True)
    from .status_panel import sync_source_controls
    sync_source_controls(self, source)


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
    # Offline playback: the operator can choose the recording's band.
    from .status_panel import sync_band_controls
    sync_band_controls(self, "wav")


def on_select_source_sdrmanager(self):
    from ..sources.control.sdrmanager import _connect_sdrmanager_client, _LAUNCH_WINDOW
    from .source_windows import show_source_window
    from .sdr_launch import apply_launch, fixed_center_mhz, follow_radio, launch_spec
    if not launch_spec(self) and _LAUNCH_WINDOW:
        self._sdrmanager_launch = dict(_LAUNCH_WINDOW)
    if getattr(self, 'source_mode', 'idle') == 'wav' and launch_spec(self):
        # Returning to live reception: restore the assigned slice.
        self.source_mode = 'idle'
    if launch_spec(self):
        from ..sources import receiver_context as rc
        rc.select_receiver(self, "sdrmanager")
        rc.update_labels(self, getattr(self, "mode", "MSK144"))
        if not apply_launch(self):
            _restore_receiver_context(self, "sdrmanager")
    else:
        _restore_receiver_context(self, "sdrmanager")
        follow_radio(self)
    sc = getattr(self, 'sdrmanager_client', None)
    fixed = fixed_center_mhz(self)
    if (sc is not None and fixed is not None and not getattr(sc, 'ended', False)
            and (not getattr(sc, 'fixed_center', False)
                 or abs(float(getattr(sc, 'center_freq_mhz', 0) or 0) - fixed) > 1e-9)):
        from ..sources.control.sdrmanager import _restart_sdrmanager_client
        _restart_sdrmanager_client(self)
        sc = self.sdrmanager_client
    if sc is not None and getattr(sc, 'ended', False):
        # The last stream ended (radio unplugged or stopped): a fresh pick retries.
        from ..sources.control.sdrmanager import _restart_sdrmanager_client
        _restart_sdrmanager_client(self)
    else:
        _connect_sdrmanager_client(self)
    self.source_mode = "sdrmanager"
    self.selected_wav_path = None
    _sync_source_ui(self, "sdrmanager")
    show_source_window(self, "sdrmanager")
    self._receiver_label.setText("SDR Manager")


def _retune_active_source(self, freq_mhz: float):
    """Retune the currently streaming source to freq_mhz, if it supports it."""
    mode = getattr(self, 'source_mode', 'idle')
    if mode == 'sdrmanager':
        sc = getattr(self, 'sdrmanager_client', None)
        if sc is not None:
            sc.retune(freq_mhz)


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

    from .sdr_launch import launch_spec, assigned_dial, apply_launch
    spec = launch_spec(self)
    current = switching_to or getattr(self, 'source_mode', 'idle')
    if spec and current != 'wav' and assigned_dial(self, spec)[1] is not None:
        apply_launch(self)
        return

    # Update engine state
    self.calling_freq_mhz = freq
    self.center_freq_mhz  = freq
    self._rebuild_channelizer_state()
    self.display_center_freq_mhz = -1.0   # force freq-axis refresh on next display update

    # The pulldown lists the bands the active receiver reaches (set_band_list).
    active = switching_to or getattr(self, 'source_mode', 'idle')

    # Retune the active source if it supports the new band
    if switching_to is None and active in supported:
        _retune_active_source(self, freq)

    from .status_panel import sync_band_controls
    sync_band_controls(self, getattr(self, 'source_mode', active))

    # Persist (per mode: the MSK144 calling frequency keeps its old key), and
    # as the receiver's own last band.
    _mode_name = getattr(self, 'mode', 'MSK144')
    _VS.setValue(band_setting_key(_mode_name), freq)
    rc.save_band(active, _mode_name, freq)

    # Mode → MSK144 is offered only on 6 m, 2 m and 1.25 m.
    from .ft8_window import update_msk144_action, update_average_labels
    update_msk144_action(self)
    update_average_labels(self)
