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
"""Main window menu bar: File (receivers, captures), View, Mode, Diagnostics and Help.
"""

from PyQt5 import QtWidgets
from .captures import _save_state_snapshot


def build_menus(self):
    """Build the menu bar (File, View, Mode, Diagnostics, Help) and return the
    actions setup_ui wires to panel windows.
    """
    # ── Menu bar ──────────────────────────────────────────────────────────────
    menu_bar = self.menuBar()

    file_menu = menu_bar.addMenu("&File")

    captures_menu = file_menu.addMenu("Captures")
    open_capture_action = QtWidgets.QAction("Open Capture...", self)
    open_capture_action.triggered.connect(self._on_open_capture)
    captures_menu.addAction(open_capture_action)
    browse_captures_action = QtWidgets.QAction("Browse Captures Folder", self)
    browse_captures_action.triggered.connect(self._on_browse_captures)
    captures_menu.addAction(browse_captures_action)
    file_menu.addSeparator()

    self.source_action_group = QtWidgets.QActionGroup(self)
    self.source_action_group.setExclusive(True)

    self.source_radio_action = QtWidgets.QAction("Flex Radio", self)
    self.source_radio_action.setCheckable(True)
    self.source_radio_action.setChecked(False)
    self.source_radio_action.triggered.connect(self.on_select_source_radio)
    self.source_action_group.addAction(self.source_radio_action)
    file_menu.addAction(self.source_radio_action)

    self.source_usrp_action = QtWidgets.QAction("USRP B210", self)
    self.source_usrp_action.setCheckable(True)
    self.source_usrp_action.triggered.connect(self.on_select_source_usrp)
    self.source_action_group.addAction(self.source_usrp_action)
    file_menu.addAction(self.source_usrp_action)

    self.source_airspy_action = QtWidgets.QAction("Airspy HF+", self)
    self.source_airspy_action.setCheckable(True)
    self.source_airspy_action.triggered.connect(self.on_select_source_airspy)
    self.source_action_group.addAction(self.source_airspy_action)
    file_menu.addAction(self.source_airspy_action)

    self.source_rtlsdr_action = QtWidgets.QAction("NESDR Smart (RTL-SDR)", self)
    self.source_rtlsdr_action.setCheckable(True)
    self.source_rtlsdr_action.triggered.connect(self.on_select_source_rtlsdr)
    self.source_action_group.addAction(self.source_rtlsdr_action)
    file_menu.addAction(self.source_rtlsdr_action)

    self.source_sdrangel_action = QtWidgets.QAction("SDRangel", self)
    self.source_sdrangel_action.setCheckable(True)
    self.source_sdrangel_action.triggered.connect(self.on_select_source_sdrangel)
    self.source_action_group.addAction(self.source_sdrangel_action)
    file_menu.addAction(self.source_sdrangel_action)

    self.source_sdrconnect_action = QtWidgets.QAction("SDRplay (SDRconnect)", self)
    self.source_sdrconnect_action.setCheckable(True)
    self.source_sdrconnect_action.triggered.connect(self.on_select_source_sdrconnect)
    self.source_action_group.addAction(self.source_sdrconnect_action)
    file_menu.addAction(self.source_sdrconnect_action)

    self.source_kiwi_action = QtWidgets.QAction("KiwiSDR", self)
    self.source_kiwi_action.setCheckable(True)
    self.source_kiwi_action.triggered.connect(self.on_select_source_kiwi)
    self.source_action_group.addAction(self.source_kiwi_action)
    file_menu.addAction(self.source_kiwi_action)

    self.source_wav_action = QtWidgets.QAction("WAV File", self)
    self.source_wav_action.setCheckable(True)
    self.source_wav_action.triggered.connect(self.on_select_source_wav)
    self.source_action_group.addAction(self.source_wav_action)
    file_menu.addAction(self.source_wav_action)
    file_menu.addSeparator()
    screenshot_action  = QtWidgets.QAction("Screenshots",          self)
    screenshot_action.setCheckable(True)
    screenshot_action.setChecked(False)
    file_menu.addAction(screenshot_action)

    view_menu = menu_bar.addMenu("&View")

    help_menu    = menu_bar.addMenu("&Help")
    about_action = QtWidgets.QAction("About WS Skim", self)
    about_action.triggered.connect(self._on_about)
    help_menu.addAction(about_action)
    from .update_ui import setup_update_check
    setup_update_check(self, help_menu)

    fg_action          = QtWidgets.QAction("MSK144 Fast Graph",          self)
    det_action         = QtWidgets.QAction("MSK144 Tone Detection SNR",   self)
    sync_det_action    = QtWidgets.QAction("MSK144 Sync Detection",       self)
    cand_map_action    = QtWidgets.QAction("MSK144 Sync Candidate Map",   self)
    iq_nb_action       = QtWidgets.QAction("Noise Blanker",  self)
    reporting_action   = QtWidgets.QAction("Reporting",            self)
    trx_action         = QtWidgets.QAction("Transceiver and WSJT-X", self)
    map65_action       = QtWidgets.QAction("MAP65 Export",         self)
    band_map_action    = QtWidgets.QAction("Band Map",            self)
    roster_action      = QtWidgets.QAction("Roster",              self)
    roster_action.setCheckable(True)
    roster_action.setToolTip("Needed-station roster in a browser window (filters, badges, Ctrl +/- zoom)")
    flex_action        = QtWidgets.QAction("Flex Radio",           self)
    usrp_action        = QtWidgets.QAction("USRP B210",            self)
    airspy_action      = QtWidgets.QAction("Airspy HF+",           self)
    rtlsdr_action      = QtWidgets.QAction("RTL-SDR",              self)
    sdrangel_action    = QtWidgets.QAction("SDRangel",             self)
    sdrconnect_action  = QtWidgets.QAction("SDRplay (SDRconnect)", self)
    kiwi_action        = QtWidgets.QAction("KiwiSDR",              self)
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
    # once).  Making it checkable would mean "checked = window open"
    # but with N windows that semantic doesn't fit; non-checkable keeps
    # the menu honest.
    analysis_action    = QtWidgets.QAction("MSK144 Analysis Window…", self)
    view_menu.addAction(analysis_action)

    # ── Diagnostics menu ──────────────────────────────────────────────────────
    # Diagnostic toggles that affect *display only* (detection logic remains
    # unchanged).  Not persisted across runs — accidentally leaving a
    # diagnostic mode on between sessions would confuse the live operator.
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

    # Save a snapshot of every internal array that feeds the detection /
    # sync displays.  Operator-triggered so we can compare live-engine
    # state against what offline tests produce.  Used to chase
    # phenomena (e.g. heatmap banding) that only manifest in
    # long-running live sessions.
    self.dump_state_action = QtWidgets.QAction(
        "Save state snapshot…", self)
    self.dump_state_action.setToolTip(
        "Save a .npz file containing the rolling pct25 history, current "
        "pct25 baseline, noise-blanker state, and the detection-heatmap "
        "buffer.  Used to diagnose live-engine behaviour offline."
    )
    self.dump_state_action.triggered.connect(
        lambda: _save_state_snapshot(self)
    )
    diagnostics_menu.addAction(self.dump_state_action)

    # Block-pipeline A/B bake-in switch (docs/block-ab-bake-in.md).  Off by
    # default and not persisted, like the other diagnostics toggles.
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

    return {"menu_bar": menu_bar, "view_menu": view_menu, "airspy_action": airspy_action, "analysis_action": analysis_action, "band_map_action": band_map_action, "cand_map_action": cand_map_action, "det_action": det_action, "fg_action": fg_action, "flex_action": flex_action, "iq_nb_action": iq_nb_action, "kiwi_action": kiwi_action, "map65_action": map65_action, "reporting_action": reporting_action, "roster_action": roster_action, "rtlsdr_action": rtlsdr_action, "screenshot_action": screenshot_action, "sdrangel_action": sdrangel_action, "sdrconnect_action": sdrconnect_action, "sync_det_action": sync_det_action, "trx_action": trx_action, "usrp_action": usrp_action}
