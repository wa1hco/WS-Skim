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
"""Airspy HF+ window.
"""

from PyQt5 import QtWidgets
import logging
from .common import _add_stream_rows, _form_group, _set_queue_label, _set_stream_vals, _setlbl, _stat_label

log = logging.getLogger(__name__)


def setup_airspy_window(self, view_action):
    """Build the Airspy HF+ interface panel window."""
    from ..ui import _PanelWindow

    win = _PanelWindow("WS Skim — Airspy HF+", view_action, self, 'airspy_geometry')
    win.setMinimumSize(320, 280)
    layout = QtWidgets.QVBoxLayout(win)
    layout.setContentsMargins(8, 8, 8, 8)
    layout.setSpacing(6)
    self._airspy_win = win

    stream_grp, stream_form = _form_group("IF Stream")
    stream_form.addRow("Center Freq:",   _stat_label(self, "_airspy_freq_val"))
    _add_stream_rows(stream_form, self, "_airspy")
    stream_form.addRow("HW Rate:",       _stat_label(self, "_airspy_hw_rate_val"))
    stream_form.addRow("Decimation:",    _stat_label(self, "_airspy_decim_val"))
    stream_form.addRow("IQ Correction:", _stat_label(self, "_airspy_iq_corr_val"))
    layout.addWidget(stream_grp)
    layout.addStretch()


def _update_airspy_window(self, sig_str, noise_str, rate_str, drops_str):
    ac = getattr(self, 'airspy_client', None)
    if hasattr(self, '_airspy_freq_val'):
        freq = ac.center_freq_mhz_actual if ac is not None else self.center_freq_mhz
        self._airspy_freq_val.setText(f"{freq:.6f} MHz")
    _set_stream_vals(self, "_airspy", rate_str, sig_str, noise_str, drops_str)
    _set_queue_label(self, '_airspy_queue_val', ac.sample_queue if ac is not None else None)
    if ac is not None:
        hw_rate = getattr(ac, '_hw_rate', None)
        _setlbl(self, '_airspy_hw_rate_val', f"{hw_rate/1000:.0f} kHz" if hw_rate else "—")
        factor = (hw_rate // ac.target_rate) if hw_rate else None
        _setlbl(self, '_airspy_decim_val', f"{factor}×" if factor else "—")
        _setlbl(self, '_airspy_iq_corr_val', "On")
    else:
        for attr in ('_airspy_hw_rate_val', '_airspy_decim_val', '_airspy_iq_corr_val'):
            _setlbl(self, attr, "—")
