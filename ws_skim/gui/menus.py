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
"""Main window menu bar: File, Mode, View, Diagnostics and Help (Help last).

Receiver selection lives in the Receiver section on the main window, and
update checks live in the Updates section on the main window.
"""

from PyQt5 import QtWidgets
from .captures import _save_state_snapshot


def build_menus(self):
    """Build the menu bar (File, View, Diagnostics, Help) and return the
    actions setup_ui wires to panel windows.  setup_ft8 inserts Mode
    before View so the final order is File, Mode, View, Diagnostics, Help.
    """
    menu_bar = self.menuBar()

    # ── File menu ─────────────────────────────────────────────────────────────
    file_menu = menu_bar.addMenu("&File")

    captures_menu = file_menu.addMenu("Captures")
    open_capture_action = QtWidgets.QAction("Open Capture...", self)
    open_capture_action.triggered.connect(self._on_open_capture)
    captures_menu.addAction(open_capture_action)
    browse_captures_action = QtWidgets.QAction("Browse Captures Folder", self)
    browse_captures_action.triggered.connect(self._on_browse_captures)
    captures_menu.addAction(browse_captures_action)

    file_menu.addSeparator()
    screenshot_action = QtWidgets.QAction("Screenshots", self)
    screenshot_action.setCheckable(True)
    screenshot_action.setChecked(False)
    file_menu.addAction(screenshot_action)

    file_menu.addSeparator()
    quit_action = QtWidgets.QAction("Quit", self)
    quit_action.triggered.connect(self.close)
    file_menu.addAction(quit_action)

    # ── View menu ─────────────────────────────────────────────────────────────
    view_menu = menu_bar.addMenu("&View")

    fg_action         = QtWidgets.QAction("MSK144 Fast Graph",          self)
    det_action        = QtWidgets.QAction("MSK144 Tone Detection SNR",  self)
    sync_det_action   = QtWidgets.QAction("MSK144 Sync Detection",      self)
    cand_map_action   = QtWidgets.QAction("MSK144 Sync Candidate Map",  self)
    iq_nb_action      = QtWidgets.QAction("Noise Blanker",              self)
    reporting_action  = QtWidgets.QAction("Reporting",                  self)
    trx_action        = QtWidgets.QAction("Transceiver and WSJT-X",     self)
    map65_action      = QtWidgets.QAction("MAP65 Export",               self)
    band_map_action   = QtWidgets.QAction("Band Map",                   self)
    roster_action     = QtWidgets.QAction("Roster",                     self)
    roster_action.setCheckable(True)
    roster_action.setToolTip("Needed-station roster in a browser window (filters, badges, Ctrl +/- zoom)")
    flex_action       = QtWidgets.QAction("Flex Radio",                 self)
    usrp_action       = QtWidgets.QAction("USRP B210",                  self)
    airspy_action     = QtWidgets.QAction("Airspy HF+",                 self)
    rtlsdr_action     = QtWidgets.QAction("RTL-SDR",                    self)
    sdrangel_action   = QtWidgets.QAction("SDRangel",                   self)
    sdrconnect_action = QtWidgets.QAction("SDRplay (SDRconnect)",       self)
    kiwi_action       = QtWidgets.QAction("KiwiSDR",                    self)
    # Toggle-style View entries — checked state mirrors window visibility.
    for act in (fg_action, det_action, sync_det_action, cand_map_action, iq_nb_action,
                reporting_action, trx_action, map65_action, band_map_action,
                flex_action, usrp_action, airspy_action, rtlsdr_action, sdrangel_action,
                sdrconnect_action, kiwi_action):
        act.setCheckable(True)
        act.setChecked(True)
        view_menu.addAction(act)
    # Analysis is action-style, not toggle-style: each click opens a
    # NEW analysis window for a captured WAV (multiple may be open at
    # once).
    analysis_action = QtWidgets.QAction("MSK144 Analysis Window…", self)
    view_menu.addAction(analysis_action)

    # ── Diagnostics menu ──────────────────────────────────────────────────────
    diagnostics_menu = menu_bar.addMenu("&Diagnostics")
    self.show_raw_power_action = QtWidgets.QAction(
        "Show raw MSK144 detection power (bypass pct25 normalisation)", self)
    self.show_raw_power_action.setCheckable(True)
    self.show_raw_power_action.setChecked(False)
    self.show_raw_power_action.setToolTip(
        "Detection heatmap shows raw squared-FFT power (dB) instead of "
        "dB-above-pct25.  Reveals persistent spurs and asymmetric noise-"
        "floor rolloffs that the rolling baseline normally absorbs.\n\n"
        "Detection-trigger logic is unaffected; only the heatmap display "
        "changes.  Adjust the detection colour-scale slider when toggling "
        "— raw dB has a different dynamic range from pair-metric dB."
    )
    self.show_raw_power_action.toggled.connect(self._on_show_raw_power_toggled)
    diagnostics_menu.addAction(self.show_raw_power_action)

    self.dump_state_action = QtWidgets.QAction("Save state snapshot…", self)
    self.dump_state_action.setToolTip(
        "Save a .npz file containing the rolling pct25 history, current "
        "pct25 baseline, noise-blanker state, and the detection-heatmap "
        "buffer.  Used to diagnose live-engine behaviour offline."
    )
    self.dump_state_action.triggered.connect(lambda: _save_state_snapshot(self))
    diagnostics_menu.addAction(self.dump_state_action)

    diagnostics_menu.addSeparator()
    self.block_pipeline_action = QtWidgets.QAction(
        "Test the new MSK144 decoder pipeline", self)
    self.block_pipeline_action.setCheckable(True)
    self.block_pipeline_action.setChecked(bool(getattr(self, "use_blocks", False)))
    self.block_pipeline_action.setToolTip(
        "For the side-by-side test of WS Skim's new MSK144 decoder pipeline.\n\n"
        "Ticked: the new pipeline finds and decodes the pings; the displays "
        "are unchanged.  Unticked (normal): the current decoder does it.  "
        "Takes effect within a second and resets to unticked on the next start."
    )
    self.block_pipeline_action.toggled.connect(self.set_block_pipeline_enabled)
    diagnostics_menu.addAction(self.block_pipeline_action)
    self.block_ab_action = QtWidgets.QAction(
        "Compare decoder pipelines on recordings…", self)
    self.block_ab_action.setToolTip(
        "Pick one or more recordings; WS Skim decodes each one with the "
        "current decoder and with the new pipeline and shows PASS or FAIL.  "
        "Runs in its own window; the live display keeps going."
    )
    from ..block_pipeline import launch_ab_tool as _launch_ab_tool
    self.block_ab_action.triggered.connect(lambda: _launch_ab_tool())
    diagnostics_menu.addAction(self.block_ab_action)

    # ── Help menu (always last) ───────────────────────────────────────────────
    help_menu = menu_bar.addMenu("&Help")
    about_action = QtWidgets.QAction("About WS Skim", self)
    about_action.triggered.connect(self._on_about)
    help_menu.addAction(about_action)
    from .update_ui import setup_update_check
    setup_update_check(self, help_menu)

    return {
        "menu_bar": menu_bar,
        "view_menu": view_menu,
        "airspy_action": airspy_action,
        "analysis_action": analysis_action,
        "band_map_action": band_map_action,
        "cand_map_action": cand_map_action,
        "det_action": det_action,
        "fg_action": fg_action,
        "flex_action": flex_action,
        "iq_nb_action": iq_nb_action,
        "kiwi_action": kiwi_action,
        "map65_action": map65_action,
        "reporting_action": reporting_action,
        "roster_action": roster_action,
        "rtlsdr_action": rtlsdr_action,
        "screenshot_action": screenshot_action,
        "sdrangel_action": sdrangel_action,
        "sdrconnect_action": sdrconnect_action,
        "sync_det_action": sync_det_action,
        "trx_action": trx_action,
        "usrp_action": usrp_action,
    }
