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
"""SDRangel window: executable, layout, UDP sink and SSB service set-up.
"""

from PyQt5 import QtWidgets
from ...user_paths import config_dir as _ws_skim_config_dir
from ...sources import rates
import logging
from .common import _add_stream_rows, _compute_dbfs, _compute_peak_db, _compute_peak_dbfs, _form_group, _noise_floor_db, _set_queue_label, _set_stream_vals, _setlbl, _stat_label
from .iq_nb import _BlankerBar

log = logging.getLogger(__name__)


def setup_sdrangel_window(self, view_action):
    """Build the SDRangel interface panel window."""
    from ..panel_window import _PanelWindow
    from ..visualizer import _SETTINGS

    win = _PanelWindow("WS Skim — SDRangel", view_action, self, 'sdrangel_geometry')
    win.setMinimumSize(340, 480)
    layout = QtWidgets.QVBoxLayout(win)
    layout.setContentsMargins(8, 8, 8, 8)
    layout.setSpacing(6)
    self._sdrangel_win = win

    # ── Connection settings ──
    conn_grp, conn_form = _form_group("Connection")

    try:
        _host_saved = str(_SETTINGS.value('sdrangel_host', 'localhost'))
    except Exception:
        _host_saved = 'localhost'
    self._sdrangel_host_edit = QtWidgets.QLineEdit(_host_saved)
    conn_form.addRow("Host:", self._sdrangel_host_edit)

    try:
        _rest_port_saved = int(_SETTINGS.value('sdrangel_rest_port', 8091))
    except (ValueError, TypeError):
        _rest_port_saved = 8091
    self._sdrangel_rest_port_spin = QtWidgets.QSpinBox()
    self._sdrangel_rest_port_spin.setRange(1024, 65535)
    self._sdrangel_rest_port_spin.setValue(_rest_port_saved)
    conn_form.addRow("REST Port:", self._sdrangel_rest_port_spin)

    try:
        _udp_port_saved = int(_SETTINGS.value('sdrangel_udp_port', 9999))
    except (ValueError, TypeError):
        _udp_port_saved = 9999
    self._sdrangel_udp_port_spin = QtWidgets.QSpinBox()
    self._sdrangel_udp_port_spin.setRange(1024, 65535)
    self._sdrangel_udp_port_spin.setValue(_udp_port_saved)
    conn_form.addRow("UDP Port (H):", self._sdrangel_udp_port_spin)

    try:
        _dev_set_saved = int(_SETTINGS.value('sdrangel_device_set', 0))
    except (ValueError, TypeError):
        _dev_set_saved = 0
    self._sdrangel_dev_set_spin = QtWidgets.QSpinBox()
    self._sdrangel_dev_set_spin.setRange(0, 7)
    self._sdrangel_dev_set_spin.setValue(_dev_set_saved)
    conn_form.addRow("Device Set (H):", self._sdrangel_dev_set_spin)

    try:
        _lo_offset_saved = float(_SETTINGS.value('sdrangel_lo_offset_khz', 50.0))
    except (ValueError, TypeError):
        _lo_offset_saved = 50.0
    self._sdrangel_lo_offset_spin = QtWidgets.QDoubleSpinBox()
    self._sdrangel_lo_offset_spin.setRange(0.0, 500.0)
    self._sdrangel_lo_offset_spin.setDecimals(1)
    self._sdrangel_lo_offset_spin.setSingleStep(10.0)
    self._sdrangel_lo_offset_spin.setValue(_lo_offset_saved)
    conn_form.addRow("LO Offset (kHz):", self._sdrangel_lo_offset_spin)

    try:
        _exe_saved = str(_SETTINGS.value('sdrangel_exe', ''))
    except Exception:
        _exe_saved = ''
    exe_row = QtWidgets.QHBoxLayout()
    self._sdrangel_exe_edit = QtWidgets.QLineEdit(_exe_saved)
    self._sdrangel_exe_edit.setPlaceholderText("(auto-detect)")
    self._sdrangel_exe_edit.setToolTip(
        "Full path to the SDRangel executable for auto-start.\n"
        "Leave blank to search PATH and common install locations."
    )
    exe_browse_btn = QtWidgets.QPushButton("…")
    exe_browse_btn.setMaximumWidth(28)
    exe_browse_btn.clicked.connect(lambda: _sdrangel_browse_exe(self))
    exe_row.addWidget(self._sdrangel_exe_edit, stretch=1)
    exe_row.addWidget(exe_browse_btn)
    conn_form.addRow("SDRangel Path:", exe_row)

    # B210 hardware settings (used by auto_configure_b210).
    try:
        _dev_rate_saved = int(_SETTINGS.value('sdrangel_dev_sample_rate', 192000))
    except (ValueError, TypeError):
        _dev_rate_saved = 192000
    self._sdrangel_dev_rate_spin = QtWidgets.QDoubleSpinBox()
    self._sdrangel_dev_rate_spin.setRange(0.048, 61.44)
    self._sdrangel_dev_rate_spin.setSingleStep(1.0)
    self._sdrangel_dev_rate_spin.setDecimals(3)
    self._sdrangel_dev_rate_spin.setValue(_dev_rate_saved / 1e6)
    self._sdrangel_dev_rate_spin.setSuffix(" MHz")
    conn_form.addRow("Device Rate:", self._sdrangel_dev_rate_spin)

    try:
        _gain_saved = float(_SETTINGS.value('sdrangel_gain_db', 40.0))
    except (ValueError, TypeError):
        _gain_saved = 40.0
    self._sdrangel_gain_spin = QtWidgets.QDoubleSpinBox()
    self._sdrangel_gain_spin.setRange(0.0, 76.0)
    self._sdrangel_gain_spin.setDecimals(0)
    self._sdrangel_gain_spin.setSingleStep(1.0)
    self._sdrangel_gain_spin.setValue(_gain_saved)
    self._sdrangel_gain_spin.setSuffix(" dB")
    conn_form.addRow("Gain:", self._sdrangel_gain_spin)

    # rx_scale: ingress normalization to match ±1.0 convention.
    # SDRangel's decimator adds sqrt(dev_rate/out_rate) amplitude; this corrects it.
    # Auto-computed default at client creation time; tune until levels match B210.
    try:
        _rx_scale_saved = float(_SETTINGS.value('sdrangel_rx_scale', 0.0))
    except (ValueError, TypeError):
        _rx_scale_saved = 0.0
    self._sdrangel_rx_scale_spin = QtWidgets.QDoubleSpinBox()
    self._sdrangel_rx_scale_spin.setRange(0.01, 2.0)
    self._sdrangel_rx_scale_spin.setDecimals(3)
    self._sdrangel_rx_scale_spin.setSingleStep(0.005)
    self._sdrangel_rx_scale_spin.setValue(_rx_scale_saved if _rx_scale_saved > 0 else 0.125)
    self._sdrangel_rx_scale_spin.setToolTip(
        "Ingress amplitude correction. SDRangel's decimator adds gain proportional\n"
        "to sqrt(device_rate / output_rate). Tune until peak levels match the\n"
        "direct B210 path. 0 = auto-compute from sample rates (first run)."
    )
    conn_form.addRow("RX Scale:", self._sdrangel_rx_scale_spin)

    apply_btn = QtWidgets.QPushButton("Apply")
    apply_btn.clicked.connect(lambda: on_sdrangel_apply_clicked(self))
    conn_form.addRow(apply_btn)
    layout.addWidget(conn_grp)

    # ── IF Stream ──
    stream_grp, stream_form = _form_group("IF Stream")
    stream_form.addRow("Device Type:",   _stat_label(self, "_sdrangel_hw_type_val"))
    stream_form.addRow("Device Center:", _stat_label(self, "_sdrangel_freq_val"))
    stream_form.addRow("Dual-pol:",      _stat_label(self, "_sdrangel_dualpol_val"))
    _add_stream_rows(stream_form, self, "_sdrangel")
    stream_form.addRow("Pkt Rate:",      _stat_label(self, "_sdrangel_pkt_rate_val"))
    layout.addWidget(stream_grp)

    # ── RF 0 (H channel) signal levels ──
    rfa_grp, rfa_form = _form_group("RF 0 (H)", compact=True)
    rfa_form.addRow("Noise Floor:", _stat_label(self, "_sdrangel_noise_dbfs_h_val"))
    rfa_form.addRow("Peak raw:",    _stat_label(self, "_sdrangel_peak_raw_h_val"))
    rfa_form.addRow("Peak clean:",  _stat_label(self, "_sdrangel_peak_clean_h_val"))
    self._sdrangel_blanker_bar = _BlankerBar()
    rfa_form.addRow(self._sdrangel_blanker_bar)
    layout.addWidget(rfa_grp)

    # ── RF 1 (V channel) signal levels — hidden until dual-pol active ──
    rfb_grp, rfb_form = _form_group("RF 1 (V)", compact=True)
    rfb_form.addRow("Noise Floor:", _stat_label(self, "_sdrangel_noise_dbfs_v_val"))
    rfb_form.addRow("Peak raw:",    _stat_label(self, "_sdrangel_peak_raw_v_val"))
    rfb_form.addRow("Peak clean:",  _stat_label(self, "_sdrangel_peak_clean_v_val"))
    self._sdrangel_blanker_bar_v = _BlankerBar()
    rfb_form.addRow(self._sdrangel_blanker_bar_v)
    self._sdrangel_rf1_grp = rfb_grp
    rfb_grp.hide()
    layout.addWidget(rfb_grp)

    # ── Service buttons ──
    udp_btn = QtWidgets.QPushButton("Configure UDP Sink")
    udp_btn.setToolTip(
        "Find (or auto-create) and configure the UDPSink channel(s).\n"
        "Sets destination, sample rate, and LO frequency offset."
    )
    udp_btn.clicked.connect(lambda: _sdrangel_configure_udp_sink(self))
    layout.addWidget(udp_btn)

    save_layout_btn = QtWidgets.QPushButton("Save SDRangel Layout")
    save_layout_btn.setToolTip(
        "Save SDRangel's current device set layout as the MAP144 preset.\n"
        "Next time MAP144 starts, SDRangel will be restored to this exact\n"
        "layout including sub-window positions and channel configuration.\n"
        "Also exports a backup file to the WS Skim settings folder."
    )
    save_layout_btn.clicked.connect(lambda: _sdrangel_save_layout(self))
    layout.addWidget(save_layout_btn)
    _stat_label(self, "_sdrangel_layout_status_val", init="—", color="#555555")
    layout.addWidget(self._sdrangel_layout_status_val)

    ssb_btn = QtWidgets.QPushButton("Setup SSB / WSJT-X Service")
    ssb_btn.setToolTip(
        "Find or create SSBDemod channel(s) and a virtual audio device\n"
        "so WSJT-X can tune to the calling frequency.\n"
        "Linux: creates a PipeWire/PulseAudio null sink 'MAP144-WSJT-X'.\n"
        "WSJT-X → select 'Monitor of MAP144-WSJT-X' as sound card."
    )
    ssb_btn.clicked.connect(lambda: _sdrangel_setup_ssb_service(self))
    layout.addWidget(ssb_btn)
    _stat_label(self, "_sdrangel_ssb_status_val", init="—", color="#555555")
    layout.addWidget(self._sdrangel_ssb_status_val)

    # ── SDRangel configuration snapshot ──
    snap_grp  = QtWidgets.QGroupBox("SDRangel Configuration")
    snap_vlay = QtWidgets.QVBoxLayout(snap_grp)
    snap_vlay.setContentsMargins(6, 4, 6, 4)
    snap_vlay.setSpacing(4)

    self._sdrangel_state_text = QtWidgets.QPlainTextEdit()
    self._sdrangel_state_text.setReadOnly(True)
    self._sdrangel_state_text.setPlaceholderText("Click Refresh to query SDRangel state…")
    mono = self._sdrangel_state_text.font()
    mono.setFamily("monospace")
    mono.setPointSize(9)
    self._sdrangel_state_text.setFont(mono)
    self._sdrangel_state_text.setMinimumHeight(130)
    self._sdrangel_state_text.setMaximumHeight(240)
    snap_vlay.addWidget(self._sdrangel_state_text)

    refresh_btn = QtWidgets.QPushButton("Refresh")
    refresh_btn.setToolTip("Query SDRangel REST API and update the configuration snapshot.")
    refresh_btn.clicked.connect(lambda: _sdrangel_probe_state(self))
    snap_vlay.addWidget(refresh_btn)
    layout.addWidget(snap_grp)

    layout.addStretch()


def _sdrangel_browse_exe(self):
    """Open a file browser to select the SDRangel executable."""
    path, _ = QtWidgets.QFileDialog.getOpenFileName(
        None, "Select SDRangel Executable", "/opt",
        "Executables (sdrangel sdrangel.exe *);;All files (*)"
    )
    if path:
        self._sdrangel_exe_edit.setText(path)


def on_sdrangel_apply_clicked(self):
    """Apply SDRangel connection settings: save to QSettings and recreate the clients."""
    from ..visualizer import _SETTINGS

    host       = self._sdrangel_host_edit.text().strip() or 'localhost'
    rest_port  = self._sdrangel_rest_port_spin.value()
    udp_port   = self._sdrangel_udp_port_spin.value()
    device_set = self._sdrangel_dev_set_spin.value()
    lo_offset  = self._sdrangel_lo_offset_spin.value()
    exe_path   = self._sdrangel_exe_edit.text().strip()
    dev_rate   = int(self._sdrangel_dev_rate_spin.value() * 1e6)
    gain_db    = self._sdrangel_gain_spin.value()
    rx_scale   = self._sdrangel_rx_scale_spin.value()

    _SETTINGS.setValue('sdrangel_host',              host)
    _SETTINGS.setValue('sdrangel_rest_port',         rest_port)
    _SETTINGS.setValue('sdrangel_udp_port',          udp_port)
    _SETTINGS.setValue('sdrangel_device_set',        device_set)
    _SETTINGS.setValue('sdrangel_lo_offset_khz',     lo_offset)
    _SETTINGS.setValue('sdrangel_exe',               exe_path)
    _SETTINGS.setValue('sdrangel_dev_sample_rate',   dev_rate)
    _SETTINGS.setValue('sdrangel_gain_db',           gain_db)
    _SETTINGS.setValue('sdrangel_rx_scale',          rx_scale)

    # Stop only the UDP recv threads — do NOT terminate SDRangel itself.
    # _stop_sdrangel_source (which kills the process) is only for switching
    # to a different source type.  Here we just release the UDP sockets so
    # the new clients can bind to the same ports, then let the drain loop
    # call _start_sdrangel_source to reconnect with the updated settings.
    for _sc in (getattr(self, 'sdrangel_client', None),
                getattr(self, 'sdrangel_client_v', None)):
        if _sc is not None:
            try:
                _sc.stop()
            except Exception:
                log.debug('%s: ignored error', 'on_sdrangel_apply_clicked', exc_info=True)
    self.sdrangel_client   = None
    self.sdrangel_client_v = None
    self._sdrangel_started = False   # force drain loop to call _start_sdrangel_source

    try:
        from ...sources.sdrangel_source import SDRAngelSource
        self.sdrangel_client = SDRAngelSource(
            host             = host,
            rest_port        = rest_port,
            udp_port         = udp_port,
            device_set       = device_set,
            calling_freq_mhz = self.calling_freq_mhz,
            lo_offset_khz    = lo_offset,
            target_rate      = rates.BASE_RATE,
            exe_path         = exe_path or None,
            dev_sample_rate  = dev_rate,
            gain_db          = gain_db,
            stream_index     = 0,
            rx_scale         = rx_scale if rx_scale > 0 else None,
        )
        _udp_port_v = udp_port - 1
        _dev_set_v  = device_set + 1
        self.sdrangel_client_v = SDRAngelSource(
            host             = host,
            rest_port        = rest_port,
            udp_port         = _udp_port_v,
            device_set       = _dev_set_v,
            calling_freq_mhz = self.calling_freq_mhz,
            lo_offset_khz    = lo_offset,
            target_rate      = rates.BASE_RATE,
            exe_path         = exe_path or None,
            dev_sample_rate  = dev_rate,
            gain_db          = gain_db,
            stream_index     = 1,
            rx_scale         = rx_scale if rx_scale > 0 else None,
        )
        print("[sdrangel] H+V clients recreated with new settings", flush=True)
    except Exception as exc:
        print(f"[sdrangel] client recreation failed: {exc}", flush=True)
        self.sdrangel_client   = None
        self.sdrangel_client_v = None


def _sdrangel_probe_state(self):
    """Query SDRangel REST API and update the configuration snapshot text panel."""
    sc = getattr(self, 'sdrangel_client', None)
    if sc is None:
        txt = getattr(self, '_sdrangel_state_text', None)
        if txt:
            txt.setPlainText("No client — select SDRangel source first.")
        return
    # Runs on the Qt thread; probe_full_state makes a few REST calls (~100 ms).
    text = sc.probe_full_state()
    txt  = getattr(self, '_sdrangel_state_text', None)
    if txt:
        txt.setPlainText(text)


def _sdrangel_save_layout(self):
    """Save SDRangel's current window layout for use on next restart.

    SDRangel only writes window positions to its config file when it exits.
    This function quits SDRangel gracefully (so it flushes geometry), copies
    the config file, then sets the flag so MAP144 relaunches SDRangel with the
    saved layout.  Data flow resumes automatically after relaunch.
    """
    import os
    from ...sources.sdrangel_source import _terminate_sdrangel, _save_sdrangel_layout

    _setlbl(self, "_sdrangel_layout_status_val", "Saving — quitting SDRangel…")

    import ws_skim.sources.sdrangel_source as _ss
    _proc = _ss._sdrangel_proc
    print(f"[sdrangel] save_layout: _sdrangel_proc={_proc}  pid={getattr(_proc,'pid',None)}",
          flush=True)

    # Stop UDP recv threads so sockets are free for the relaunch.
    for _sc in (getattr(self, 'sdrangel_client', None),
                getattr(self, 'sdrangel_client_v', None)):
        if _sc is not None:
            try:
                _sc.stop()
            except Exception:
                log.debug('%s: ignored error', '_sdrangel_save_layout', exc_info=True)

    # Gracefully quit SDRangel — it writes geometry to its conf on exit.
    sc = getattr(self, 'sdrangel_client', None)
    print(f"[sdrangel] save_layout: sdrangel_client={sc}", flush=True)
    if sc is not None:
        _terminate_sdrangel(sc.host, sc.rest_port)
    else:
        if _proc is not None:
            _terminate_sdrangel('localhost', 8091)
        else:
            print("[sdrangel] save_layout: no proc and no client — cannot quit SDRangel",
                  flush=True)

    import time as _time
    _time.sleep(0.5)  # brief pause to let SDRangel finish writing conf

    # Check conf file timestamp before copy.
    _conf = _ss._sdrangel_conf_live_path()
    print(f"[sdrangel] save_layout: conf={_conf}  exists={os.path.isfile(_conf or '')}",
          flush=True)
    if _conf:
        import time as _t
        print(f"[sdrangel] save_layout: conf mtime={_t.ctime(os.path.getmtime(_conf))}",
              flush=True)

    # Copy the now-flushed conf file.
    _save_sdrangel_layout()
    dst = str(_ws_skim_config_dir() / 'sdrangel_layout.conf')
    if os.path.isfile(dst):
        print(f"[sdrangel] Layout saved → {dst}", flush=True)
        _setlbl(self, "_sdrangel_layout_status_val", "Saved — SDRangel relaunching…")
    else:
        _setlbl(self, "_sdrangel_layout_status_val", "Save failed — check log")
        return

    # Recreate clients and let the drain loop relaunch SDRangel.
    self.sdrangel_client   = None
    self.sdrangel_client_v = None
    self._sdrangel_started = False
    from ...sources.control.sdrangel import _connect_sdrangel_client
    _connect_sdrangel_client(self)


def _sdrangel_configure_udp_sink(self):
    """Call configure_udp_sink on the active SDRangel client(s)."""
    sc   = getattr(self, 'sdrangel_client',   None)
    sc_v = getattr(self, 'sdrangel_client_v', None)
    if sc is None:
        print("[sdrangel] No client — cannot configure UDP Sink", flush=True)
        return
    try:
        sc.configure_udp_sink()
        print("[sdrangel] UDP Sink (H) configured", flush=True)
    except Exception as exc:
        print(f"[sdrangel] configure_udp_sink (H) error: {exc}", flush=True)
    if sc_v is not None:
        try:
            sc_v.configure_udp_sink()
            print("[sdrangel] UDP Sink (V) configured", flush=True)
        except Exception as exc:
            print(f"[sdrangel] configure_udp_sink (V) error: {exc}", flush=True)


def _sdrangel_setup_ssb_service(self):
    """Find/create SSBDemod + virtual audio devices for WSJT-X."""
    from ...sources.control.sdrangel import _sdrangel_ensure_ssb_service
    result = _sdrangel_ensure_ssb_service(self)
    parts = []
    if result.get('audio_h'):
        parts.append(f"H→'{result['audio_h']}'")
    if result.get('audio_v'):
        parts.append(f"V→'{result['audio_v']}'")
    msg = "SSB service: " + (", ".join(parts) if parts else "configured (no virtual audio)")
    _setlbl(self, '_sdrangel_ssb_status_val', msg)
    # Colour the status green if at least one sink was created.
    lbl = getattr(self, '_sdrangel_ssb_status_val', None)
    if lbl is not None:
        color = "#1a6b1a" if parts else "#8a3a00"
        lbl.setStyleSheet(f"QLabel {{ color: {color}; font-family: monospace; }}")


def _update_sdrangel_window(self, sig_str, noise_str, rate_str, drops_str):
    import time as _time
    sc   = getattr(self, 'sdrangel_client',   None)
    sc_v = getattr(self, 'sdrangel_client_v', None)
    is_dual = sc_v is not None and getattr(self, 'dual_pol', False)

    hw = sc.device_hw_type if sc is not None else "—"
    _setlbl(self, '_sdrangel_hw_type_val', hw)

    if hasattr(self, '_sdrangel_freq_val'):
        if sc is not None:
            self._sdrangel_freq_val.setText(f"{sc.center_freq_mhz_actual:.6f} MHz")
        else:
            self._sdrangel_freq_val.setText("—")

    _setlbl(self, '_sdrangel_dualpol_val',
            "Yes (H+V)" if is_dual else ("Yes (V offline)" if sc_v is not None else "No"))

    # Use source-level drop count rather than the generic pipeline drop counter.
    _drop_str = f"{sc.drop_count}" if sc is not None else "—"
    _set_stream_vals(self, "_sdrangel", rate_str, sig_str, noise_str, _drop_str)
    _set_queue_label(self, '_sdrangel_queue_val', sc.sample_queue if sc is not None else None)

    now = _time.monotonic()
    cur_count  = getattr(sc, 'recv_count', 0) if sc is not None else 0
    prev_count = getattr(self, '_sdrangel_prev_recv_count', cur_count)
    prev_time  = getattr(self, '_sdrangel_prev_recv_time',  now)
    dt = now - prev_time
    if dt >= 0.5:
        pps = (cur_count - prev_count) / dt if dt > 0 else 0.0
        self._sdrangel_prev_recv_count = cur_count
        self._sdrangel_prev_recv_time  = now
        _setlbl(self, '_sdrangel_pkt_rate_val',
                f"{pps:.0f} pkt/s" if pps > 0 else ("— pkt/s" if sc is not None else "—"))
    elif not hasattr(self, '_sdrangel_prev_recv_count'):
        self._sdrangel_prev_recv_count = cur_count
        self._sdrangel_prev_recv_time  = now
        _setlbl(self, '_sdrangel_pkt_rate_val', "—")

    # RF 0 (H) signal levels — use the shared IQ magnitude buffer.
    _ndb = _noise_floor_db(self)
    _peak_raw_db   = _compute_peak_db(self, '_td_mag_buf_raw')
    _peak_clean_db = _compute_peak_db(self, '_td_mag_buf')
    _peak_raw_str, _pr_color = _compute_peak_dbfs(self, '_td_mag_buf_raw')
    _peak_clean_str, _pc_color = _compute_peak_dbfs(self, '_td_mag_buf')
    _, noise_str_h = _compute_dbfs(self)
    _setlbl(self, '_sdrangel_noise_dbfs_h_val', noise_str_h)
    lbl = getattr(self, '_sdrangel_peak_raw_h_val', None)
    if lbl is not None:
        lbl.setText(_peak_raw_str); lbl.setStyleSheet(
            f"QLabel {{ color: {_pr_color}; font-family: monospace; }}")
    lbl = getattr(self, '_sdrangel_peak_clean_h_val', None)
    if lbl is not None:
        lbl.setText(_peak_clean_str); lbl.setStyleSheet(
            f"QLabel {{ color: {_pc_color}; font-family: monospace; }}")
    bar = getattr(self, '_sdrangel_blanker_bar', None)
    if bar is not None:
        bar.update_values(_ndb, _peak_clean_db, _peak_raw_db)

    # RF 1 (V) signal levels — show group when dual-pol active.
    rf1_grp = getattr(self, '_sdrangel_rf1_grp', None)
    if rf1_grp is not None:
        if is_dual and rf1_grp.isHidden():
            rf1_grp.show()
        elif not is_dual and not rf1_grp.isHidden():
            rf1_grp.hide()
    if is_dual:
        _peak_raw_v_db   = _compute_peak_db(self, '_td_mag_buf_raw_v')
        _peak_clean_v_db = _compute_peak_db(self, '_td_mag_buf_v')
        _peak_raw_v_str, _prv_color = _compute_peak_dbfs(self, '_td_mag_buf_raw_v')
        _peak_clean_v_str, _pcv_color = _compute_peak_dbfs(self, '_td_mag_buf_v')
        _ndb_v = _noise_floor_db(self, channel='v')
        _, noise_str_v = _compute_dbfs(self, channel='v')
        _setlbl(self, '_sdrangel_noise_dbfs_v_val', noise_str_v)
        lbl = getattr(self, '_sdrangel_peak_raw_v_val', None)
        if lbl is not None:
            lbl.setText(_peak_raw_v_str); lbl.setStyleSheet(
                f"QLabel {{ color: {_prv_color}; font-family: monospace; }}")
        lbl = getattr(self, '_sdrangel_peak_clean_v_val', None)
        if lbl is not None:
            lbl.setText(_peak_clean_v_str); lbl.setStyleSheet(
                f"QLabel {{ color: {_pcv_color}; font-family: monospace; }}")
        bar_v = getattr(self, '_sdrangel_blanker_bar_v', None)
        if bar_v is not None:
            bar_v.update_values(_ndb_v, _peak_clean_v_db, _peak_raw_v_db)
