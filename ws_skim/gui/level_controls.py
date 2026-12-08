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
"""Slider handlers: display levels, detection levels, noise blanker factor and backend, time-domain scale and span.
"""


def on_min_level_changed(self, value):
    self.min_level = value
    self.min_level_label.setText(f"Min: {value} dB")
    self.spectrogram_img.setLevels([value, self.max_level])
    self.realtime_img.setLevels([value, self.max_level])
    if hasattr(self, 'spectrogram_img_v'):
        self.spectrogram_img_v.setLevels([value, self.max_level])
    if hasattr(self, 'realtime_img_v'):
        self.realtime_img_v.setLevels([value, self.max_level])


def on_max_level_changed(self, value):
    self.max_level = value
    self.max_level_label.setText(f"Max: {value} dB")
    self.spectrogram_img.setLevels([self.min_level, value])
    self.realtime_img.setLevels([self.min_level, value])
    if hasattr(self, 'spectrogram_img_v'):
        self.spectrogram_img_v.setLevels([self.min_level, value])
    if hasattr(self, 'realtime_img_v'):
        self.realtime_img_v.setLevels([self.min_level, value])


def on_detect_min_level_changed(self, value):
    self.detect_min_level = value * 0.5
    self.detect_min_level_label.setText(f"Min: {self.detect_min_level:.1f} dB")
    self.ch_detect_img.setLevels([self.detect_min_level, self.detect_max_level])
    if hasattr(self, 'ch_detect_img_v'):
        self.ch_detect_img_v.setLevels([self.detect_min_level, self.detect_max_level])


def on_detect_max_level_changed(self, value):
    self.detect_max_level = value * 0.5
    self.detect_max_level_label.setText(f"Max: {self.detect_max_level:.1f} dB")
    self.ch_detect_img.setLevels([self.detect_min_level, self.detect_max_level])
    if hasattr(self, 'ch_detect_img_v'):
        self.ch_detect_img_v.setLevels([self.detect_min_level, self.detect_max_level])


def on_sync_detect_min_level_changed(self, value):
    self.sync_detect_min_level = value * 0.5
    self.sync_detect_min_level_label.setText(f"Min: {self.sync_detect_min_level:.1f} dB")
    if hasattr(self, 'sync_detect_img'):
        self.sync_detect_img.setLevels([self.sync_detect_min_level, self.sync_detect_max_level])
    if hasattr(self, 'sync_detect_img_v'):
        self.sync_detect_img_v.setLevels([self.sync_detect_min_level, self.sync_detect_max_level])


def on_sync_detect_max_level_changed(self, value):
    self.sync_detect_max_level = value * 0.5
    self.sync_detect_max_level_label.setText(f"Max: {self.sync_detect_max_level:.1f} dB")
    if hasattr(self, 'sync_detect_img'):
        self.sync_detect_img.setLevels([self.sync_detect_min_level, self.sync_detect_max_level])
    if hasattr(self, 'sync_detect_img_v'):
        self.sync_detect_img_v.setLevels([self.sync_detect_min_level, self.sync_detect_max_level])


def on_nb_factor_changed(self, value):
    self.nb_factor = value * 0.1
    self.nb_factor_label.setText(f"{self.nb_factor:.1f}")
    from .visualizer import _SETTINGS
    from ..processing  import reset_msk144_detection_baseline
    _SETTINGS.setValue('nb_factor', self.nb_factor)
    # Large K steps change blanker throughput materially → detection
    # baseline can lag and falsely trigger the sustained-signal lockout.
    reset_msk144_detection_baseline(self)


def on_nb_factor_v_changed(self, value):
    self.nb_factor_v = value * 0.1
    if hasattr(self, 'nb_factor_v_label'):
        self.nb_factor_v_label.setText(f"{self.nb_factor_v:.1f}")
    from .visualizer import _SETTINGS
    from ..processing  import reset_msk144_detection_baseline
    _SETTINGS.setValue('nb_factor_v', self.nb_factor_v)
    reset_msk144_detection_baseline(self)


def _on_show_raw_power_toggled(self, checked):
    """Diagnostic: toggle the detection heatmap between pair_metric (dB
    above pct25) and raw squared-FFT power.  Detection-trigger logic is
    unaffected; only the displayed values change.

    See processing.process_iq_data — the heatmap-write site checks
    ``self._show_raw_power`` and writes the appropriate values to
    ``_ch_snr_history_h/v`` (squared-FFT detection panel) and
    ``_sync_snr_history_h/v`` (sync-correlator detection panel).

    Implementation note on display scaling: raw squared-FFT power sits
    around −90..−50 dBFS, well below the existing colour-scale slider's
    reach; raw sync-correlator output sits already in the slider window.
    Rather than fight the slider range, processing.py applies path-
    specific offsets (``_RAW_POWER_DISPLAY_OFFSET_DB_SQ`` = +85 dB,
    ``_RAW_POWER_DISPLAY_OFFSET_DB_SYNC`` = 0 dB) so both modes use the
    same slider calibration.  Channel-to-channel differences remain
    accurate; only the absolute dBFS axis is shifted.

    Not persisted across sessions: a diagnostic mode left enabled
    between runs would mislead the live operator into thinking the
    colour scale is broken.
    """
    self._show_raw_power = bool(checked)
    # Clear the history buffers so the freshly-toggled mode starts clean
    # at the current write position — without this, half the heatmap
    # would show old-mode values until the ring fills.
    if hasattr(self, '_ch_snr_history_h'):
        self._ch_snr_history_h[:] = -999.0
    if hasattr(self, '_ch_snr_history_v'):
        self._ch_snr_history_v[:] = -999.0
    if hasattr(self, '_sync_snr_history_h'):
        self._sync_snr_history_h[:] = -999.0
    if hasattr(self, '_sync_snr_history_v'):
        self._sync_snr_history_v[:] = -999.0


def on_nb_backend_changed(self, name):
    """User picked a blanker backend — apply and persist."""
    from .visualizer import _SETTINGS
    from .ft8_window import blanker_key
    self.set_blanker(name)
    _SETTINGS.setValue(blanker_key(getattr(self, 'mode', 'MSK144')), name)


def on_td_scale_changed(self, value):
    self.td_scale = value * 0.01   # slider 1–100 → y-max 0.01–1.0
    self.td_plot.setYRange(0.0, self.td_scale, padding=0)
    if hasattr(self, 'td_plot_v'):
        self.td_plot_v.setYRange(0.0, self.td_scale, padding=0)


def on_td_span_changed(self, value):
    self.td_span_ms = float(value)
    self.td_span_val_label.setText(f"{value} ms")
    self.td_plot.setTitle(f'IQ Magnitude — {value} ms')
    _td_ruler = getattr(self, 'td_ruler', None)
    if _td_ruler is not None:
        _td_ruler.setXRange(0.0, float(value), padding=0)
