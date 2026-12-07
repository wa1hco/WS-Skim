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
"""Per-source radio interface windows and IQ/Noise Blanker window.

Each receiver's window lives in its own module here (``flex``, ``usrp``,
``airspy``, ``rtlsdr``, ``sdrconnect``, ``sdrangel``, ``kiwi``), the IQ /
Noise Blanker window in ``iq_nb`` and the shared label and level helpers in
``common``.  This package module keeps the per-tick dispatcher
(``update_source_windows``) and ``show_source_window``.

Five free-floating panel windows, all created during setup_ui:

    _iq_nb_win    IQ magnitude plot + noise blanker controls.
                  Always available; not tied to any source.

    _flex_win     Flex Radio status, DAXIQ stream info.
    _usrp_win     USRP B210 gain/antenna controls and IF stream info.
    _airspy_win   Airspy HF+ IF stream info.
    _rtlsdr_win   RTL-SDR IF stream info.

Radio windows auto-show when their source is selected and auto-hide
when another source is chosen.  All window geometries and
source-specific settings (e.g. USRP gain) are persisted in QSettings.

Common IF stream block (sample rate, signal dBFS, noise dBFS, drops)
appears in every radio window.  dBFS is computed from the running IQ
magnitude buffer at ~5 Hz.
"""

import logging
from .common import _compute_dbfs
from .iq_nb import _update_iq_nb_window
from .flex import _update_flex_window
from .usrp import _update_usrp_window
from .airspy import _update_airspy_window
from .rtlsdr import _update_rtlsdr_window
from .sdrconnect import _sdrconnect_status_bar, _update_sdrconnect_window
from .sdrangel import _update_sdrangel_window
from .kiwi import _update_kiwi_window

log = logging.getLogger(__name__)


# ── Internal helpers ──────────────────────────────────────────────────────────


# ── Window 1: IQ / Noise Blanker ─────────────────────────────────────────────


# ── Window 2: Flex Radio ──────────────────────────────────────────────────────


# ── Window 3: USRP B210 ───────────────────────────────────────────────────────


# ── Window 4: Airspy HF+ ─────────────────────────────────────────────────────


# ── Window 5: RTL-SDR ─────────────────────────────────────────────────────────


# ── Window 5b: SDRplay (SDRconnect) ──────────────────────────────────────────


# ── Window 6: SDRangel ───────────────────────────────────────────────────────


# ── USRP live control handlers ────────────────────────────────────────────────


# ── Auto show/hide radio windows on source change ─────────────────────────────


# ── Window: KiwiSDR ──────────────────────────────────────────────────────────


_RADIO_WINDOWS = ('_flex_win', '_usrp_win', '_airspy_win', '_rtlsdr_win', '_sdrangel_win',
                  '_sdrconnect_win', '_kiwi_win')
_SOURCE_WINDOW  = {
    'radio':    '_flex_win',
    'usrp':     '_usrp_win',
    'airspy':   '_airspy_win',
    'rtlsdr':   '_rtlsdr_win',
    'sdrangel': '_sdrangel_win',
    'sdrconnect': '_sdrconnect_win',
    'kiwi':     '_kiwi_win',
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
    rate_str  = f"{self.sample_rate / 1000:.0f} kHz"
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

    # Radio windows — only update if visible
    if getattr(self, '_flex_win',   None) is not None and self._flex_win.isVisible():
        _update_flex_window(self, sig_str, noise_str, rate_str, drops_str)
    if getattr(self, '_usrp_win',   None) is not None and self._usrp_win.isVisible():
        _update_usrp_window(self, sig_str, noise_str, rate_str, drops_str)
    if getattr(self, '_airspy_win', None) is not None and self._airspy_win.isVisible():
        _update_airspy_window(self, sig_str, noise_str, rate_str, drops_str)
    if getattr(self, '_rtlsdr_win',    None) is not None and self._rtlsdr_win.isVisible():
        _update_rtlsdr_window(self, sig_str, noise_str, rate_str, drops_str)
    if getattr(self, '_sdrangel_win', None) is not None and self._sdrangel_win.isVisible():
        _update_sdrangel_window(self, sig_str, noise_str, rate_str, drops_str)
    if getattr(self, '_sdrconnect_win', None) is not None and self._sdrconnect_win.isVisible():
        _update_sdrconnect_window(self, sig_str, noise_str, rate_str, drops_str)
    if getattr(self, '_kiwi_win', None) is not None and self._kiwi_win.isVisible():
        _update_kiwi_window(self)
    _sdrconnect_status_bar(self)


# ── WSJT-X for WS Skim (Set up WSJT-X button) ────────────────────────────────


