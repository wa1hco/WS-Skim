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
"""USRP B210 window: gain and antenna per channel, stream status.
"""

from PyQt5 import QtWidgets, QtCore
import logging
from .common import _compute_dbfs, _compute_peak_db, _compute_peak_dbfs, _form_group, _noise_floor_db, _set_queue_label, _setlbl, _stat_label
from .iq_nb import _BlankerBar

log = logging.getLogger(__name__)


def setup_usrp_window(self, view_action):
    """Build the USRP B210 interface panel window."""
    from ..panel_window import _PanelWindow
    from ..visualizer import _SETTINGS

    win = _PanelWindow("WS Skim — USRP B210", view_action, self, 'usrp_geometry')
    win.setMinimumSize(320, 360)
    layout = QtWidgets.QVBoxLayout(win)
    layout.setContentsMargins(8, 8, 8, 8)
    layout.setSpacing(6)
    self._usrp_win = win

    # ── Radio (hardware identity) ──
    radio_grp, radio_form = _form_group("Radio", compact=True)
    radio_form.addRow("Serial:",   _stat_label(self, "_usrp_serial_val"))
    radio_form.addRow("Firmware:", _stat_label(self, "_usrp_firmware_val"))
    radio_form.addRow("FPGA:",     _stat_label(self, "_usrp_fpga_val"))
    layout.addWidget(radio_grp)

    # ── IF Stream (shared / per-source) ──
    stream_grp, stream_form = _form_group("IF Stream")
    stream_form.addRow("Center Freq:",   _stat_label(self, "_usrp_freq_val"))
    stream_form.addRow("Sample Rate:",   _stat_label(self, "_usrp_rate_val"))
    stream_form.addRow("Data Rate:",     _stat_label(self, "_usrp_data_rate_val"))
    stream_form.addRow("Buffer Drops:",  _stat_label(self, "_usrp_drops_val", color="#c76000"))
    stream_form.addRow("Queue:",         _stat_label(self, "_usrp_queue_val"))
    layout.addWidget(stream_grp)

    # ── RF 0 ──
    rxa_grp = QtWidgets.QGroupBox("RF 0")
    rxa_form = QtWidgets.QFormLayout(rxa_grp)
    rxa_form.setVerticalSpacing(4)
    rxa_form.setHorizontalSpacing(8)

    rxa_form.addRow("Status:", _stat_label(self, "_usrp_rx0_status_val"))

    try:
        _gain_saved = float(_SETTINGS.value('usrp_gain_db', 50.0))
    except (ValueError, TypeError):
        _gain_saved = 50.0
    self._usrp_gain_db = _gain_saved
    self._usrp_gain_label = QtWidgets.QLabel(f"{_gain_saved:.0f} dB")
    self._usrp_gain_label.setStyleSheet(
        "QLabel { color: #1a6b1a; font-family: monospace; min-width: 48px; }"
    )
    self._usrp_gain_slider = QtWidgets.QSlider(QtCore.Qt.Horizontal)
    self._usrp_gain_slider.setMinimum(0)
    self._usrp_gain_slider.setMaximum(76)
    self._usrp_gain_slider.setValue(int(_gain_saved))
    self._usrp_gain_slider.setTickPosition(QtWidgets.QSlider.TicksBelow)
    self._usrp_gain_slider.setTickInterval(10)
    self._usrp_gain_slider.valueChanged.connect(self.on_usrp_gain_changed)
    gain_row = QtWidgets.QHBoxLayout()
    gain_row.addWidget(self._usrp_gain_slider, stretch=1)
    gain_row.addWidget(self._usrp_gain_label)
    rxa_form.addRow("Gain:", gain_row)

    try:
        _ant_saved = str(_SETTINGS.value('usrp_antenna', 'RX2'))
    except Exception:
        _ant_saved = 'RX2'
    self._usrp_antenna_combo = QtWidgets.QComboBox()
    self._usrp_antenna_combo.addItems(["RX2", "TX/RX"])
    self._usrp_antenna_combo.setCurrentText(_ant_saved)
    self._usrp_antenna_combo.currentTextChanged.connect(self.on_usrp_antenna_changed)
    rxa_form.addRow("Antenna:", self._usrp_antenna_combo)
    rxa_form.addRow("Noise Floor:", _stat_label(self, "_usrp_noise_dbfs_val"))
    rxa_form.addRow("Peak raw:",    _stat_label(self, "_usrp_peak_raw_dbfs_val"))
    rxa_form.addRow("Peak clean:",  _stat_label(self, "_usrp_peak_dbfs_val"))
    self._usrp_blanker_bar = _BlankerBar()
    rxa_form.addRow(self._usrp_blanker_bar)
    layout.addWidget(rxa_grp)

    # ── RF 1 (second polarization channel, always RX2 port) ──
    rxb_grp = QtWidgets.QGroupBox("RF 1")
    rxb_form = QtWidgets.QFormLayout(rxb_grp)
    rxb_form.setVerticalSpacing(4)
    rxb_form.setHorizontalSpacing(8)

    rxb_form.addRow("Status:", _stat_label(self, "_usrp_rx1_status_val"))

    try:
        _ant1_saved = str(_SETTINGS.value('usrp_antenna_ch1', 'RX2'))
    except Exception:
        _ant1_saved = 'RX2'
    self._usrp_antenna_combo_ch1 = QtWidgets.QComboBox()
    self._usrp_antenna_combo_ch1.addItems(["RX2", "TX/RX"])
    self._usrp_antenna_combo_ch1.setCurrentText(_ant1_saved)
    self._usrp_antenna_combo_ch1.currentTextChanged.connect(self.on_usrp_antenna_ch1_changed)
    rxb_form.addRow("Antenna:", self._usrp_antenna_combo_ch1)

    try:
        _gain1_saved = float(_SETTINGS.value('usrp_gain_db_ch1', _gain_saved))
    except (ValueError, TypeError):
        _gain1_saved = _gain_saved
    self._usrp_gain_db_ch1 = _gain1_saved
    self._usrp_gain_label_ch1 = QtWidgets.QLabel(f"{_gain1_saved:.0f} dB")
    self._usrp_gain_label_ch1.setStyleSheet(
        "QLabel { color: #1a6b1a; font-family: monospace; min-width: 48px; }"
    )
    self._usrp_gain_slider_ch1 = QtWidgets.QSlider(QtCore.Qt.Horizontal)
    self._usrp_gain_slider_ch1.setMinimum(0)
    self._usrp_gain_slider_ch1.setMaximum(76)
    self._usrp_gain_slider_ch1.setValue(int(_gain1_saved))
    self._usrp_gain_slider_ch1.setTickPosition(QtWidgets.QSlider.TicksBelow)
    self._usrp_gain_slider_ch1.setTickInterval(10)
    self._usrp_gain_slider_ch1.valueChanged.connect(self.on_usrp_gain_ch1_changed)
    gain1_row = QtWidgets.QHBoxLayout()
    gain1_row.addWidget(self._usrp_gain_slider_ch1, stretch=1)
    gain1_row.addWidget(self._usrp_gain_label_ch1)
    rxb_form.addRow("Gain:", gain1_row)
    rxb_form.addRow("Noise Floor:", _stat_label(self, "_usrp_noise_dbfs_ch1_val"))
    rxb_form.addRow("Peak raw:",    _stat_label(self, "_usrp_peak_raw_dbfs_ch1_val"))
    rxb_form.addRow("Peak clean:",  _stat_label(self, "_usrp_peak_dbfs_ch1_val"))
    self._usrp_blanker_bar_ch1 = _BlankerBar()
    rxb_form.addRow(self._usrp_blanker_bar_ch1)
    layout.addWidget(rxb_grp)

    layout.addStretch()


def on_usrp_gain_changed(self, value):
    from ..visualizer import _SETTINGS
    from ...processing  import reset_msk144_detection_baseline
    self._usrp_gain_db = float(value)
    if hasattr(self, '_usrp_gain_label'):
        self._usrp_gain_label.setText(f"{value:.0f} dB")
    _SETTINGS.setValue('usrp_gain_db', float(value))
    uc = getattr(self, 'usrp_client', None)
    if uc is not None and getattr(uc, '_usrp', None) is not None:
        try:
            uc._usrp.set_rx_gain(float(value), 0)
        except Exception:
            log.warning('failed to set USRP RX gain on channel 0', exc_info=True)
    # A gain change shifts every channel's power; the percentile baseline
    # lags ~7 s and would false-trigger the sustained-signal lockout.
    reset_msk144_detection_baseline(self)


def on_usrp_antenna_changed(self, text):
    from ..visualizer import _SETTINGS
    from ...processing  import reset_msk144_detection_baseline
    _SETTINGS.setValue('usrp_antenna', text)
    uc = getattr(self, 'usrp_client', None)
    if uc is not None and getattr(uc, '_usrp', None) is not None:
        try:
            uc._usrp.set_rx_antenna(text, 0)
            uc.antenna = text
        except Exception:
            log.warning('failed to set USRP RX antenna on channel 0', exc_info=True)
    reset_msk144_detection_baseline(self)


def on_usrp_antenna_ch1_changed(self, text):
    from ..visualizer import _SETTINGS
    from ...processing  import reset_msk144_detection_baseline
    _SETTINGS.setValue('usrp_antenna_ch1', text)
    uc = getattr(self, 'usrp_client', None)
    if uc is not None and getattr(uc, '_usrp', None) is not None and getattr(uc, 'dual_channel', False):
        try:
            uc._usrp.set_rx_antenna(text, 1)
        except Exception:
            log.warning('failed to set USRP RX antenna on channel 1', exc_info=True)
    reset_msk144_detection_baseline(self)


def on_usrp_gain_ch1_changed(self, value):
    from ..visualizer import _SETTINGS
    from ...processing  import reset_msk144_detection_baseline
    self._usrp_gain_db_ch1 = float(value)
    if hasattr(self, '_usrp_gain_label_ch1'):
        self._usrp_gain_label_ch1.setText(f"{value:.0f} dB")
    _SETTINGS.setValue('usrp_gain_db_ch1', float(value))
    uc = getattr(self, 'usrp_client', None)
    if uc is not None and getattr(uc, '_usrp', None) is not None and getattr(uc, 'dual_channel', False):
        try:
            uc._usrp.set_rx_gain(float(value), 1)
        except Exception:
            log.warning('failed to set USRP RX gain on channel 1', exc_info=True)
    reset_msk144_detection_baseline(self)


def _update_usrp_window(self, sig_str, noise_str, rate_str, drops_str):
    import time as _time
    # Per-channel noise floor text — V channel has its own _nb_floor_v
    # since Tier 2.  Computed here so the caller doesn't need to know
    # about V-channel plumbing.
    _, noise_str_v = _compute_dbfs(self, channel='v')
    uc = getattr(self, 'usrp_client', None)
    if hasattr(self, '_usrp_freq_val'):
        freq = uc.center_freq_mhz_actual if uc is not None else self.center_freq_mhz
        self._usrp_freq_val.setText(f"{freq:.6f} MHz")
    _setlbl(self, '_usrp_drops_val', drops_str)
    _set_queue_label(self, '_usrp_queue_val', uc.sample_queue if uc is not None else None)

    # Data rate: recv() calls per second computed from monotonic counter delta.
    now = _time.monotonic()
    cur_count = getattr(uc, 'recv_count', 0) if uc is not None else 0
    prev_count = getattr(self, '_usrp_prev_recv_count', cur_count)
    prev_time  = getattr(self, '_usrp_prev_recv_time',  now)
    dt = now - prev_time
    if dt >= 0.5:   # update at most every 0.5 s to smooth the display
        pps = (cur_count - prev_count) / dt if dt > 0 else 0.0
        self._usrp_prev_recv_count = cur_count
        self._usrp_prev_recv_time  = now
        _setlbl(self, '_usrp_data_rate_val',
                f"{pps:.0f} buf/s" if pps > 0 else ("— buf/s" if uc is not None else "—"))
    elif not hasattr(self, '_usrp_prev_recv_count'):
        self._usrp_prev_recv_count = cur_count
        self._usrp_prev_recv_time  = now
        _setlbl(self, '_usrp_data_rate_val', "—")

    # RF 0 / RF 1 status LEDs
    running = (uc is not None and getattr(uc, '_running', False))
    dual    = (uc is not None and getattr(uc, 'dual_channel', False))
    if hasattr(self, '_usrp_rx0_status_val'):
        lbl = self._usrp_rx0_status_val
        if running:
            lbl.setText("● Active")
            lbl.setStyleSheet("QLabel { color: #66bb6a; font-family: monospace; }")
        else:
            lbl.setText("● Idle")
            lbl.setStyleSheet("QLabel { color: #555555; font-family: monospace; }")
    if hasattr(self, '_usrp_rx1_status_val'):
        lbl = self._usrp_rx1_status_val
        if running and dual:
            lbl.setText("● Active")
            lbl.setStyleSheet("QLabel { color: #66bb6a; font-family: monospace; }")
        else:
            lbl.setText("● Idle")
            lbl.setStyleSheet("QLabel { color: #555555; font-family: monospace; }")

    _setlbl(self, '_usrp_rate_val', rate_str)

    # Signal: use recv-loop RMS directly — reliable regardless of whether
    # process_iq_data is consuming the queue.
    # Noise floor: per-channel, now that Linrad/NR0V maintain independent
    # _nb_floor and _nb_floor_v estimates.
    _setlbl(self, '_usrp_noise_dbfs_val',     noise_str)
    _setlbl(self, '_usrp_noise_dbfs_ch1_val', noise_str_v)
    for _attr, _buf in (
        ('_usrp_peak_raw_dbfs_val',     '_td_mag_buf_raw'),    # pre-blanker H
        ('_usrp_peak_dbfs_val',         '_td_mag_buf'),         # post-blanker H
        ('_usrp_peak_raw_dbfs_ch1_val', '_td_mag_buf_raw_v'),  # pre-blanker V
        ('_usrp_peak_dbfs_ch1_val',     '_td_mag_buf_v'),       # post-blanker V
    ):
        _ps, _pc = _compute_peak_dbfs(self, _buf)
        _setlbl(self, _attr, _ps)
        _lbl = getattr(self, _attr, None)
        if _lbl is not None:
            _lbl.setStyleSheet(f"QLabel {{ color: {_pc}; font-family: monospace; }}")

    # Stacked bar: noise floor / peak-clean / peak-raw — per-channel floor.
    for _bar_attr, _buf_clean, _buf_raw, _ch in (
        ('_usrp_blanker_bar',     '_td_mag_buf',   '_td_mag_buf_raw',   'h'),
        ('_usrp_blanker_bar_ch1', '_td_mag_buf_v', '_td_mag_buf_raw_v', 'v'),
    ):
        _bar = getattr(self, _bar_attr, None)
        if _bar is not None:
            _bar.update_values(_noise_floor_db(self, channel=_ch),
                               _compute_peak_db(self, _buf_clean),
                               _compute_peak_db(self, _buf_raw))

    # Actual gain readback from hardware (once per second — every 10 update cycles)
    if (uc is not None and getattr(uc, '_usrp', None) is not None
            and self._noise_floor_ctr % 10 == 0):
        try:
            actual0 = uc._usrp.get_rx_gain(0)
            if hasattr(self, '_usrp_gain_label'):
                self._usrp_gain_label.setText(f"{actual0:.1f} dB")
        except Exception:
            log.debug('%s: ignored error', '_update_usrp_window', exc_info=True)
        try:
            if getattr(uc, 'dual_channel', False):
                actual1 = uc._usrp.get_rx_gain(1)
                if hasattr(self, '_usrp_gain_label_ch1'):
                    self._usrp_gain_label_ch1.setText(f"{actual1:.1f} dB")
        except Exception:
            log.debug('%s: ignored error', '_update_usrp_window', exc_info=True)

    # Query hardware info once after hardware opens
    if (uc is not None and getattr(uc, '_usrp', None) is not None
            and not getattr(self, '_usrp_serial_queried', False)):
        # Serial number from get_usrp_rx_info dict
        try:
            info = uc._usrp.get_usrp_rx_info(0)
            _setlbl(self, '_usrp_serial_val', info.get('mboard_serial', '—') or '—')
        except Exception:
            _setlbl(self, '_usrp_serial_val', '—')
        # Firmware and FPGA versions from the UHD property tree
        try:
            tree = uc._usrp.get_tree()
            fw = tree.access_str('/mboards/0/fw_version').get()
            _setlbl(self, '_usrp_firmware_val', fw or '—')
        except Exception:
            _setlbl(self, '_usrp_firmware_val', '—')
        try:
            tree = uc._usrp.get_tree()
            fpga = tree.access_str('/mboards/0/fpga_version').get()
            _setlbl(self, '_usrp_fpga_val', fpga or '—')
        except Exception:
            _setlbl(self, '_usrp_fpga_val', '—')
        self._usrp_serial_queried = True
