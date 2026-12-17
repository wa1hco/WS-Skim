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
"""FlexRadio window, including the WSJT-X for WS Skim set-up button and status.
"""

from PyQt5 import QtWidgets, QtCore
import logging
from .common import _add_stream_rows, _form_group, _set_queue_label, _set_stream_vals, _setlbl, _stat_label

log = logging.getLogger(__name__)


def setup_flex_window(self, view_action):
    """Build the Flex Radio interface panel window."""
    from ..panel_window import _PanelWindow

    # All text in the Flex Radio window uses this font and size.
    _FSZ  = "10pt"
    _FONT = "monospace"
    # Stylesheet applied to each group box so that Qt's internally-created
    # form-row labels (addRow("Label:", widget)) also get the right size.
    _GRP_SS = (
        f"QGroupBox {{ font-family: {_FONT}; font-size: {_FSZ}; }}"
        f"QGroupBox::title {{ font-family: {_FONT}; font-size: {_FSZ}; }}"
        f"QLabel {{ font-family: {_FONT}; font-size: {_FSZ}; }}"
    )

    def _sl(attr, init="—", color="#1a6b1a"):
        return _stat_label(self, attr, init, color, font_size=_FSZ)

    win = _PanelWindow("WS Skim — Flex Radio", view_action, self, 'flex_geometry')
    win.setMinimumSize(280, 380)
    layout = QtWidgets.QVBoxLayout(win)
    layout.setContentsMargins(6, 6, 6, 6)
    layout.setSpacing(3)
    self._flex_win = win

    # ── Radio ──
    from ..visualizer import _SETTINGS
    radio_grp, radio_form = _form_group("Radio", compact=True)
    radio_grp.setStyleSheet(_GRP_SS)

    try:
        _saved_radio_ip = str(_SETTINGS.value('flex_radio_ip', ''))
    except Exception:
        _saved_radio_ip = ''
    # Drop a previously-saved value that clearly isn't an address (e.g. a typo
    # like "yes" that would crash socket.connect at startup).
    if _saved_radio_ip and ('.' not in _saved_radio_ip and ':' not in _saved_radio_ip):
        print(f"[radio] discarding non-address Radio IP from settings: {_saved_radio_ip!r}",
              flush=True)
        _saved_radio_ip = ''
        _SETTINGS.setValue('flex_radio_ip', '')
    self._flex_radio_ip_edit = QtWidgets.QLineEdit(_saved_radio_ip)
    self._flex_radio_ip_edit.setPlaceholderText("auto-discover")
    _radio_ip_base_ss = f"QLineEdit {{ font-family: {_FONT}; font-size: {_FSZ}; }}"
    _radio_ip_bad_ss  = (f"QLineEdit {{ font-family: {_FONT}; font-size: {_FSZ};"
                         f" background-color: #ffe0e0; }}")
    self._flex_radio_ip_edit.setStyleSheet(_radio_ip_base_ss)

    def _on_radio_ip_changed(text: str):
        # Accept empty (auto-discover), or anything containing a dot (IPv4 /
        # hostname) or colon (IPv6).  Refuse to persist bare tokens like
        # "yes" — they survive textChanged but explode at socket.connect.
        t = text.strip()
        valid = (t == '' or '.' in t or ':' in t)
        if valid:
            self._flex_radio_ip_edit.setStyleSheet(_radio_ip_base_ss)
            _SETTINGS.setValue('flex_radio_ip', t)
        else:
            self._flex_radio_ip_edit.setStyleSheet(_radio_ip_bad_ss)
            print(f"[radio] Radio IP {t!r} doesn't look like an address; not saving",
                  flush=True)

    self._flex_radio_ip_edit.textChanged.connect(_on_radio_ip_changed)
    radio_form.addRow("Radio IP:", self._flex_radio_ip_edit)

    # WS Skim's own panadapter (default off: follow the operator's SmartSDR pan).
    from ...sources.flex_pan import SETTING_KEY as _OWN_KEY
    try:
        _own_saved = str(_SETTINGS.value(_OWN_KEY, 'false')).lower() in ('true', '1')
    except Exception:
        _own_saved = False
    self._flex_own_pan = _own_saved
    self._flex_own_pan_cb = QtWidgets.QCheckBox("WS Skim makes its own panadapter")
    self._flex_own_pan_cb.setChecked(_own_saved)
    self._flex_own_pan_cb.setStyleSheet(f"QCheckBox {{ font-family: {_FONT}; font-size: {_FSZ}; }}")
    self._flex_own_pan_cb.setToolTip(
        "Experimental and Flex-specific.  Not needed for normal same-band\n"
        "click-to-work, which uses your existing radio and WSJT-X.\n\n"
        "On: WS Skim opens a panadapter of its own on the radio (it shows in\n"
        "SmartSDR and on the front panel, with a muted slice), keeps it on the\n"
        "selected band with the FT8 and FT4 frequencies inside, and receives it\n"
        "at 96 kHz (48 kHz while MSK144 is on).  It is removed when WS Skim\n"
        "stops.  Your own panadapters, slices and transmit settings are not\n"
        "touched.\n\n"
        "Off: WS Skim receives whatever your SmartSDR panadapter shows.")

    def _on_own_pan_toggled(checked: bool):
        self._flex_own_pan = bool(checked)
        _SETTINGS.setValue(_OWN_KEY, bool(checked))
        if not checked:
            try:
                from ...wsjtx import click_to_work as _ctw
                _ctw.close_session(self)      # WSJT-X for WS Skim goes with the pan
            except Exception as exc:
                print(f"[radio] could not close WSJT-X for WS Skim: {exc}", flush=True)
        if getattr(self, 'radio_client', None) is not None:
            self._flex_restart_pending = True   # the radio thread reconnects

    self._flex_own_pan_cb.toggled.connect(_on_own_pan_toggled)

    # WSJT-X for WS Skim (click-to-work on WS Skim's own slice).
    self._skim_wsjtx_btn = QtWidgets.QPushButton("Set up WSJT-X")
    self._skim_wsjtx_btn.setStyleSheet(f"QPushButton {{ font-family: {_FONT}; font-size: {_FSZ}; }}")
    self._skim_wsjtx_btn.setToolTip(
        "Makes a separate WSJT-X, \"WSJT-X for WS Skim\", that runs on WS Skim's own\n"
        "slice, and a launcher for it.  Then click a station in the roster\n"
        "and that WSJT-X calls it.  Your other WSJT-X copies are not changed.\n"
        "Experimental. Needs the own-panadapter box above, plus nCAT and nDAX for WS Skim's slice.")
    self._skim_wsjtx_btn.clicked.connect(lambda: _on_set_up_wsjtx(self))
    from ...wsjtx.skim_session import SETTING_KEY as _AUTO_KEY
    try:
        _auto_saved = str(_SETTINGS.value(_AUTO_KEY, 'true')).lower() in ('true', '1')
    except Exception:
        _auto_saved = True
    self._skim_autostart = _auto_saved
    self._skim_autostart_cb = QtWidgets.QCheckBox("Start WSJT-X for WS Skim with WS Skim")
    self._skim_autostart_cb.setChecked(_auto_saved)
    self._skim_autostart_cb.setStyleSheet(f"QCheckBox {{ font-family: {_FONT}; font-size: {_FSZ}; }}")
    self._skim_autostart_cb.setToolTip(
        "On: once WS Skim's own panadapter is up, WS Skim starts WSJT-X for WS Skim\n"
        "and leaves it running (with Enable Tx off) until WS Skim stops or the\n"
        "panadapter box is unticked, then closes it.  Make its window small or\n"
        "minimise it; when you click a station in the roster it comes back.\n"
        "If you close it, it starts again on your next click.\n"
        "Your other WSJT-X copies are never started or closed.\n\n"
        "Off: start WSJT-X for WS Skim yourself from its launcher.")

    def _on_autostart_toggled(checked: bool):
        self._skim_autostart = bool(checked)
        _SETTINGS.setValue(_AUTO_KEY, bool(checked))

    self._skim_autostart_cb.toggled.connect(_on_autostart_toggled)
    self._skim_wsjtx_val = QtWidgets.QLabel("")
    self._skim_wsjtx_val.setWordWrap(True)
    self._skim_wsjtx_val.setStyleSheet(
        f"QLabel {{ font-family: {_FONT}; font-size: {_FSZ}; color: #333333; }}")
    _skim_timer = QtCore.QTimer(win)
    _skim_timer.setInterval(2000)
    _skim_timer.timeout.connect(lambda: _refresh_skim_wsjtx(self))
    _skim_timer.start()
    self._skim_wsjtx_timer = _skim_timer

    _flex_status_lbl = _sl("_flex_status_val", "Idle", "#c76000")
    _flex_status_lbl.setWordWrap(True)
    radio_form.addRow("Status:",   _flex_status_lbl)
    radio_form.addRow("Model:",    _sl("_flex_model_val"))
    radio_form.addRow("Serial:",   _sl("_flex_serial_val"))
    radio_form.addRow("Firmware:", _sl("_flex_firmware_val"))
    radio_form.addRow("IP:",       _sl("_flex_ip_val"))
    layout.addWidget(radio_grp)

    exp_grp, exp_form = _form_group("Experimental")
    exp_grp.setStyleSheet(_GRP_SS)
    exp_form.addRow(self._flex_own_pan_cb)
    exp_form.addRow(self._skim_wsjtx_btn)
    exp_form.addRow(self._skim_autostart_cb)
    exp_form.addRow(self._skim_wsjtx_val)
    layout.addWidget(exp_grp)

    # ── Panadapters + Slices ──
    _TBL_FONT = _FONT
    _TBL_SZ   = _FSZ

    state_grp = QtWidgets.QGroupBox("Radio State")
    state_grp.setStyleSheet(
        f"QGroupBox {{ font-family: {_TBL_FONT}; font-size: {_TBL_SZ}; }}"
        f"QGroupBox::title {{ font-family: {_TBL_FONT}; font-size: {_TBL_SZ}; }}"
    )
    state_layout = QtWidgets.QVBoxLayout(state_grp)
    state_layout.setContentsMargins(4, 4, 4, 4)
    state_layout.setSpacing(2)

    def _make_table(col_headers, show_vheader=False):
        tbl = QtWidgets.QTableWidget(4, len(col_headers))
        tbl.setHorizontalHeaderLabels(col_headers)
        tbl.verticalHeader().setVisible(show_vheader)
        tbl.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        tbl.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        tbl.setFocusPolicy(QtCore.Qt.NoFocus)
        tbl.setStyleSheet(
            f"QTableWidget {{ font-family: {_TBL_FONT}; font-size: {_TBL_SZ}; "
            f"gridline-color: #cccccc; background: #ffffff; color: #000000; }}"
            f"QHeaderView::section {{ font-family: {_TBL_FONT}; font-size: {_TBL_SZ}; "
            f"background: #f0f0f0; color: #333333; "
            f"padding: 1px; border: 1px solid #cccccc; }}"
            f"QTableWidget::item {{ padding: 1px; }}"
        )
        tbl.horizontalHeader().setStretchLastSection(True)
        tbl.horizontalHeader().setDefaultSectionSize(70)
        tbl.verticalHeader().setDefaultSectionSize(20)
        tbl.setShowGrid(True)
        row_h = tbl.verticalHeader().defaultSectionSize()
        hdr_h = tbl.horizontalHeader().sizeHint().height()
        tbl.setFixedHeight(hdr_h + 4 * row_h + 2)
        return tbl

    pan_lbl = QtWidgets.QLabel("Panadapters")
    pan_lbl.setStyleSheet(f"QLabel {{ font-family: {_TBL_FONT}; font-size: {_TBL_SZ}; color: #555555; }}")
    state_layout.addWidget(pan_lbl)
    self._flex_pan_table = _make_table(["Fc (kHz)", "Span", "Ant", "DAXIQ"], show_vheader=True)
    for row in range(4):
        self._flex_pan_table.setVerticalHeaderItem(row, QtWidgets.QTableWidgetItem(str(row)))
        for col in range(4):
            item = QtWidgets.QTableWidgetItem("—")
            item.setTextAlignment(QtCore.Qt.AlignCenter)
            self._flex_pan_table.setItem(row, col, item)
    state_layout.addWidget(self._flex_pan_table)

    slice_lbl = QtWidgets.QLabel("Slices")
    slice_lbl.setStyleSheet(f"QLabel {{ font-family: {_TBL_FONT}; font-size: {_TBL_SZ}; color: #555555; }}")
    state_layout.addWidget(slice_lbl)
    self._flex_slice_table = _make_table(["Freq (kHz)", "Mode", "Pan", "DAX", "Owner"], show_vheader=True)
    for row in range(4):
        ltr_item = QtWidgets.QTableWidgetItem(str(row))
        ltr_item.setTextAlignment(QtCore.Qt.AlignCenter)
        self._flex_slice_table.setVerticalHeaderItem(row, ltr_item)
        for col in range(5):
            item = QtWidgets.QTableWidgetItem("—")
            item.setTextAlignment(QtCore.Qt.AlignCenter)
            self._flex_slice_table.setItem(row, col, item)
    state_layout.addWidget(self._flex_slice_table)

    layout.addWidget(state_grp)

    # ── DAXIQ Stream ──
    dax_grp, dax_form = _form_group("DAXIQ Stream", compact=True)
    dax_grp.setStyleSheet(_GRP_SS)
    dax_form.addRow("DAX Channel:", _sl("_flex_dax_ch_val"))
    dax_form.addRow("Stream ID:",   _sl("_flex_stream_id_val"))
    dax_form.addRow("UDP Port:",    _sl("_flex_udp_port_val"))
    dax_form.addRow("Mode:",        _sl("_flex_mode_val"))
    dax_form.addRow("Pkt Rate:",    _sl("_flex_pkt_rate_val"))
    dax_form.addRow("Queue:",       _sl("_flex_vita_queue_val"))
    dax_form.addRow("Loss:",        _sl("_flex_loss_val"))
    layout.addWidget(dax_grp)

    # ── IF Stream ──
    stream_grp, stream_form = _form_group("IF Stream", compact=True)
    stream_grp.setStyleSheet(_GRP_SS)
    _if_lbl = QtWidgets.QLabel("IF centre:")
    _if_lbl.setToolTip(
        "Frequency at DC in the DAX IQ stream (digital IF). "
        "Matches the SmartSDR slice or panadapter centre tied to this stream."
    )
    stream_form.addRow(_if_lbl, _sl("_flex_freq_val"))
    _msk_lbl = QtWidgets.QLabel("Decodable dial range:")
    _msk_lbl.setToolTip(
        "USB dial frequency range a station can be tuned to and still be decoded. "
        "Derived from the channelizer audio passband (300–2700 Hz above each channel "
        "centre), converted to dial frequency by subtracting the 1500 Hz MSK144 "
        "audio reference.  Covers all auto-detect channels within the IF passband."
    )
    _msk_val = _sl("_flex_msk_span_val", "—")
    _msk_val.setToolTip(_msk_lbl.toolTip())
    stream_form.addRow(_msk_lbl, _msk_val)
    _add_stream_rows(stream_form, self, "_flex")
    layout.addWidget(stream_grp)

    layout.addStretch()


def _update_flex_window(self, sig_str, noise_str, rate_str, drops_str):
    rc   = getattr(self, 'radio_client', None)
    tcp  = rc._tcp       if rc else None
    dax  = rc._dax_setup if rc else None
    vita = rc._vita      if rc else None

    # Status
    if rc is None:
        _err = getattr(self, '_flex_last_error', '')
        status, color = (_err, "#b71c1c") if _err else ("Idle", "#555555")
    elif getattr(rc, 'owned_error', None):
        status, color = rc.owned_error, "#b71c1c"
    elif tcp is None:
        status, color = "Discovering...", "#c76000"
    elif not getattr(tcp, '_running', False):
        _err = getattr(self, '_flex_last_error', '')
        status = (f"Not connected ({_err}); trying again" if _err
                  else "TCP disconnected")
        color = "#b71c1c"
    elif vita is None:
        status, color = "Configuring DAXIQ...", "#c76000"
    elif getattr(vita, '_running', False):
        if getattr(rc, 'transmitting', False):
            status, color = "Transmitting", "#cc4400"
        else:
            status, color = "Receiving", "#1a6b1a"
    else:
        status, color = "VITA stopped", "#b71c1c"
    lbl = getattr(self, '_flex_status_val', None)
    if lbl is not None:
        lbl.setText(status)
        lbl.setStyleSheet(f"QLabel {{ color: {color}; font-family: monospace; }}")

    # IF stream (DAX IQ DC = digital IF reference frequency)
    if hasattr(self, '_flex_freq_val'):
        freq = None
        if dax is not None:
            freq = dax.pan_frequency_mhz or dax.slice_frequency_mhz
        if freq:
            self._flex_freq_val.setText(f"{freq * 1000:.3f} kHz")
            offset_hz = abs(freq - self.center_freq_mhz) * 1e6
            freq_color = "#b71c1c" if offset_hz > 2000 else "#1a6b1a"
        else:
            self._flex_freq_val.setText(f"{self.center_freq_mhz * 1000:.3f} kHz (req)")
            freq_color = "#1a6b1a"
        self._flex_freq_val.setStyleSheet(
            f"QLabel {{ color: {freq_color}; font-family: monospace; }}"
        )
        pan_mhz = float(freq) if freq else float(self.center_freq_mhz)
        if hasattr(self, '_flex_msk_span_val'):
            from ...dsp.channel_plan import msk144_rf_usb_span_edges_mhz, JT9_AUDIO_CENTER_HZ

            ch_offset = getattr(getattr(self, '_ch_state', None), 'channel_offset_hz', 0.0)
            rf_lo, rf_hi, k_lo, k_hi = msk144_rf_usb_span_edges_mhz(
                pan_mhz, channel_offset_hz=ch_offset
            )
            if k_lo < 0 or k_hi < 0:
                self._flex_msk_span_val.setText("—")
            else:
                dial_lo = rf_lo - JT9_AUDIO_CENTER_HZ / 1e6
                dial_hi = rf_hi - JT9_AUDIO_CENTER_HZ / 1e6
                # Round to integer kHz: low side up, high side down
                dial_lo_khz = int(dial_lo * 1000 + 0.9999)   # ceil
                dial_hi_khz = int(dial_hi * 1000)             # floor
                self._flex_msk_span_val.setText(
                    f"{dial_lo_khz} – {dial_hi_khz} kHz"
                )
    _set_stream_vals(self, "_flex", rate_str, sig_str, noise_str, drops_str)

    # Radio identity
    if tcp is not None:
        radio = getattr(tcp, 'radio', None)
        if radio is not None:
            _setlbl(self, '_flex_model_val',    radio.model or "—")
            _setlbl(self, '_flex_serial_val',   radio.serial or "—")
            _setlbl(self, '_flex_firmware_val', radio.version or "—")
            _setlbl(self, '_flex_ip_val',       f"{radio.ip}:{radio.port}")

    # DAXIQ stream
    if dax is not None:
        _setlbl(self, '_flex_dax_ch_val', str(dax.dax_channel))
        sid = dax.stream_id
        _setlbl(self, '_flex_stream_id_val', f"0x{sid:08x}" if sid else "—")
        _setlbl(self, '_flex_udp_port_val',  str(dax.listen_port))
        slice_id = dax.slice_id
        _owned = getattr(rc, 'owned', None)
        if _owned is not None and _owned.pan_id:
            mode = f"Own pan, {(_owned.rate or 48000) // 1000} kHz"
        elif slice_id is None:
            mode = "—"
        elif slice_id == 0:
            mode = "Panadapter"
        else:
            mode = f"Slice {slice_id}"
        _setlbl(self, '_flex_mode_val', mode)

    if vita is not None:
        total    = vita.packet_count
        missed   = vita.missed_count
        loss_pct = (missed / total * 100) if total > 0 else 0.0
        prev     = getattr(self, '_flex_prev_pkt_count', total)
        rate     = (total - prev) * 10   # update_displays runs at 10 Hz
        self._flex_prev_pkt_count = total
        _setlbl(self, '_flex_pkt_rate_val', f"{rate:,} /s")
        _setlbl(self, '_flex_loss_val',     f"{loss_pct:.3f}%")
        _set_queue_label(self, '_flex_vita_queue_val', vita.out_q)
    else:
        _setlbl(self, '_flex_pkt_rate_val',   "—")
        _setlbl(self, '_flex_vita_queue_val', "—")
        _setlbl(self, '_flex_loss_val',       "—")

    # IF Stream queue (same underlying queue)
    q = rc.sample_queue if rc is not None else None
    _set_queue_label(self, '_flex_queue_val', q)

    # Radio State: panadapter table (4 fixed rows, indexed by pan number 0-3)
    if hasattr(self, '_flex_pan_table') and dax is not None:
        from PyQt5.QtGui import QColor
        tbl_active   = QColor("#1a6b1a")
        tbl_inactive = QColor("#aaaaaa")
        for row in range(4):
            # Identify pan by its low byte (0x40000000 → 0, 0x40000001 → 1, etc.)
            pid = next((p for p in dax.known_pans if (p & 0xFF) == row), None)
            if pid is not None:
                info   = dax.known_pans[pid]
                center = info.get("center")
                bw_hz  = info.get("bandwidth")
                daxiq  = info.get("daxiq_channel") or ("1" if pid == dax.pan_id else "")
                ant    = info.get("rxant") or info.get("ant") or "?"
                # Fc: integer kHz rounded to nearest
                fc_str = f"{int(round(center * 1000))}" if center is not None else "?"
                bw_str = f"{int(round(bw_hz / 1e3))} kHz" if bw_hz is not None else "?"
                color  = tbl_active
            else:
                fc_str = bw_str = ant = daxiq = "—"
                color  = tbl_inactive
            for col, text in enumerate((fc_str, bw_str, ant, str(daxiq))):
                item = self._flex_pan_table.item(row, col)
                if item:
                    item.setText(text)
                    item.setForeground(color)

    # Radio State: slice table (4 fixed rows A-D, indexed by slice number 0-3)
    if hasattr(self, '_flex_slice_table') and dax is not None:
        from PyQt5.QtGui import QColor
        tbl_active   = QColor("#1a6b1a")
        tbl_daxiq    = QColor("#0044cc")
        tbl_inactive = QColor("#aaaaaa")

        # Build handle -> short owner name from known GUI clients
        gui_clients = tcp.get_gui_clients() if tcp else []
        handle_to_owner = {}
        for c in gui_clients:
            handle = (c.get("handle") or "").lower()
            # Prefer station name, fall back to program, then IP
            name = c.get("station") or c.get("program") or c.get("ip") or handle
            if name.startswith("SmartSDR"):
                name = name[len("SmartSDR"):].lstrip("-").strip() or "SmartSDR"
            handle_to_owner[handle] = name

        for row in range(4):
            info = dax.known_slices.get(row)
            if info is not None:
                freq   = info.get("RF_frequency_mhz")
                mode   = info.get("mode", "?")
                pan_id = info.get("pan_id")
                dax_ch = info.get("dax", 0)
                handle = (info.get("client_handle") or "").lower()
                freq_str  = f"{int(round(freq * 1000))}" if freq is not None else "?"
                pan_str   = str(pan_id & 0xFF) if pan_id else "?"
                dax_str   = str(dax_ch) if dax_ch else "—"
                owner_str = handle_to_owner.get(handle, handle[:10] if handle else "?")
                color = tbl_daxiq if row == dax.slice_id else tbl_active
            else:
                freq_str = mode = pan_str = dax_str = owner_str = "—"
                color = tbl_inactive
            for col, text in enumerate((freq_str, mode, pan_str, dax_str, owner_str)):
                item = self._flex_slice_table.item(row, col)
                if item:
                    item.setText(text)
                    item.setForeground(color)


def _refresh_skim_wsjtx(self) -> None:
    """Flex window line: WSJT-X for WS Skim state and the transmit-slice warning."""
    lbl = getattr(self, '_skim_wsjtx_val', None)
    if lbl is None:
        return
    try:
        from ...wsjtx import click_to_work
        if getattr(self, 'radio_client', None) is not None:
            click_to_work.apply_dax_audio(self)
        click_to_work.session_tick(self)
        # This line is only for WSJT-X for WS Skim (own pan), not the operator path.
        st = click_to_work._state_own_pan(self)
        rc = getattr(self, 'radio_client', None)
        notice = str(getattr(rc, 'own_pan_notice', '') or '') if rc is not None else ''
        agc_note = _agc_notice(self, rc)
        if agc_note:
            notice = f"{notice}\n{agc_note}" if notice else agc_note
    except Exception as exc:
        lbl.setText(f"WSJT-X for WS Skim: {exc}")
        return
    if not st.get("set_up"):
        lbl.setText(notice)
        return
    text = st.get("text", "") + (f"\n{notice}" if notice else "")
    if st.get("warning"):
        lbl.setText(f"{text}\n{st['warning']}")
        lbl.setStyleSheet(lbl.styleSheet().replace("#333333", "#a03000"))
    else:
        lbl.setText(text)
        lbl.setStyleSheet(lbl.styleSheet().replace("#a03000", "#333333"))


def _agc_notice(self, rc) -> str:
    """Receive-level (AGC-T) note for WS Skim's own slice; a new note also
    goes to the status bar once."""
    if rc is None or not getattr(rc, 'own_pan', False):
        return ''
    note = str(getattr(rc, 'agc_notice', '') or '')
    if note and note != getattr(self, '_agc_note_shown', ''):
        self._agc_note_shown = note
        try:
            self.statusBar().showMessage(note, 15000)
        except Exception:
            log.debug('%s: ignored error', '_agc_notice', exc_info=True)
    return note


def _on_set_up_wsjtx(self) -> None:
    """Write WSJT-X for WS Skim's settings and launcher; explain the result."""
    from ...wsjtx import skim_wsjtx, click_to_work
    from ...wsjtx import wsjtx_udp as _wu
    rc = getattr(self, 'radio_client', None)
    letter = getattr(rc, 'own_slice_letter', None) if rc is not None else None
    if rc is None or not getattr(rc, 'own_pan', False):
        letter = None
    freq_mhz = float(getattr(self, 'calling_freq_mhz', 0.0) or 0.0)
    band = _wu.band_label(freq_mhz * 1e6) if freq_mhz else ""
    dials = click_to_work.standard_dials_hz("FT8", band) if band else []
    dial = dials[0] if dials else None
    try:
        from ..roster_window import _station_from_settings
        call, grid = _station_from_settings()
    except Exception:
        call, grid = "", ""
    try:
        plan = skim_wsjtx.plan_setup(letter, int(dial or freq_mhz * 1e6 or 14_074_000), "FT8",
                                     my_call=call, my_grid=grid)
        done = skim_wsjtx.set_up(plan)
    except skim_wsjtx.SetupError as exc:
        QtWidgets.QMessageBox.information(self._flex_win, "Set up WSJT-X", str(exc))
        return
    except OSError as exc:
        QtWidgets.QMessageBox.warning(self._flex_win, "Set up WSJT-X",
                                      f"WS Skim could not write the WSJT-X settings: {exc}")
        return
    click_to_work.apply_dax_audio(self)
    click_to_work.link(self)
    QtWidgets.QMessageBox.information(self._flex_win, "Set up WSJT-X",
                                      skim_wsjtx.summary(plan, done))
