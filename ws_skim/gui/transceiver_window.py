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
"""View → Transceiver and WSJT-X: click-to-work settings for the existing radio."""
from __future__ import annotations

from PyQt5 import QtWidgets, QtCore

from ..wsjtx import click_to_work
from ..wsjtx import rigctl as _rigctl

_FSZ = "10pt"
_FONT = "monospace"
_GRP_SS = (
    f"QGroupBox {{ font-family: {_FONT}; font-size: {_FSZ}; }}"
    f"QGroupBox::title {{ font-family: {_FONT}; font-size: {_FSZ}; }}"
    f"QLabel {{ font-family: {_FONT}; font-size: {_FSZ}; }}"
)
_MODE_CHOICES = [
    (_rigctl.SETTING_PKTUSB, "PKTUSB (DATA-USB)"),
    (_rigctl.SETTING_USB, "USB"),
    (_rigctl.SETTING_LEAVE, "Leave unchanged"),
]


def setup_transceiver_window(self, view_action):
    """Build the Transceiver and WSJT-X settings window."""
    from .panel_window import _PanelWindow
    from .visualizer import _SETTINGS

    click_to_work.load_trx_settings(self)
    win = _PanelWindow("Transceiver and WSJT-X", view_action, self, "trx_geometry")
    win.setMinimumWidth(360)
    self._trx_win = win
    layout = QtWidgets.QVBoxLayout(win)
    layout.setContentsMargins(8, 8, 8, 8)

    grp, form = QtWidgets.QGroupBox("Click to work"), QtWidgets.QFormLayout()
    grp.setStyleSheet(_GRP_SS)
    grp.setLayout(form)

    host = QtWidgets.QLineEdit(str(getattr(self, "_trx_rigctl_host", "") or "localhost"))
    host.setStyleSheet(f"QLineEdit {{ font-family: {_FONT}; font-size: {_FSZ}; }}")
    host.setToolTip("The hamlib NET rigctl host your WSJT-X already uses for this radio.")
    port = QtWidgets.QSpinBox()
    port.setRange(1, 65535)
    port.setValue(int(getattr(self, "_trx_rigctl_port", 0) or 4532))
    port.setStyleSheet(f"QSpinBox {{ font-family: {_FONT}; font-size: {_FSZ}; }}")
    port.setToolTip("The hamlib NET rigctl port your WSJT-X already uses (4532 on this station).")

    def _save_host(text, settings=_SETTINGS):
        self._trx_rigctl_host = text.strip() or "localhost"
        settings.setValue("trx_rigctl_host", self._trx_rigctl_host)

    def _save_port(value, settings=_SETTINGS):
        self._trx_rigctl_port = int(value)
        settings.setValue("trx_rigctl_port", int(value))

    host.textChanged.connect(_save_host)
    port.valueChanged.connect(_save_port)
    self._trx_host_edit = host
    self._trx_port_spin = port
    form.addRow("Rig control host:", host)
    form.addRow("Rig control port:", port)

    inst = QtWidgets.QComboBox()
    inst.setStyleSheet(f"QComboBox {{ font-family: {_FONT}; font-size: {_FSZ}; }}")
    inst.setToolTip("Which WSJT-X to hand the station to. Auto picks the one on this band.")
    self._trx_inst_combo = inst
    form.addRow("WSJT-X:", inst)

    def _save_inst(text, settings=_SETTINGS):
        mid = "" if text.startswith("Auto") else text
        self._trx_wsjtx_id = mid
        settings.setValue("trx_wsjtx_id", mid)

    inst.currentTextChanged.connect(_save_inst)

    mode = QtWidgets.QComboBox()
    mode.setStyleSheet(f"QComboBox {{ font-family: {_FONT}; font-size: {_FSZ}; }}")
    for value, label in _MODE_CHOICES:
        mode.addItem(label, value)
    want = click_to_work.digital_mode_setting(self)
    idx = max(0, mode.findData(want))
    mode.setCurrentIndex(idx)
    mode.setToolTip(
        "If the radio is in SSB or CW, a same-band click first switches it\n"
        "to this mode (the one WSJT-X uses for contacts), then sets the\n"
        "frequency.  The earlier mode is put back after the contact is\n"
        "logged or cancelled.  Already-data modes are left alone."
    )

    def _save_mode(_i, settings=_SETTINGS, box=mode):
        self._trx_digital_mode = box.currentData()
        settings.setValue("trx_digital_mode", self._trx_digital_mode)

    mode.currentIndexChanged.connect(_save_mode)
    self._trx_mode_combo = mode
    form.addRow("Radio mode for digital contacts:", mode)

    mins = QtWidgets.QSpinBox()
    mins.setRange(1, 60)
    mins.setValue(click_to_work.restore_minutes(self))
    mins.setSuffix(" minutes")
    mins.setStyleSheet(f"QSpinBox {{ font-family: {_FONT}; font-size: {_FSZ}; }}")
    mins.setToolTip(
        "If no transmit happens for this long after a click, WS Skim puts\n"
        "the radio back on its earlier frequency and mode."
    )

    def _save_mins(value, settings=_SETTINGS):
        self._trx_restore_minutes = int(value)
        settings.setValue("trx_restore_minutes", int(value))

    mins.valueChanged.connect(_save_mins)
    self._trx_restore_spin = mins
    form.addRow("Return the radio after no transmit for:", mins)

    back = QtWidgets.QPushButton("Return the radio now")
    back.setStyleSheet(f"QPushButton {{ font-family: {_FONT}; font-size: {_FSZ}; }}")
    back.setToolTip("Put the radio back on the frequency and mode it had before the last click.")
    back.clicked.connect(lambda: _on_return_radio(self))
    self._trx_return_btn = back
    form.addRow(back)

    status = QtWidgets.QLabel("WSJT-X: not heard yet")
    status.setWordWrap(True)
    status.setStyleSheet(f"QLabel {{ font-family: {_FONT}; font-size: {_FSZ}; color: #333333; }}")
    self._trx_status_val = status
    form.addRow(status)
    layout.addWidget(grp)
    layout.addStretch(1)

    timer = QtCore.QTimer(win)
    timer.setInterval(2000)
    timer.timeout.connect(lambda: _refresh_trx_window(self))
    timer.start()
    self._trx_timer = timer
    click_to_work.session_tick(self)
    _refresh_trx_window(self)


def _on_return_radio(self) -> None:
    res = click_to_work.cancel_restore(self)
    _refresh_trx_window(self)
    if not res.get("ok"):
        QtWidgets.QMessageBox.information(self._trx_win, "Return the radio", res.get("message") or "")


def _refresh_trx_window(self) -> None:
    click_to_work.session_tick(self)
    st = click_to_work.state(self)
    lbl = getattr(self, "_trx_status_val", None)
    if lbl is not None:
        parts = [st.get("text") or ""]
        ev = st.get("event") or ""
        if ev and ev not in parts[0]:
            parts.append(ev)
        lbl.setText("\n".join(p for p in parts if p))
    btn = getattr(self, "_trx_return_btn", None)
    if btn is not None:
        btn.setEnabled(bool(st.get("can_restore")))
    combo = getattr(self, "_trx_inst_combo", None)
    lk = click_to_work.operator_link(self, create=False)
    if combo is None:
        return
    heard = (lk.heard() if lk is not None else [])
    want = ["Auto (the one on this band)"] + heard
    current = combo.currentText()
    if [combo.itemText(i) for i in range(combo.count())] != want:
        combo.blockSignals(True)
        combo.clear()
        combo.addItems(want)
        mid = str(getattr(self, "_trx_wsjtx_id", "") or "")
        if mid and mid in heard:
            combo.setCurrentText(mid)
        elif current in want:
            combo.setCurrentText(current)
        else:
            combo.setCurrentIndex(0)
        combo.blockSignals(False)
