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
"""Band selector widgets (embedded into the Bands & Modes section on the main window)."""

from PyQt5 import QtWidgets
from .bands import MSK144_BANDS


def build_band_toolbar(self):
    """Create the band selector combobox and Tuner 2 controls.

    They are placed inside the Bands & Modes section by
    status_panel.build_status_panel rather than a separate top toolbar.
    """
    from .visualizer import _SETTINGS as _VS
    self._band_label = QtWidgets.QLabel("Band")
    self._band_combo = QtWidgets.QComboBox()
    self._band_combo.setToolTip("Band to listen on (dial frequency for the active mode).")
    self._bands = MSK144_BANDS           # set_band_list() swaps it per mode
    for _bl, _, _ in MSK144_BANDS:
        self._band_combo.addItem(_bl)
    # Restore saved selection (match by frequency)
    try:
        _saved_band_freq = float(_VS.value("calling_freq_mhz", 50.260))
    except (ValueError, TypeError):
        _saved_band_freq = 50.260
    _saved_band_idx = next(
        (i for i, (_, f, _s) in enumerate(MSK144_BANDS) if abs(f - _saved_band_freq) < 0.001),
        0,
    )
    self._band_combo.blockSignals(True)
    self._band_combo.setCurrentIndex(_saved_band_idx)
    self._band_combo.blockSignals(False)
    self._band_combo.currentIndexChanged.connect(self.on_band_changed)
    # RSPduo Tuner 2 (shown only for the SDRplay source).
    from .rx2_controls import setup as _setup_rx2
    _setup_rx2(self, None)
