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
"""KiwiSDR window: the slot table (enable, preset, frequency), AGC and retune.
"""

from PyQt5 import QtWidgets, QtCore
import logging
from .common import _form_group

log = logging.getLogger(__name__)


def setup_kiwi_window(self, view_action):
    """Build the KiwiSDR source window: host, port, and per-slot enable/tune."""
    from ..ui import _PanelWindow
    from ...sources.control.kiwi import _load_kiwi_plan
    from ...sources.kiwi_slots import PRESET_LABELS, MAX_SLOTS, MIN_FREQ_MHZ, MAX_FREQ_MHZ

    win = _PanelWindow("WS Skim — KiwiSDR", view_action, self, 'kiwi_geometry')
    win.setMinimumSize(620, 520)
    layout = QtWidgets.QVBoxLayout(win)
    layout.setContentsMargins(8, 8, 8, 8)
    layout.setSpacing(6)
    self._kiwi_win = win
    plan = _load_kiwi_plan(self)
    self._kiwi_plan = plan

    help_lbl = QtWidgets.QLabel(
        "WS Skim talks to the KiwiSDR over the network and asks for IQ from "
        "each slot you enable.  It does not use the KiwiSDR web page.  Each "
        "slot is about 12 kHz wide and can be tuned anywhere from 0 to 30 MHz.  "
        "\u201cCentred\u201d bands put the middle of that 12 kHz between the FT8 "
        "and FT4 sub-bands where both fit (80, 30, 20, 17 and 12 m), and on FT8 "
        "where they are too far apart (40, 15 and 10 m).  Type a centre "
        "frequency, or drag the band left or right in Band Activity: the two "
        "stay in step.  All enabled slots decode at once, but the Kiwi has only "
        "so many channels and other users share them, so WS Skim only lets you "
        "turn on as many slots as are free.  Click-to-work still uses your "
        "transceiver, not these slots.")
    help_lbl.setWordWrap(True)
    help_lbl.setStyleSheet("QLabel { color: #444444; }")
    layout.addWidget(help_lbl)

    conn_grp, conn_form = _form_group("Settings")
    self._kiwi_host_edit = QtWidgets.QLineEdit(plan.host)
    self._kiwi_host_edit.setToolTip("KiwiSDR address, for example kiwisdr.local or 192.168.1.198")
    self._kiwi_host_edit.editingFinished.connect(lambda: _apply_kiwi_settings(self))
    conn_form.addRow("Host:", self._kiwi_host_edit)
    self._kiwi_port_spin = QtWidgets.QSpinBox()
    self._kiwi_port_spin.setRange(1, 65535)
    self._kiwi_port_spin.setValue(plan.port)
    self._kiwi_port_spin.setToolTip("KiwiSDR web port (8073 unless you changed it)")
    self._kiwi_port_spin.editingFinished.connect(lambda: _apply_kiwi_settings(self))
    conn_form.addRow("Port:", self._kiwi_port_spin)
    self._kiwi_pass_edit = QtWidgets.QLineEdit(plan.password)
    self._kiwi_pass_edit.setEchoMode(QtWidgets.QLineEdit.Password)
    self._kiwi_pass_edit.setToolTip("User password, if this Kiwi requires one.  Leave blank if it does not.")
    self._kiwi_pass_edit.editingFinished.connect(lambda: _apply_kiwi_settings(self))
    conn_form.addRow("Password:", self._kiwi_pass_edit)
    self._kiwi_tlimit_edit = QtWidgets.QLineEdit(plan.tlimit_password)
    self._kiwi_tlimit_edit.setEchoMode(QtWidgets.QLineEdit.Password)
    self._kiwi_tlimit_edit.setToolTip(
        "Time-limit password, if this Kiwi cuts off visitors after a number of minutes.  "
        "A Kiwi on your own network usually does not need one.")
    self._kiwi_tlimit_edit.editingFinished.connect(lambda: _apply_kiwi_settings(self))
    conn_form.addRow("Time-limit password:", self._kiwi_tlimit_edit)
    from ...sources.kiwi_source import DEFAULT_MAN_GAIN, MAN_GAIN_MAX, MAN_GAIN_MIN
    self._kiwi_agc_cb = QtWidgets.QCheckBox("On")
    self._kiwi_agc_cb.setChecked(bool(plan.agc))
    self._kiwi_agc_cb.setToolTip(
        "Leave this off so the band noise stays at a steady level when strong "
        "FT8 or FT4 signals appear in the slot.  Every slot then uses the same "
        "fixed gain, set below.  Tick it only if you want the Kiwi to turn the "
        "gain down around strong signals, which also drops the noise floor.")
    self._kiwi_agc_cb.toggled.connect(lambda _on: _on_kiwi_agc(self))
    conn_form.addRow("AGC:", self._kiwi_agc_cb)
    self._kiwi_gain_spin = QtWidgets.QSpinBox()
    self._kiwi_gain_spin.setRange(MAN_GAIN_MIN, MAN_GAIN_MAX)
    self._kiwi_gain_spin.setSuffix(" dB")
    self._kiwi_gain_spin.setValue(int(plan.man_gain))
    self._kiwi_gain_spin.setEnabled(not bool(plan.agc))
    self._kiwi_gain_spin.setToolTip(
        "Fixed gain for every slot, in dB, used when AGC is off.  "
        "%d dB is the Kiwi's usual manual setting.  Raise it if the "
        "waterfall is too quiet, lower it if strong signals clip."
        % DEFAULT_MAN_GAIN)
    self._kiwi_gain_spin.editingFinished.connect(lambda: _on_kiwi_agc(self))
    conn_form.addRow("Manual gain:", self._kiwi_gain_spin)
    layout.addWidget(conn_grp)

    slots_grp = QtWidgets.QGroupBox("Receive channels")
    grid = QtWidgets.QGridLayout(slots_grp)
    grid.setContentsMargins(8, 8, 8, 8)
    grid.setHorizontalSpacing(8)
    grid.setVerticalSpacing(4)
    for col, title in enumerate(("Ch", "On", "Band", "Centre (MHz)", "Status")):
        hdr = QtWidgets.QLabel(title)
        hdr.setStyleSheet("QLabel { color: #444444; }")
        grid.addWidget(hdr, 0, col)
    self._kiwi_slot_rows = []
    for i in range(MAX_SLOTS):
        slot = plan.slots[i]
        chan = QtWidgets.QLabel("\u2014")
        chan.setAlignment(QtCore.Qt.AlignCenter)
        chan.setToolTip("The Kiwi's receive channel number (0 to 7).")
        chan.setStyleSheet("QLabel { color: #444444; }")
        enable = QtWidgets.QCheckBox()
        enable.setChecked(slot.enabled)
        enable.setToolTip("Use this KiwiSDR receive channel.  Each enabled slot "
                          "holds one of the Kiwi's channels, shared with every "
                          "other user, including the Kiwi's own web page.")
        enable.toggled.connect(lambda _checked, idx=i: _on_kiwi_slot_enable(self, idx))
        preset = QtWidgets.QComboBox()
        preset.addItems(list(PRESET_LABELS))
        preset.setCurrentText(slot.preset_label())
        preset.setToolTip("\u201cCentred\u201d puts the band's FT8 (and FT4, where it fits "
                          "in 12 kHz) sub-bands in the middle of the slot.  The other "
                          "entries tune exactly to a standard FT8 or FT4 dial.  Custom "
                          "means a frequency you typed or dragged.")
        preset.currentTextChanged.connect(lambda label, idx=i: _on_kiwi_slot_preset(self, idx, label))
        freq = QtWidgets.QDoubleSpinBox()
        freq.setDecimals(6)
        freq.setRange(MIN_FREQ_MHZ, MAX_FREQ_MHZ)
        freq.setSingleStep(0.001)
        freq.setValue(slot.freq_mhz)
        freq.setToolTip("The frequency in the middle of the slot's 12 kHz, in megahertz.  "
                        "A stock Kiwi covers 0 to 30 MHz.  Dragging the waterfall in "
                        "Band Activity changes this too.")
        freq.editingFinished.connect(lambda idx=i: _on_kiwi_slot_freq(self, idx))
        status = QtWidgets.QLabel("Off")
        status.setWordWrap(True)
        status.setMinimumWidth(200)
        grid.addWidget(chan, i + 1, 0)
        grid.addWidget(enable, i + 1, 1)
        grid.addWidget(preset, i + 1, 2)
        grid.addWidget(freq, i + 1, 3)
        grid.addWidget(status, i + 1, 4)
        self._kiwi_slot_rows.append({
            "chan": chan, "enable": enable, "preset": preset, "freq": freq,
            "status": status,
        })

    layout.addWidget(slots_grp)
    self._kiwi_status_val = QtWidgets.QLabel("")
    self._kiwi_status_val.setWordWrap(True)
    self._kiwi_status_val.setStyleSheet("QLabel { color: #444444; }")
    layout.addWidget(self._kiwi_status_val)
    layout.addStretch()
    _sync_kiwi_slot_rows(self)


def _kiwi_slot_index_for_row(self, index: int) -> int | None:
    """The plan slot behind a window row, or None if the row is not ours to change."""
    plan = getattr(self, "_kiwi_plan", None)
    if plan is None or index < 0:
        return None
    rows = plan.channel_rows()
    if index >= len(rows) or rows[index].kind == "other":
        return None
    return rows[index].slot_index


def _on_kiwi_slot_enable(self, index: int) -> None:
    from ...sources.control.kiwi import _save_kiwi_plan, _reconcile_kiwi_slots
    plan = getattr(self, "_kiwi_plan", None)
    rows = getattr(self, "_kiwi_slot_rows", None)
    if plan is None or not rows:
        return
    slot_index = _kiwi_slot_index_for_row(self, index)
    if slot_index is None:
        rows[index]["enable"].blockSignals(True)
        rows[index]["enable"].setChecked(False)
        rows[index]["enable"].blockSignals(False)
        _sync_kiwi_slot_rows(self)
        return
    wanted = rows[index]["enable"].isChecked()
    if not plan.set_enabled(slot_index, wanted):
        # Refused: the Kiwi has no free channel.  The row's status says why.
        rows[index]["enable"].blockSignals(True)
        rows[index]["enable"].setChecked(False)
        rows[index]["enable"].blockSignals(False)
    _save_kiwi_plan(self, plan)
    if getattr(self, "source_mode", "") == "kiwi":
        _reconcile_kiwi_slots(self)
    _sync_kiwi_slot_rows(self)


def _on_kiwi_slot_preset(self, index: int, label: str) -> None:
    from ...sources.kiwi_slots import CUSTOM_LABEL
    from ...sources.control.kiwi import _save_kiwi_plan, _reconcile_kiwi_slots
    plan = getattr(self, "_kiwi_plan", None)
    rows = getattr(self, "_kiwi_slot_rows", None)
    slot_index = _kiwi_slot_index_for_row(self, index)
    if plan is None or not rows or slot_index is None or label == CUSTOM_LABEL:
        return
    plan.set_preset(slot_index, label)
    row = rows[index]
    row["freq"].blockSignals(True)
    row["freq"].setValue(plan.slots[slot_index].freq_mhz)
    row["freq"].blockSignals(False)
    _save_kiwi_plan(self, plan)
    if getattr(self, "source_mode", "") == "kiwi":
        _reconcile_kiwi_slots(self)
    _sync_kiwi_slot_rows(self)


def _on_kiwi_slot_freq(self, index: int) -> None:
    from ...sources.control.kiwi import _save_kiwi_plan, _reconcile_kiwi_slots
    plan = getattr(self, "_kiwi_plan", None)
    rows = getattr(self, "_kiwi_slot_rows", None)
    slot_index = _kiwi_slot_index_for_row(self, index)
    if plan is None or not rows or slot_index is None:
        return
    value = rows[index]["freq"].value()
    ok = plan.set_freq_mhz(slot_index, value)
    if not ok:
        rows[index]["freq"].blockSignals(True)
        rows[index]["freq"].setValue(plan.slots[slot_index].freq_mhz)
        rows[index]["freq"].blockSignals(False)
    else:
        rows[index]["preset"].blockSignals(True)
        rows[index]["preset"].setCurrentText(plan.slots[slot_index].preset_label())
        rows[index]["preset"].blockSignals(False)
    _save_kiwi_plan(self, plan)
    if ok and getattr(self, "source_mode", "") == "kiwi":
        _reconcile_kiwi_slots(self)
    _sync_kiwi_slot_rows(self)


def retune_kiwi_slot(self, index: int, freq_mhz: float) -> bool:
    """Move slot ``index`` to a new centre (Band Activity drag).  The Kiwi
    window's frequency box follows, and the Kiwi channel is retuned."""
    from ...sources.control.kiwi import _save_kiwi_plan, _reconcile_kiwi_slots
    plan = getattr(self, "_kiwi_plan", None)
    if plan is None:
        return False
    freq = round(float(freq_mhz), 4)             # 100 Hz steps
    if abs(freq - plan.slots[index].freq_mhz) < 1e-9:
        return True
    if not plan.set_freq_mhz(index, freq):
        return False
    _save_kiwi_plan(self, plan)
    if getattr(self, "source_mode", "") == "kiwi":
        _reconcile_kiwi_slots(self)
    _sync_kiwi_slot_rows(self)
    return True


def _on_kiwi_agc(self) -> None:
    """Save the AGC checkbox and manual gain, and apply them to live slots."""
    from ...sources.control.kiwi import _save_kiwi_plan, _apply_kiwi_agc
    from ...sources.kiwi_source import clamp_man_gain
    plan = getattr(self, "_kiwi_plan", None)
    if plan is None:
        return
    plan.agc = bool(self._kiwi_agc_cb.isChecked())
    plan.man_gain = clamp_man_gain(self._kiwi_gain_spin.value())
    self._kiwi_gain_spin.setEnabled(not plan.agc)
    _save_kiwi_plan(self, plan)
    _apply_kiwi_agc(self)


def _apply_kiwi_settings(self) -> None:
    from ...sources.control.kiwi import _load_kiwi_plan, _save_kiwi_plan, _reconcile_kiwi_slots, _stop_kiwi_source

    plan = getattr(self, "_kiwi_plan", None) or _load_kiwi_plan(self)
    self._kiwi_plan = plan
    plan.host = self._kiwi_host_edit.text().strip() or plan.host
    plan.port = int(self._kiwi_port_spin.value())
    plan.password = self._kiwi_pass_edit.text()
    plan.tlimit_password = self._kiwi_tlimit_edit.text()
    _save_kiwi_plan(self, plan)
    if getattr(self, "source_mode", "") == "kiwi":
        # Host or password changes need a fresh connection.
        _stop_kiwi_source(self)
        _reconcile_kiwi_slots(self)
    _sync_kiwi_slot_rows(self)


def _sync_kiwi_slot_rows(self) -> None:
    """Refresh slot-row widgets from the plan, without looping signals."""
    plan = getattr(self, "_kiwi_plan", None)
    rows = getattr(self, "_kiwi_slot_rows", None)
    if plan is None or not rows:
        return
    agc_cb = getattr(self, "_kiwi_agc_cb", None)
    gain = getattr(self, "_kiwi_gain_spin", None)
    if agc_cb is not None and agc_cb.isChecked() != bool(plan.agc):
        agc_cb.blockSignals(True)
        agc_cb.setChecked(bool(plan.agc))
        agc_cb.blockSignals(False)
    if gain is not None:
        if gain.value() != int(plan.man_gain) and not gain.hasFocus():
            gain.blockSignals(True)
            gain.setValue(int(plan.man_gain))
            gain.blockSignals(False)
        gain.setEnabled(not bool(plan.agc))
    views = plan.channel_rows()
    for i, row in enumerate(rows):
        visible = i < len(views)
        for w in row.values():
            w.setVisible(visible)
        if not visible:
            continue
        view = views[i]
        chan = row.get("chan")
        if chan is not None:
            chan.setText(view.channel_label())
            if view.channel is None:
                chan.setToolTip(
                    "The Kiwi assigns a channel number when the slot connects.  "
                    "It is shown once the users list has been read.")
            else:
                chan.setToolTip(
                    "Kiwi receive channel %d (channels are numbered 0 to %d)."
                    % (view.channel, plan.users_max - 1))
        if view.kind == "other":
            row["enable"].blockSignals(True)
            row["enable"].setChecked(False)
            row["enable"].blockSignals(False)
            row["enable"].setEnabled(False)
            row["enable"].setToolTip(
                "This channel is in use by another user, including the Kiwi's "
                "own web page.  " + plan.load_text())
            row["preset"].setVisible(False)
            row["freq"].setVisible(False)
            row["status"].setText(view.other_status())
            row["status"].setStyleSheet("QLabel { color: #8b1a1a; }")
            continue
        row["preset"].setVisible(True)
        row["freq"].setVisible(True)
        slot = plan.slots[view.slot_index] if view.slot_index is not None else None
        enabled = bool(slot and slot.enabled)
        if row["enable"].isChecked() != enabled:
            row["enable"].blockSignals(True)
            row["enable"].setChecked(enabled)
            row["enable"].blockSignals(False)
        can_turn_on = enabled or view.kind == "free" or plan.free_slots() > 0
        row["enable"].setEnabled(can_turn_on and view.slot_index is not None)
        if enabled:
            row["enable"].setToolTip("Use this KiwiSDR receive channel.  Untick to free it.")
        elif not can_turn_on:
            row["enable"].setToolTip(
                "The Kiwi has no free channel.  " + plan.load_text()
                + "  Untick another slot, or close a browser tab using the Kiwi.")
        else:
            row["enable"].setToolTip(
                "Use this KiwiSDR receive channel.  " + plan.load_text())
        if slot is not None:
            label = slot.preset_label()
            if row["preset"].currentText() != label:
                row["preset"].blockSignals(True)
                row["preset"].setCurrentText(label)
                row["preset"].blockSignals(False)
            if not row["freq"].hasFocus() and abs(row["freq"].value() - slot.freq_mhz) > 1e-9:
                row["freq"].blockSignals(True)
                row["freq"].setValue(slot.freq_mhz)
                row["freq"].blockSignals(False)
            text_status = slot.message or (
                "Receiving" if slot.status == "receiving" else
                "Connecting" if slot.status == "connecting" else
                "Free" if view.kind == "free" else
                "Off" if slot.status == "off" else slot.status
            )
            row["status"].setText(text_status)
            if slot.status == "error" or slot.message:
                row["status"].setStyleSheet("QLabel { color: #8b1a1a; }")
            elif slot.status == "receiving":
                row["status"].setStyleSheet("QLabel { color: #1a6b1a; }")
            else:
                row["status"].setStyleSheet("QLabel { color: #444444; }")
        else:
            row["enable"].setEnabled(False)
            row["status"].setText("Free")
            row["status"].setStyleSheet("QLabel { color: #444444; }")


def _update_kiwi_window(self) -> None:
    from ...sources.control.kiwi import _refresh_kiwi_slot_status, _kiwi_poll_if_due
    _kiwi_poll_if_due(self)
    _refresh_kiwi_slot_status(self)
    _sync_kiwi_slot_rows(self)
    plan = getattr(self, "_kiwi_plan", None)
    if plan is None:
        return
    enabled = len(plan.enabled_indices())
    self._kiwi_status_val.setText(f"{plan.load_text()}  {enabled} enabled in WS Skim.")
    self._kiwi_status_val.setToolTip(
        "Counts come from the Kiwi's own status page, so they include browser "
        "tabs and other programs using it as well as WS Skim.")
