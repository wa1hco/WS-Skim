# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""SDR Manager source window: settings plus live slice status."""

import logging

from PyQt5 import QtWidgets
from .common import _add_stream_rows, _form_group, _set_queue_label, _set_stream_vals, _setlbl, _stat_label

log = logging.getLogger(__name__)

_CHANNEL_CHOICES = ((0, "Channel 0 (Tuner 1)"), (1, "Channel 1 (Tuner 2)"))


def setup_sdrmanager_window(self, view_action):
    """Build the SDR Manager source window."""
    from ..panel_window import _PanelWindow
    from ...sources.control.sdrmanager import _sdrmanager_settings

    win = _PanelWindow("WS Skim — SDR Manager", view_action, self, 'sdrmanager_geometry')
    win.setMinimumSize(360, 380)
    layout = QtWidgets.QVBoxLayout(win)
    layout.setContentsMargins(8, 8, 8, 8)
    layout.setSpacing(6)
    self._sdrmanager_win = win
    cfg = _sdrmanager_settings()

    help_lbl = QtWidgets.QLabel(
        "WS Skim gets IQ from SDR Manager, which owns the radio and shares it "
        "with every skimmer on this computer.  Start the radio in SDR Manager "
        "first.  Leave Server blank to find SDR Manager automatically.  If the "
        "radio is unplugged or stopped, WS Skim stops listening and says so; "
        "pick SDR Manager again in the Source list to retry.")
    help_lbl.setWordWrap(True)
    help_lbl.setStyleSheet("QLabel { color: #444444; }")
    layout.addWidget(help_lbl)

    grp, form = _form_group("Settings")
    self._sdrm_url_edit = QtWidgets.QLineEdit(cfg['url'])
    self._sdrm_url_edit.setPlaceholderText("Automatic")
    self._sdrm_url_edit.setToolTip("SDR Manager address.  Leave blank to find it automatically "
                                  "(normally on this computer).")
    form.addRow("Server:", self._sdrm_url_edit)
    self._sdrm_channel_combo = QtWidgets.QComboBox()
    for key, label in _CHANNEL_CHOICES:
        self._sdrm_channel_combo.addItem(label, key)
    self._sdrm_channel_combo.setCurrentIndex(max(0, self._sdrm_channel_combo.findData(cfg['channel'])))
    self._sdrm_channel_combo.setToolTip("Which tuner of a dual-tuner radio (such as the RSPduo) "
                                       "the slice comes from.  Channel 1 needs dual-tuner mode.")
    form.addRow("Channel:", self._sdrm_channel_combo)
    btn = QtWidgets.QPushButton("Apply and Reconnect")
    btn.clicked.connect(lambda: on_sdrmanager_apply_clicked(self))
    form.addRow(btn)
    layout.addWidget(grp)

    st, sf = _form_group("Status")
    self._sdrm_status_val = _stat_label(self, "_sdrm_status_val", color="#1a1a1a")
    self._sdrm_status_val.setWordWrap(True)
    self._sdrm_status_val.setStyleSheet("QLabel { color: #1a1a1a; }")
    sf.addRow("State:", self._sdrm_status_val)
    sf.addRow("Server:", _stat_label(self, "_sdrm_server_val"))
    sf.addRow("Slice:", _stat_label(self, "_sdrm_slice_val"))
    sf.addRow("Centre:", _stat_label(self, "_sdrm_centre_val"))
    sf.addRow("Slice Rate:", _stat_label(self, "_sdrm_rate_val"))
    sf.addRow("Resampling:", _stat_label(self, "_sdrm_resamp_val"))
    sf.addRow("Dropped:", _stat_label(self, "_sdrm_drops_val"))
    _add_stream_rows(sf, self, "_sdrm")
    layout.addWidget(st)
    layout.addStretch()


def on_sdrmanager_apply_clicked(self):
    """Save SDR Manager settings and reconnect with them."""
    from ..visualizer import _SETTINGS
    from ...sources.control.sdrmanager import _restart_sdrmanager_client
    _SETTINGS.setValue('sdrmanager_url', self._sdrm_url_edit.text().strip())
    _SETTINGS.setValue('sdrmanager_channel', int(self._sdrm_channel_combo.currentData() or 0))
    if getattr(self, 'source_mode', '') == 'sdrmanager':
        from ..sdr_launch import follow_radio, launch_spec
        if not launch_spec(self):
            follow_radio(self)
        _restart_sdrmanager_client(self)


def _update_sdrmanager_window(self, sig_str, noise_str, rate_str, drops_str):
    sc = getattr(self, 'sdrmanager_client', None)
    if sc is None:
        _setlbl(self, '_sdrm_status_val', "Not started")
        for a in ('_sdrm_server_val', '_sdrm_slice_val', '_sdrm_centre_val', '_sdrm_rate_val',
                  '_sdrm_resamp_val', '_sdrm_drops_val'):
            _setlbl(self, a, "—")
        _set_queue_label(self, '_sdrm_queue_val', None)
        return
    state = sc.status_text
    if sc.ended:
        state = "■ Stopped — " + state
    _setlbl(self, '_sdrm_status_val', state)
    _setlbl(self, '_sdrm_server_val', f"{sc.url or '—'} ({sc.discovery})" if sc.url else "—")
    if sc.slice_id is not None:
        ch = "" if sc.slice_channel is None else f", channel {sc.slice_channel}"
        _setlbl(self, '_sdrm_slice_val', f"{sc.slice_id}{ch}")
    else:
        _setlbl(self, '_sdrm_slice_val', "—")
    _setlbl(self, '_sdrm_centre_val',
            f"{sc.slice_center_hz/1e6:.6f} MHz" if sc.slice_center_hz else "—")
    _setlbl(self, '_sdrm_rate_val', f"{sc.slice_rate_hz:.0f} Hz" if sc.slice_rate_hz else "—")
    _setlbl(self, '_sdrm_resamp_val', sc.resample_desc)
    _setlbl(self, '_sdrm_drops_val', f"{sc.dropped} frames, {sc.queue_drops} queue")
    _set_stream_vals(self, "_sdrm", rate_str, sig_str, noise_str,
                     str(sc.dropped + sc.queue_drops))
    _set_queue_label(self, '_sdrm_queue_val', sc.sample_queue)


def _sdrmanager_status_bar(self):
    """Show an SDR Manager problem in the status bar once each time it changes."""
    sc = getattr(self, 'sdrmanager_client', None)
    if getattr(self, 'source_mode', None) != 'sdrmanager' or sc is None:
        self._sdrm_last_status = None
        return
    key = (sc.status, sc.status_text)
    if key == getattr(self, '_sdrm_last_status', None):
        return
    self._sdrm_last_status = key
    if sc.status in ('unreachable', 'refused', 'error', 'ended'):
        try:
            self.statusBar().showMessage("SDR Manager: " + sc.status_text, 15000)
        except Exception:
            log.debug('%s: ignored error', '_sdrmanager_status_bar', exc_info=True)
