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
"""SDRplay through SDRconnect: settings, auto-start, connect, start, stop, and
the sample-rate and receiver-2 reconcilers.
"""

from .. import rates
import logging
import time
from .common import _clear_decode_panel_on_source_start, _set_dual_pol

logger = logging.getLogger(__name__)


def _sdrconnect_autostart(_S, _bool) -> bool:
    """Auto-start defaults on.  An older 'never' launch setting turns it off."""
    missing = "__ws_skim_unset__"
    raw = _S.value('sdrconnect_autostart', missing)
    if raw != missing:
        return _bool('sdrconnect_autostart', True)
    return str(_S.value('sdrconnect_launch', 'headless')) != 'never'


def _sdrconnect_settings():
    """SDRplay (SDRconnect) source settings from QSettings, with defaults."""
    from ...gui.visualizer import _SETTINGS as _S
    from ..sdrconnect_source import DEFAULT_HOST, DEFAULT_PORT

    def _int(key, default):
        try:
            return int(_S.value(key, default))
        except (ValueError, TypeError):
            return default

    def _bool(key, default):
        v = _S.value(key, default)
        if isinstance(v, str):
            return v.strip().lower() in ('1', 'true', 'yes', 'on')
        return bool(v)

    return {
        'host':           str(_S.value('sdrconnect_host', DEFAULT_HOST)).strip() or DEFAULT_HOST,
        'port':           _int('sdrconnect_port', DEFAULT_PORT),
        'tuner':          str(_S.value('sdrconnect_tuner', 'primary')),
        'lna_state':      _int('sdrconnect_lna_state', -1),
        'control_tuning': _bool('sdrconnect_control_tuning', True),
        'launch':         str(_S.value('sdrconnect_launch', 'headless')),
        'autostart':      _sdrconnect_autostart(_S, _bool),
        'device_mode':    str(_S.value('sdrconnect_device_mode', 'single')),
        'antenna':        str(_S.value('sdrconnect_antenna', '')),
    }


def _connect_sdrconnect_client(self):
    """Create the SDRplay (SDRconnect) source (called from on_select_source_sdrconnect)."""
    if getattr(self, 'sdrconnect_client', None) is not None:
        self.sdrconnect_client.retune(self.calling_freq_mhz)
        return
    try:
        from ..sdrconnect_source import SDRconnectSource
        cfg = _sdrconnect_settings()
        if getattr(self, '_rx2_enabled', False):
            # Two receivers: tuner A here, tuner B in receivers.py, and a
            # freshly opened RSPduo goes straight into dual-tuner mode.
            cfg['tuner'] = 'primary'
            cfg['device_mode'] = 'dual'
        self.sdrconnect_client = SDRconnectSource(
            calling_freq_mhz=self.calling_freq_mhz,
            target_rate=rates.wanted_rate(self, "sdrconnect"),
            host=cfg['host'], port=cfg['port'], tuner=cfg['tuner'],
            lna_state=cfg['lna_state'], control_tuning=cfg['control_tuning'],
            autostart=cfg['autostart'], device_mode=cfg['device_mode'],
            antenna=cfg['antenna'],
        )
        print("[sdrconnect] SDRconnectSource created", flush=True)
    except Exception as exc:
        print(f"[sdrconnect] SDRconnectSource creation failed: {exc}", flush=True)
        self.sdrconnect_client = None


def _start_sdrconnect_source(self) -> bool:
    if getattr(self, '_sdrconnect_started', False):
        return True
    if getattr(self, 'sdrconnect_client', None) is None:
        return False
    try:
        _set_dual_pol(self, False)
        self.sdrconnect_client.start()      # non-blocking; status shows progress
        self._sdrconnect_started = True
        if hasattr(self, '_jt9_markers'):
            self._jt9_markers.clear()
        _clear_decode_panel_on_source_start(self)
        return True
    except Exception as exc:
        print(f"[sdrconnect] start error: {exc}", flush=True)
        import traceback; traceback.print_exc()
        return False


def _reconcile_rate(self):
    """Ask SDRconnect for 96 kHz with MSK144 off, 48 kHz with it on."""
    sc = getattr(self, 'sdrconnect_client', None)
    if sc is None or not hasattr(sc, 'set_target_rate'):
        return
    want = rates.wanted_rate(self, "sdrconnect")
    if getattr(sc, 'wanted_rate', want) != want:
        sc.set_target_rate(want)
    # Output centre: the calling frequency, or the MSK144-alongside layout
    # once the stream really runs at 96 kHz.
    if hasattr(sc, 'set_center'):
        from ...decode import msk_alongside
        c = msk_alongside.wanted_center_mhz(self, int(getattr(self, 'sample_rate', 0) or 0))
        if c is None:
            c = getattr(sc, 'calling_freq_mhz', None) or getattr(self, 'calling_freq_mhz', None)
        cur = getattr(sc, 'center_freq_mhz', None)
        if c is not None and (cur is None or abs(float(cur) - float(c)) > 1e-6):
            sc.set_center(c)


def _reconcile_rx2(self, force: bool = False):
    """Start / stop / retune receiver 2 (RSPduo tuner 2), twice a second."""
    now = time.monotonic()
    if not force and now - getattr(self, '_rx2_checked', 0.0) < 0.5:
        return
    self._rx2_checked = now
    from .. import receivers
    sc = getattr(self, 'sdrconnect_client', None)
    if (receivers.wanted(self) and getattr(self, 'rx2', None) is None
            and sc is not None and getattr(sc, 'tuner', 'primary') != 'primary'):
        self._rx2_error = ("Tuner 2 needs Tuner 1 on tuner A: set Tuner to "
                           "\"A (primary)\" in View → SDRplay (SDRconnect)")
        return
    try:
        receivers.reconcile(self)
    except Exception as exc:
        print(f"[rx2] reconcile error: {exc}", flush=True)


def _stop_sdrconnect_source(self):
    if getattr(self, 'rx2', None) is not None:
        from .. import receivers
        receivers.stop(self)
    if not getattr(self, '_sdrconnect_started', False):
        return
    try:
        self.sdrconnect_client.stop()
    except Exception:
        logger.debug('%s: ignored error', '_stop_sdrconnect_source', exc_info=True)
    self._sdrconnect_started = False
