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
"""SDR Manager source window and IQ/Noise Blanker window.

The SDR Manager window lives in ``sdrmanager``, the IQ / Noise Blanker
window in ``iq_nb`` and the shared label and level helpers in ``common``.
This package module keeps the per-tick dispatcher
(``update_source_windows``) and ``show_source_window``.

Panel windows created during setup_ui:

    _iq_nb_win       IQ magnitude plot + noise blanker controls.
                     Always available; not tied to any source.
    _sdrmanager_win  SDR Manager settings and slice status.

The SDR Manager window auto-shows when SDR Manager is selected and
auto-hides when the WAV file is chosen.  Window geometries and settings
are persisted in QSettings.

Common IF stream block (sample rate, signal dBFS, noise dBFS, drops)
appears in the SDR Manager window.  dBFS is computed from the running IQ
magnitude buffer at ~5 Hz.
"""

from .common import _compute_dbfs
from .iq_nb import _update_iq_nb_window
from .sdrmanager import _sdrmanager_status_bar, _update_sdrmanager_window


_RADIO_WINDOWS = ('_sdrmanager_win',)
_SOURCE_WINDOW = {
    'sdrmanager': '_sdrmanager_win',
}


def show_source_window(self, source_mode):
    """Show the window for *source_mode*, hide all other radio windows."""
    target_attr = _SOURCE_WINDOW.get(source_mode)
    for attr in _RADIO_WINDOWS:
        win = getattr(self, attr, None)
        if win is None:
            continue
        if attr == target_attr:
            win.show()
            win.raise_()
        else:
            if win.isVisible():
                win._save_geometry()
                win.hide()
            # Keep the View menu action in sync
            va = getattr(win, '_view_action', None)
            if va is not None:
                va.setChecked(False)
    if target_attr is not None:
        win = getattr(self, target_attr, None)
        if win is not None:
            va = getattr(win, '_view_action', None)
            if va is not None:
                va.setChecked(True)


# ── Display update ────────────────────────────────────────────────────────────

def update_source_windows(self):
    """Update all visible source windows. Called from update_displays at 10 Hz."""
    sig_str, noise_str = _compute_dbfs(self, channel='h')
    rate_str = f"{self.sample_rate / 1000:.0f} kHz"
    drops_str = "—"   # per-source drop tracking not yet implemented for SDR sources

    # IQ / Noise Blanker (always)
    iq_nb_win = getattr(self, '_iq_nb_win', None)
    if iq_nb_win is not None and iq_nb_win.isVisible():
        _update_iq_nb_window(self)

    # Reporting (always — stats update even when window hidden)
    from ..reporting_window import update_reporting_window
    update_reporting_window(self)
    from ..map65_window import update_map65_window
    update_map65_window(self)

    # SDR Manager window — only update if visible
    if getattr(self, '_sdrmanager_win', None) is not None and self._sdrmanager_win.isVisible():
        _update_sdrmanager_window(self, sig_str, noise_str, rate_str, drops_str)
    _sdrmanager_status_bar(self)
