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
"""SDRplay / SDRconnect window: tuner and mode choice, apply, status bar.
"""

from PyQt5 import QtWidgets
import logging
from .common import _add_stream_rows, _form_group, _set_queue_label, _set_stream_vals, _setlbl, _stat_label

log = logging.getLogger(__name__)


_SDRC_TUNER_CHOICES = (("primary", "Tuner 1 (A)"), ("secondary", "Tuner 2 (B)"))


_SDRC_MODE_CHOICES = (("single", "Single tuner"), ("dual", "Dual tuner"))


def setup_sdrconnect_window(self, view_action):
    """Build the SDRplay (SDRconnect) source window: settings plus live status."""
    from ..panel_window import _PanelWindow
    from ...sources.control.sdrconnect import _sdrconnect_settings

    win = _PanelWindow("WS Skim — SDRplay (SDRconnect)", view_action, self,
                       'sdrconnect_geometry')
    win.setMinimumSize(360, 420)
    layout = QtWidgets.QVBoxLayout(win)
    layout.setContentsMargins(8, 8, 8, 8)
    layout.setSpacing(6)
    self._sdrconnect_win = win
    cfg = _sdrconnect_settings()

    help_lbl = QtWidgets.QLabel(
        "WS Skim gets IQ from SDRplay's SDRconnect program.  If SDRconnect is "
        "not running and Start SDRconnect is ticked, WS Skim starts it "
        "(the background program when it is installed, otherwise the normal "
        "window).  A copy that is already running is used as-is, and "
        "SDRconnect is left running when WS Skim closes.  If you start "
        "SDRconnect yourself, press Play and turn on WebSocket Server "
        "(⋯ menu).")
    help_lbl.setWordWrap(True)
    help_lbl.setStyleSheet("QLabel { color: #444444; }")
    layout.addWidget(help_lbl)

    conn_grp, conn_form = _form_group("Settings")
    self._sdrc_host_edit = QtWidgets.QLineEdit(cfg['host'])
    self._sdrc_host_edit.setToolTip("Computer running SDRconnect (127.0.0.1 = this one)")
    conn_form.addRow("Host:", self._sdrc_host_edit)
    self._sdrc_port_spin = QtWidgets.QSpinBox()
    self._sdrc_port_spin.setRange(1, 65535)
    self._sdrc_port_spin.setValue(cfg['port'])
    self._sdrc_port_spin.setToolTip("SDRconnect WebSocket port (5454 unless you changed it)")
    conn_form.addRow("WebSocket Port:", self._sdrc_port_spin)

    def _combo(choices, current):
        cb = QtWidgets.QComboBox()
        for key, label in choices:
            cb.addItem(label, key)
        idx = max(0, cb.findData(current))
        cb.setCurrentIndex(idx)
        return cb

    self._sdrc_autostart_check = QtWidgets.QCheckBox(
        "Start SDRconnect if it isn't running")
    self._sdrc_autostart_check.setChecked(cfg.get('autostart', True))
    self._sdrc_autostart_check.setToolTip(
        "When this source is picked and SDRconnect is not already answering, "
        "WS Skim starts it.  A copy that is already running is used as-is.  "
        "SDRconnect is left running when WS Skim closes or you switch source.")
    conn_form.addRow(self._sdrc_autostart_check)
    self._sdrc_mode_combo = _combo(_SDRC_MODE_CHOICES, cfg['device_mode'])
    self._sdrc_mode_combo.setToolTip(
        "RSPduo mode used when WS Skim picks the device (a fresh SDRconnect).\n"
        "Single: one tuner, up to 10 MHz wide.  Dual: both tuners, 2 MHz each.\n"
        "An SDRconnect that already has a device open is not changed.")
    conn_form.addRow("RSPduo Mode:", self._sdrc_mode_combo)
    self._sdrc_tuner_combo = _combo(_SDRC_TUNER_CHOICES, cfg['tuner'])
    self._sdrc_tuner_combo.setToolTip("Which RSPduo tuner WS Skim listens to (Tuner 2 needs dual-tuner mode).  "
                                      "To decode two bands, leave this on Tuner 1 (A) and tick "
                                      "Tuner 2 in the main window's toolbar.")
    conn_form.addRow("Tuner:", self._sdrc_tuner_combo)
    self._sdrc_lna_spin = QtWidgets.QSpinBox()
    self._sdrc_lna_spin.setRange(-1, 27)
    self._sdrc_lna_spin.setSpecialValueText("Leave as set")
    self._sdrc_lna_spin.setValue(cfg['lna_state'])
    self._sdrc_lna_spin.setToolTip(
        "RF gain reduction step.  0 is the MOST gain; higher numbers add\n"
        "attenuation.  'Leave as set' keeps SDRconnect's setting.")
    conn_form.addRow("LNA State:", self._sdrc_lna_spin)
    self._sdrc_antenna_combo = QtWidgets.QComboBox()
    self._sdrc_antenna_combo.setEditable(False)
    self._sdrc_antenna_combo.addItem("Leave as set", "")
    for ant in ("Tuner 1 50 ohm", "HiZ Port"):
        self._sdrc_antenna_combo.addItem(ant, ant)
    if cfg['antenna'] and self._sdrc_antenna_combo.findData(cfg['antenna']) < 0:
        self._sdrc_antenna_combo.addItem(cfg['antenna'], cfg['antenna'])
    self._sdrc_antenna_combo.setCurrentIndex(max(0, self._sdrc_antenna_combo.findData(cfg['antenna'])))
    self._sdrc_antenna_combo.setToolTip("Antenna port (RSPduo Tuner 1 has 50 ohm and Hi-Z)")
    conn_form.addRow("Antenna:", self._sdrc_antenna_combo)
    self._sdrc_tune_check = QtWidgets.QCheckBox("WS Skim tunes the radio to the band")
    self._sdrc_tune_check.setChecked(cfg['control_tuning'])
    self._sdrc_tune_check.setToolTip(
        "When the band's frequency is outside what SDRconnect is receiving,\n"
        "WS Skim moves the tuner there (100 kHz below the frequency).\n"
        "Untick to leave tuning to you in SDRconnect.")
    conn_form.addRow(self._sdrc_tune_check)
    apply_btn = QtWidgets.QPushButton("Apply and Reconnect")
    apply_btn.clicked.connect(lambda: on_sdrconnect_apply_clicked(self))
    conn_form.addRow(apply_btn)
    layout.addWidget(conn_grp)

    st_grp, st_form = _form_group("Status")
    _stat_label(self, "_sdrc_status_val", color="#1a1a1a")
    self._sdrc_status_val.setWordWrap(True)
    self._sdrc_status_val.setStyleSheet("QLabel { color: #1a1a1a; }")
    st_form.addRow("State:",         self._sdrc_status_val)
    st_form.addRow("Device:",        _stat_label(self, "_sdrc_device_val"))
    st_form.addRow("Tuner LO:",      _stat_label(self, "_sdrc_lo_val"))
    st_form.addRow("Device Rate:",   _stat_label(self, "_sdrc_hw_rate_val"))
    st_form.addRow("Decimation:",    _stat_label(self, "_sdrc_decim_val"))
    st_form.addRow("LNA State:",     _stat_label(self, "_sdrc_lna_val"))
    st_form.addRow("Antenna:",       _stat_label(self, "_sdrc_ant_val"))
    _add_stream_rows(st_form, self, "_sdrc")
    st_form.addRow("Input:",         _stat_label(self, "_sdrc_in_val"))
    self._sdrc_rx2_val = _stat_label(self, "_sdrc_rx2_val")
    self._sdrc_rx2_val.setWordWrap(True)
    self._sdrc_rx2_val.setToolTip("Tuner 2 is switched on and given its band in the "
                                  "main window's toolbar")
    st_form.addRow("Tuner 2:",       self._sdrc_rx2_val)
    layout.addWidget(st_grp)
    layout.addStretch()


def on_sdrconnect_apply_clicked(self):
    """Save SDRconnect settings and reconnect with them."""
    import threading
    from ..visualizer import _SETTINGS
    _SETTINGS.setValue('sdrconnect_host', self._sdrc_host_edit.text().strip() or '127.0.0.1')
    _SETTINGS.setValue('sdrconnect_port', int(self._sdrc_port_spin.value()))
    _SETTINGS.setValue('sdrconnect_autostart', bool(self._sdrc_autostart_check.isChecked()))
    _SETTINGS.setValue('sdrconnect_device_mode', self._sdrc_mode_combo.currentData())
    _SETTINGS.setValue('sdrconnect_tuner', self._sdrc_tuner_combo.currentData())
    _SETTINGS.setValue('sdrconnect_lna_state', int(self._sdrc_lna_spin.value()))
    _SETTINGS.setValue('sdrconnect_antenna', self._sdrc_antenna_combo.currentData() or '')
    _SETTINGS.setValue('sdrconnect_control_tuning', bool(self._sdrc_tune_check.isChecked()))
    _SETTINGS.sync()

    old = getattr(self, 'sdrconnect_client', None)
    self._sdrconnect_started = False
    self.sdrconnect_client = None
    from ...sources.control.sdrconnect import _connect_sdrconnect_client
    _connect_sdrconnect_client(self)        # new client; the radio thread starts it
    if old is not None:
        threading.Thread(target=old.stop, name="sdrconnect-stop", daemon=True).start()
    if getattr(self, 'rx2', None) is not None:     # Tuner 2 restarts with the new settings
        from ...sources.receivers import stop as _stop_rx2
        threading.Thread(target=_stop_rx2, args=(self,), name="rx2-stop", daemon=True).start()
    self.statusBar().showMessage("SDRconnect settings saved — reconnecting", 4000)


def _update_sdrconnect_window(self, sig_str, noise_str, rate_str, drops_str):
    sc = getattr(self, 'sdrconnect_client', None)
    if sc is None:
        _setlbl(self, '_sdrc_status_val', "Not selected" if self.source_mode != 'sdrconnect'
                else "Source not available (see console)")
        return
    _setlbl(self, '_sdrc_status_val', sc.status_text)
    color = {"streaming": "#1a6b1a", "unreachable": "#b71c1c", "error": "#b71c1c",
             "out_of_span": "#c76000"}.get(sc.status, "#1a1a1a")
    self._sdrc_status_val.setStyleSheet(f"QLabel {{ color: {color}; }}")
    _setlbl(self, '_sdrc_device_val', f"{sc.active_device or '—'}  ({sc.tuner})")
    if sc.device_center_hz:
        _setlbl(self, '_sdrc_lo_val', f"{sc.device_center_hz/1e6:.6f} MHz  "
                                      f"(offset {sc.offset_hz/1e3:+.1f} kHz)")
    else:
        _setlbl(self, '_sdrc_lo_val', "—")
    _setlbl(self, '_sdrc_hw_rate_val', f"{sc.device_rate/1e6:.3f} MHz" if sc.device_rate else "—")
    _setlbl(self, '_sdrc_decim_val', sc.decimator_desc)
    lna = "—" if sc.lna_state_actual is None else str(sc.lna_state_actual)
    if sc.lna_state_max is not None:
        lna += f" of 0–{sc.lna_state_max} (0 = most gain)"
    _setlbl(self, '_sdrc_lna_val', lna)
    _setlbl(self, '_sdrc_ant_val', sc.active_antenna or "—")
    drops = sc.queue_drops + sc.resyncs
    _set_stream_vals(self, "_sdrc", rate_str, sig_str, noise_str,
                     f"{sc.queue_drops} queue, {sc.resyncs} gaps" if drops else "0")
    _set_queue_label(self, '_sdrc_queue_val', sc.sample_queue)
    _setlbl(self, '_sdrc_in_val', f"{sc.messages} msgs, {sc.bytes_in/1e6:.0f} MB")
    rx2 = getattr(self, 'rx2', None)
    c2 = getattr(rx2, 'client', None)
    if not getattr(self, '_rx2_enabled', False):
        t2 = "off (tick Tuner 2 in the main window's toolbar)"
    elif c2 is None:
        t2 = getattr(self, '_rx2_error', '') or "starting…"
    else:
        lo = (f" · LO {c2.device_center_hz/1e6:.6f} MHz" if c2.device_center_hz else "")
        t2 = f"{c2.calling_freq_mhz:.4f} MHz · {c2.status_text}{lo}"
    _setlbl(self, '_sdrc_rx2_val', t2)


def _sdrconnect_status_bar(self):
    """Put the SDRconnect problem in the status bar once each time it changes."""
    sc = getattr(self, 'sdrconnect_client', None)
    if getattr(self, 'source_mode', None) != 'sdrconnect' or sc is None:
        self._sdrc_last_status = None
        return
    key = (sc.status, sc.status_text)
    if key == getattr(self, '_sdrc_last_status', None):
        return
    self._sdrc_last_status = key
    if sc.status in ('unreachable', 'out_of_span', 'error', 'launching'):
        try:
            self.statusBar().showMessage(sc.status_text, 15000)
        except Exception:
            log.debug('%s: ignored error', '_sdrconnect_status_bar', exc_info=True)
