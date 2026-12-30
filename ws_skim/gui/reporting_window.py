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
"""Reporting panel window: My Station settings and outbound WSJT-X UDP to WS Hub."""

from PyQt5 import QtWidgets, QtCore


def setup_reporting_window(self, view_action):
    """Build the Reporting panel window and attach reporter to visualizer."""
    from .panel_window import _PanelWindow
    from .visualizer import _SETTINGS
    from ..output.reporting import Reporter

    win = _PanelWindow("WS Skim — Reporting", view_action, self, 'reporting_geometry')
    win.setMinimumSize(360, 360)
    layout = QtWidgets.QVBoxLayout(win)
    layout.setContentsMargins(8, 8, 8, 8)
    layout.setSpacing(6)
    self._reporting_win = win

    # ── My Station ────────────────────────────────────────────────────────────
    stn_grp  = QtWidgets.QGroupBox("My Station")
    stn_form = QtWidgets.QFormLayout(stn_grp)
    stn_form.setVerticalSpacing(4)
    stn_form.setHorizontalSpacing(8)

    self._rpt_mycall_edit = QtWidgets.QLineEdit(
        str(_SETTINGS.value('reporting_mycall', ''))
    )
    self._rpt_mycall_edit.setPlaceholderText("e.g. WA1HCO")
    self._rpt_mycall_edit.setMaxLength(12)
    stn_form.addRow("My Callsign:", self._rpt_mycall_edit)

    self._rpt_mygrid_edit = QtWidgets.QLineEdit(
        str(_SETTINGS.value('reporting_mygrid', ''))
    )
    self._rpt_mygrid_edit.setPlaceholderText("e.g. FN42")
    self._rpt_mygrid_edit.setMaxLength(8)
    stn_form.addRow("My Grid:", self._rpt_mygrid_edit)

    layout.addWidget(stn_grp)

    # ── WSJT-X UDP ────────────────────────────────────────────────────────────
    udp_grp  = QtWidgets.QGroupBox("WSJT-X UDP → WS Hub")
    udp_form = QtWidgets.QFormLayout(udp_grp)
    udp_form.setVerticalSpacing(4)
    udp_form.setHorizontalSpacing(8)

    self._rpt_wsjtx_cb = QtWidgets.QCheckBox("Enable")
    self._rpt_wsjtx_cb.setChecked(_SETTINGS.value('reporting_wsjtx_enabled', False, type=bool))
    self._rpt_wsjtx_cb.stateChanged.connect(lambda: _on_enable_changed(self))
    udp_form.addRow("", self._rpt_wsjtx_cb)

    from ..output.reporting import WSJTX_DEFAULT_HOST, WSJTX_DEFAULT_PORT
    self._rpt_wsjtx_host = QtWidgets.QLineEdit(
        str(_SETTINGS.value('reporting_wsjtx_host', WSJTX_DEFAULT_HOST))
    )
    self._rpt_wsjtx_host.setPlaceholderText(WSJTX_DEFAULT_HOST)
    self._rpt_wsjtx_host.setToolTip(
        "WS Hub listens on 224.0.0.73 (multicast, whole LAN) or 127.0.0.1 "
        "(this computer only). Port 2237 is the WSJT-X default."
    )
    udp_form.addRow("Host:", self._rpt_wsjtx_host)

    self._rpt_wsjtx_port = QtWidgets.QSpinBox()
    self._rpt_wsjtx_port.setRange(1024, 65535)
    try:
        self._rpt_wsjtx_port.setValue(int(_SETTINGS.value('reporting_wsjtx_port', WSJTX_DEFAULT_PORT)))
    except (ValueError, TypeError):
        self._rpt_wsjtx_port.setValue(WSJTX_DEFAULT_PORT)
    udp_form.addRow("Port:", self._rpt_wsjtx_port)

    self._rpt_instance_ids = QtWidgets.QLabel("—")
    self._rpt_instance_ids.setWordWrap(True)
    self._rpt_instance_ids.setTextInteractionFlags(
        QtCore.Qt.TextSelectableByMouse)
    self._rpt_instance_ids.setStyleSheet(
        "QLabel { color: #333; font-family: monospace; }")
    self._rpt_instance_ids.setToolTip(
        "Each id is one emulated WSJT-X instance that WS Hub will show, "
        "named from the radio, band, mode and the dial's kHz within the band "
        "(SKIM-FLEX-40m-FT8-74 is 7074 kHz). A region is listed once it "
        "decodes something and drops off after 8 quiet periods."
    )
    udp_form.addRow("Instances:", self._rpt_instance_ids)

    layout.addWidget(udp_grp)

    # ── Apply button ──────────────────────────────────────────────────────────
    apply_btn = QtWidgets.QPushButton("Apply")
    apply_btn.clicked.connect(lambda: _on_reporting_apply(self))
    layout.addWidget(apply_btn)

    # ── Status ────────────────────────────────────────────────────────────────
    stat_grp  = QtWidgets.QGroupBox("Status")
    stat_form = QtWidgets.QFormLayout(stat_grp)
    stat_form.setVerticalSpacing(3)
    stat_form.setHorizontalSpacing(8)

    def _slbl(attr, init="—"):
        lbl = QtWidgets.QLabel(init)
        lbl.setStyleSheet("QLabel { color: #1a6b1a; font-family: monospace; }")
        setattr(self, attr, lbl)
        return lbl

    stat_form.addRow("UDP packets sent:", _slbl("_rpt_udp_sent_val"))
    stat_form.addRow("Last error:", _slbl("_rpt_error_val", "none"))
    layout.addWidget(stat_grp)

    layout.addStretch()

    # ── Instantiate Reporter and apply saved settings ────────────────────────
    # Defer the apply via singleShot(0) so setup_ui is not held up.
    self.reporter = Reporter()
    QtCore.QTimer.singleShot(0, lambda: (_on_reporting_apply(self),
                                          self.reporter.start()))


def _on_enable_changed(self):
    """Save enable checkboxes immediately and push to Reporter — no Apply needed."""
    from .visualizer import _SETTINGS
    wsjtx_en = self._rpt_wsjtx_cb.isChecked()
    _SETTINGS.setValue('reporting_wsjtx_enabled', wsjtx_en)
    rpt = getattr(self, 'reporter', None)
    if rpt is not None:
        rpt.apply_settings(
            rpt.my_call, rpt.my_grid,
            wsjtx_en, rpt.wsjtx_host, rpt.wsjtx_port,
        )


def _on_reporting_apply(self):
    """Read UI fields, persist to QSettings, push to Reporter."""
    from .visualizer import _SETTINGS

    my_call  = self._rpt_mycall_edit.text().strip().upper()
    my_grid  = self._rpt_mygrid_edit.text().strip().upper()
    wsjtx_en = self._rpt_wsjtx_cb.isChecked()
    wsjtx_h  = self._rpt_wsjtx_host.text().strip()
    wsjtx_p  = self._rpt_wsjtx_port.value()

    _SETTINGS.setValue('reporting_mycall',          my_call)
    _SETTINGS.setValue('reporting_mygrid',           my_grid)
    _SETTINGS.setValue('reporting_wsjtx_enabled',    wsjtx_en)
    _SETTINGS.setValue('reporting_wsjtx_host',       wsjtx_h)
    _SETTINGS.setValue('reporting_wsjtx_port',       wsjtx_p)

    rpt = getattr(self, 'reporter', None)
    if rpt is not None:
        rpt.apply_settings(my_call, my_grid, wsjtx_en, wsjtx_h, wsjtx_p)


def update_reporting_window(self):
    """Refresh status labels — called from update_source_windows at 10 Hz."""
    rpt = getattr(self, 'reporter', None)
    if rpt is None:
        return

    def _set(attr, text):
        lbl = getattr(self, attr, None)
        if lbl is not None:
            lbl.setText(text)

    ids = []
    getter = getattr(rpt, "instance_ids", None)
    if callable(getter):
        ids = getter()
    _set('_rpt_instance_ids', ", ".join(ids) if ids else "—")
    _set('_rpt_udp_sent_val',    f"{rpt.stat_udp_sent:,}")
    err = rpt.stat_last_error or "none"
    lbl = getattr(self, '_rpt_error_val', None)
    if lbl is not None:
        lbl.setText(err)
        lbl.setStyleSheet(
            f"QLabel {{ color: {'#b71c1c' if rpt.stat_last_error else '#1a6b1a'}; "
            f"font-family: monospace; }}"
        )
