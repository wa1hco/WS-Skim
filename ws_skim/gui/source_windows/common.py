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
"""Shared pieces of the receiver windows: label and form helpers, stream rows,
and the signal / noise / peak level readouts.
"""

import numpy as np
from PyQt5 import QtWidgets
import logging


log = logging.getLogger(__name__)


def _stat_label(parent, attr_name, init="—", color="#1a6b1a", font_size=None):
    size_rule = f" font-size: {font_size};" if font_size else ""
    lbl = QtWidgets.QLabel(init)
    lbl.setStyleSheet(f"QLabel {{ color: {color}; font-family: monospace;{size_rule} }}")
    setattr(parent, attr_name, lbl)
    return lbl


def _form_group(title, compact=False):
    grp  = QtWidgets.QGroupBox(title)
    form = QtWidgets.QFormLayout(grp)
    form.setRowWrapPolicy(QtWidgets.QFormLayout.DontWrapRows)
    form.setVerticalSpacing(1 if compact else 3)
    form.setHorizontalSpacing(8)
    if compact:
        form.setContentsMargins(6, 2, 6, 2)
    return grp, form


def _setlbl(parent, attr, text):
    lbl = getattr(parent, attr, None)
    if lbl is not None:
        lbl.setText(text)


def _add_stream_rows(form, parent, prefix):
    """Add the common IF stream rows to a QFormLayout."""
    form.addRow("Sample Rate:",  _stat_label(parent, f"{prefix}_rate_val"))
    form.addRow("Signal:",       _stat_label(parent, f"{prefix}_sig_dbfs_val"))
    form.addRow("Noise Floor:",  _stat_label(parent, f"{prefix}_noise_dbfs_val"))
    form.addRow("Buffer Drops:", _stat_label(parent, f"{prefix}_drops_val", color="#c76000"))
    form.addRow("Queue:",        _stat_label(parent, f"{prefix}_queue_val"))


def _set_stream_vals(self, prefix, rate_str, sig_str, noise_str, drops_str):
    _setlbl(self, f"{prefix}_rate_val",       rate_str)
    _setlbl(self, f"{prefix}_sig_dbfs_val",   sig_str)
    _setlbl(self, f"{prefix}_noise_dbfs_val", noise_str)
    _setlbl(self, f"{prefix}_drops_val",      drops_str)


def _set_queue_label(parent, attr, q):
    """Update a queue-fullness label from a queue.Queue object."""
    lbl = getattr(parent, attr, None)
    if lbl is None or q is None:
        return
    used    = q.qsize()
    maxsize = q.maxsize or 1
    pct     = used / maxsize * 100
    text    = f"{used} / {maxsize}  ({pct:.0f}%)"
    if pct >= 90:
        color = "#b71c1c"   # red — nearly full
    elif pct >= 50:
        color = "#c76000"   # orange — getting full
    else:
        color = "#1a6b1a"   # green — healthy
    lbl.setText(text)
    lbl.setStyleSheet(f"QLabel {{ color: {color}; font-family: monospace; }}")


def _compute_peak_db(self, buf_attr):
    """Return peak amplitude as a float dBFS value, or None if buffer is empty."""
    buf = getattr(self, buf_attr, None)
    if buf is None or len(buf) == 0:
        return None
    peak = float(np.max(buf))
    return 20.0 * np.log10(peak) if peak > 1e-10 else None


def _noise_floor_db(self, channel='h'):
    """Return noise floor (dBFS) for the specified channel, 'h' or 'v'.

    Falls back to the wideband estimator when available, else the
    per-bin-mean floor.  Channel-specific attributes have a ``_v`` suffix.
    """
    from ...processing import NB_FFT_SIZE
    suffix = '_v' if channel == 'v' else ''
    wb = getattr(self, f'_nb_wideband_floor{suffix}', None)
    if wb is not None and float(wb) > 1e-30:
        rms = float(wb / NB_FFT_SIZE) ** 0.5
        return 20.0 * np.log10(rms)
    nb = getattr(self, f'_nb_floor{suffix}', None)
    if nb is not None and float(nb) > 1e-10:
        return 20.0 * np.log10(float(nb))
    return None


def _compute_peak_dbfs(self, buf_attr='_td_mag_buf'):
    """Return (peak_dbfs_str, color) from an IQ magnitude buffer.

    Color reflects headroom: green > 10 dB below clip, orange 3–10 dB, red < 3 dB.
    """
    buf = getattr(self, buf_attr, None)
    if buf is None or len(buf) == 0:
        return "—", "#555555"
    peak = float(np.max(buf))
    if peak < 1e-10:
        return "—", "#555555"
    peak_db = 20.0 * np.log10(peak)
    s = f"{peak_db:.1f} dBFS"
    if peak_db >= -3.0:
        color = "#b71c1c"   # red — near clip
    elif peak_db >= -10.0:
        color = "#8a3a00"   # orange — getting close
    else:
        color = "#1a6b1a"   # green — healthy headroom
    return s, color


def _compute_dbfs(self, channel='h'):
    """Return (signal_dbfs, noise_dbfs) strings for the specified channel.

    noise_dbfs uses the wideband median noise floor estimator when available,
    falling back to the per-bin-mean _nb_floor.  ``channel`` selects H or V
    state (``_nb_floor`` / ``_nb_floor_v``).
    """
    from ...processing import NB_FFT_SIZE
    suffix  = '_v' if channel == 'v' else ''
    buf_name = '_td_mag_buf_v' if channel == 'v' else '_td_mag_buf'
    buf = getattr(self, buf_name, None)
    if buf is None or len(buf) == 0:
        return "—", "—"
    rms = float(np.sqrt(np.mean(buf.astype(np.float64) ** 2)))
    sig_str = "—" if rms < 1e-10 else f"{20.0 * np.log10(rms):.1f} dBFS"

    wb_floor = getattr(self, f'_nb_wideband_floor{suffix}', None)
    if wb_floor is not None and float(wb_floor) > 1e-30:
        rms_floor = float(wb_floor / NB_FFT_SIZE) ** 0.5
        noise_str = f"{20.0 * np.log10(rms_floor):.1f} dBFS"
    else:
        nb_floor = getattr(self, f'_nb_floor{suffix}', None)
        if nb_floor is not None and float(nb_floor) > 1e-10:
            noise_str = f"{20.0 * np.log10(float(nb_floor)):.1f} dBFS"
        else:
            noise_str = "—"
    return sig_str, noise_str
