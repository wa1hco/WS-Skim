# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""SDR Manager receiver: settings, connect, start, stop and the 48/96 kHz rate."""

from .. import rates
import logging
from .common import _clear_decode_panel_on_source_start, _set_dual_pol

logger = logging.getLogger(__name__)


def _sdrmanager_settings():
    """SDR Manager source settings from QSettings, with defaults.

    A launch from Skimmer Manager (``--sdr-url`` etc.) overrides them for
    this run only; see ``ws_skim.sources.control.sdrmanager._LAUNCH``.
    """
    from ...gui.visualizer import _SETTINGS as _S
    try:
        channel = int(_S.value('sdrmanager_channel', 0))
    except (ValueError, TypeError):
        channel = 0
    cfg = {
        'url': str(_S.value('sdrmanager_url', '') or '').strip(),
        'channel': 1 if channel == 1 else 0,
        'bandwidth_hz': None,
        'rate_hz': None,
    }
    cfg.update({k: v for k, v in _LAUNCH.items() if v is not None})
    return cfg


#: Per-run overrides from Skimmer Manager's launch command (never saved).
_LAUNCH: dict = {}
#: The whole launch, known before the main window is built.
_LAUNCH_WINDOW: dict = {}


def set_launch_window(url=None, channel=None, band=None, center_hz=None,
                      bandwidth_hz=None, rate_hz=None) -> dict:
    _LAUNCH_WINDOW.clear()
    _LAUNCH_WINDOW.update({
        "sdr_url": url, "channel": channel, "band": band,
        "center_hz": center_hz, "bandwidth_hz": bandwidth_hz, "rate_hz": rate_hz,
    })
    return dict(_LAUNCH_WINDOW)


def set_launch_overrides(url=None, channel=None, bandwidth_hz=None, rate_hz=None) -> None:
    if url is not None:
        _LAUNCH['url'] = str(url).strip()
    if channel is not None:
        _LAUNCH['channel'] = int(channel)
    if bandwidth_hz:
        _LAUNCH['bandwidth_hz'] = float(bandwidth_hz)
    if rate_hz:
        _LAUNCH['rate_hz'] = int(float(rate_hz))


def _connect_sdrmanager_client(self):
    """Create the SDR Manager source (called from on_select_source_sdrmanager)."""
    from ...gui.sdr_launch import locked_center_mhz
    fixed = locked_center_mhz(self)
    freq = fixed if fixed is not None else self.calling_freq_mhz
    if getattr(self, 'sdrmanager_client', None) is not None:
        self.sdrmanager_client.retune(freq)
        return
    try:
        from ..sdrmanager_source import SDRManagerSource
        cfg = _sdrmanager_settings()
        rate = cfg['rate_hz'] or rates.wanted_rate(self, "sdrmanager")
        extra = {"fixed_center": True} if fixed is not None else {}
        self.sdrmanager_client = SDRManagerSource(
            calling_freq_mhz=freq,
            target_rate=rate,
            url=cfg['url'], channel=cfg['channel'],
            bandwidth_hz=cfg['bandwidth_hz'],
            **extra,
        )
        self._sdrmanager_error = ""
        print("[sdrmanager] SDRManagerSource created", flush=True)
    except Exception as exc:
        print(f"[sdrmanager] SDRManagerSource creation failed: {exc}", flush=True)
        self.sdrmanager_client = None
        self._sdrmanager_error = f"Could not create the SDR Manager connection: {exc}"


def _start_sdrmanager_source(self) -> bool:
    if getattr(self, '_sdrmanager_started', False):
        return True
    if getattr(self, 'sdrmanager_client', None) is None:
        _connect_sdrmanager_client(self)
    if getattr(self, 'sdrmanager_client', None) is None:
        return False
    try:
        _set_dual_pol(self, False)
        self.sdrmanager_client.start()
        self._sdrmanager_started = True
        if hasattr(self, '_jt9_markers'):
            self._jt9_markers.clear()
        _clear_decode_panel_on_source_start(self)
        return True
    except Exception as exc:
        print(f"[sdrmanager] start error: {exc}", flush=True)
        self._sdrmanager_error = f"Could not start receiving from SDR Manager: {exc}"
        return False


def _reconcile_sdrmanager_rate(self):
    """96 kHz with FT8/FT4, 48 kHz with MSK144 alone; MSK144-alongside centre."""
    sc = getattr(self, 'sdrmanager_client', None)
    if sc is None:
        return
    if not _LAUNCH.get('rate_hz'):
        want = rates.wanted_rate(self, "sdrmanager")
        if sc.wanted_rate != want:
            sc.set_target_rate(want)
    if getattr(sc, 'fixed_center', False):
        return                        # keep the centre assigned by Skimmer Manager
    from ...decode import msk_alongside
    c = msk_alongside.wanted_center_mhz(self, int(getattr(self, 'sample_rate', 0) or 0))
    if c is None:
        c = getattr(sc, 'calling_freq_mhz', None)
    cur = getattr(sc, 'center_freq_mhz', None)
    if c is not None and (cur is None or abs(float(cur) - float(c)) > 1e-6):
        sc.set_center(c)


def _stop_sdrmanager_source(self):
    if not getattr(self, '_sdrmanager_started', False):
        return
    try:
        self.sdrmanager_client.stop()
    except Exception:
        logger.debug('%s: ignored error', '_stop_sdrmanager_source', exc_info=True)
    self._sdrmanager_started = False


def _restart_sdrmanager_client(self):
    """Apply new settings: drop the old slice and connect again."""
    _stop_sdrmanager_source(self)
    old = getattr(self, 'sdrmanager_client', None)
    if old is not None:
        try:
            old.stop()
        except Exception:
            pass
    self.sdrmanager_client = None
    _connect_sdrmanager_client(self)
