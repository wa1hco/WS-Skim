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
"""RTL-SDR window.
"""

from PyQt5 import QtWidgets
import logging
from .common import _add_stream_rows, _form_group, _set_queue_label, _set_stream_vals, _setlbl, _stat_label

log = logging.getLogger(__name__)


def setup_rtlsdr_window(self, view_action):
    """Build the RTL-SDR interface panel window."""
    from ..ui import _PanelWindow

    win = _PanelWindow("WS Skim — NESDR Smart (RTL-SDR)", view_action, self, 'rtlsdr_geometry')
    win.setMinimumSize(320, 280)
    layout = QtWidgets.QVBoxLayout(win)
    layout.setContentsMargins(8, 8, 8, 8)
    layout.setSpacing(6)
    self._rtlsdr_win = win

    stream_grp, stream_form = _form_group("IF Stream")
    stream_form.addRow("Center Freq:",  _stat_label(self, "_rtlsdr_freq_val"))
    _add_stream_rows(stream_form, self, "_rtlsdr")
    stream_form.addRow("Device Index:", _stat_label(self, "_rtlsdr_index_val"))
    stream_form.addRow("Gain:",         _stat_label(self, "_rtlsdr_gain_val"))
    stream_form.addRow("HW Rate:",      _stat_label(self, "_rtlsdr_hw_rate_val"))
    stream_form.addRow("Decimation:",   _stat_label(self, "_rtlsdr_decim_val"))
    layout.addWidget(stream_grp)
    layout.addStretch()


def _update_rtlsdr_window(self, sig_str, noise_str, rate_str, drops_str):
    rc = getattr(self, 'rtlsdr_client', None)
    if hasattr(self, '_rtlsdr_freq_val'):
        freq = rc.center_freq_mhz_actual if rc is not None else self.center_freq_mhz
        self._rtlsdr_freq_val.setText(f"{freq:.6f} MHz")
    _set_stream_vals(self, "_rtlsdr", rate_str, sig_str, noise_str, drops_str)
    _set_queue_label(self, '_rtlsdr_queue_val', rc.sample_queue if rc is not None else None)
    if rc is not None:
        from ...sources.rtlsdr_source import _HW_RATE, _DECIMATE
        _setlbl(self, '_rtlsdr_index_val',   str(getattr(rc, 'device_index', 0)))
        _setlbl(self, '_rtlsdr_gain_val',    f"{getattr(rc, 'gain_db', '?')} dB")
        _setlbl(self, '_rtlsdr_hw_rate_val', f"{_HW_RATE/1000:.0f} kHz")
        _setlbl(self, '_rtlsdr_decim_val',   f"{_DECIMATE}×")
    else:
        for attr in ('_rtlsdr_index_val', '_rtlsdr_gain_val',
                     '_rtlsdr_hw_rate_val', '_rtlsdr_decim_val'):
            _setlbl(self, attr, "—")
