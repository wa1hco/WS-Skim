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
"""FlexRadio DAXIQ receiver: connect, start, stop, restart and the owned-pan reconciler.
"""

from .. import rates
import logging
import time
import importlib
from .common import _clear_decode_panel_on_source_start, _set_dual_pol

logger = logging.getLogger(__name__)


def _connect_radio_client(self):
    """Instantiate FlexDAXIQ on first use (called from on_select_source_radio)."""
    if self.radio_client is not None:
        return   # already connected
    import time as _time
    t0 = _time.monotonic()
    try:
        print("[radio] importing flexclient...", flush=True)
        flex_client_module = importlib.import_module('flexclient')
        t_import = _time.monotonic()
        print(f"[radio] import done ({t_import - t0:.2f}s); calling FlexDAXIQ(...)", flush=True)
        flex_client_class = flex_client_module.FlexDAXIQ
        _radio_ip_edit = getattr(self, '_flex_radio_ip_edit', None)
        _radio_ip = _radio_ip_edit.text().strip() if _radio_ip_edit is not None else ''
        _radio_ip = _radio_ip or None
        _own = bool(getattr(self, '_flex_own_pan', False))
        print(f"[radio] calling FlexDAXIQ(radio_ip={_radio_ip!r}, own_pan={_own})", flush=True)
        _kw = {}
        if _own:
            from ...user_paths import config_dir as _cfg_dir
            _kw = dict(own_pan=True,
                       owned_store_path=str(_cfg_dir() / 'flex_owned_pan.json'))
        self.radio_client = flex_client_class(
            radio_ip=_radio_ip,
            center_freq_mhz=self.center_freq_mhz,
            sample_rate=rates.BASE_RATE,
            dax_channel=1,
            bind_client_id=getattr(self, 'bind_client_id', None),
            **_kw,
        )
        if _own:
            from .. import flex_pan, agc_audio
            # Sets AGC off and the level of WS Skim's own slice from its DAX audio (WSJT-X's view).
            self.radio_client.agc_audio_tap_factory = agc_audio.tap_for_letter
            flex_pan.reconcile(self)   # centre + rate before start() creates the pan
        t_connect = _time.monotonic()
        print(f"[radio] FlexDAXIQ connected ({t_connect - t_import:.2f}s in ctor; {t_connect - t0:.2f}s total)", flush=True)
    except Exception as exc:
        t_fail = _time.monotonic()
        print(f"[radio] FlexDAXIQ connection failed after {t_fail - t0:.2f}s: {exc}", flush=True)
        self.radio_client = None


#: Seconds between attempts to (re)connect to the radio: the first retry is
#: quick, later ones back off so a radio that is off does not fill the log.
RECONNECT_DELAYS_S = (1.0, 2.0, 5.0, 10.0, 30.0)

#: Seconds to wait before reconnecting after WS Skim's own panadapter vanishes
#: while the TCP connection stays up.  Backs off if it keeps disappearing
#: within ``PAN_GONE_BACKOFF_WINDOW_S`` so WS Skim never hammers the radio.
PAN_GONE_DELAYS_S = (2.0, 5.0, 15.0, 30.0, 60.0)
PAN_GONE_BACKOFF_WINDOW_S = 120.0


def reconnect_delay_s(failures: int) -> float:
    """Wait before the next attempt after ``failures`` failed ones in a row."""
    if failures <= 0:
        return 0.0
    return RECONNECT_DELAYS_S[min(failures, len(RECONNECT_DELAYS_S)) - 1]


def pan_gone_delay_s(count: int) -> float:
    """Wait before reconnecting after ``count`` pan-gone events in a row."""
    if count <= 0:
        return 0.0
    return PAN_GONE_DELAYS_S[min(count, len(PAN_GONE_DELAYS_S)) - 1]


def _start_radio_source(self) -> bool:
    if self._radio_started:
        return True
    if self.radio_client is None:
        return False
    if time.monotonic() < getattr(self, '_flex_retry_at', 0.0):
        return False                       # backing off after a failed attempt
    try:
        _set_dual_pol(self, False)
        self.radio_client.start()
        self._radio_started = True
        if int(getattr(self, '_flex_failures', 0)) > 0:
            logger.info("Flex connection up after %d failed attempt(s)",
                        int(getattr(self, '_flex_failures', 0)))
        self._flex_last_error = ''
        self._flex_logged_error = ''
        self._flex_failures = 0
        self._flex_retry_at = 0.0
        if hasattr(self, '_jt9_markers'):
            self._jt9_markers.clear()
        _clear_decode_panel_on_source_start(self)
        if getattr(self.radio_client, 'own_pan', False):
            _reconcile_flex_pan_now(self)  # centre, rate and dial for the new pan
        return True
    except Exception as exc:
        failures = int(getattr(self, '_flex_failures', 0)) + 1
        self._flex_failures = failures
        delay = reconnect_delay_s(failures)
        self._flex_retry_at = time.monotonic() + delay
        self._flex_last_error = str(exc)[:180]
        reason = str(exc)
        # Every new reason is logged (after a radio restart the reason moves
        # from "no radio" to "no GUI client" to "no panadapters"); a repeated
        # one only for the first attempts and every 20th.
        if failures <= 3 or failures % 20 == 0 or reason != getattr(self, '_flex_logged_error', ''):
            self._flex_logged_error = reason
            logger.warning("Could not start the Flex connection (attempt %d): %s; "
                           "trying again in %.0f s", failures, exc, delay)
        if failures == 1:
            logger.debug("Flex start failure", exc_info=True)
        try:
            # Same client again next time (its wanted centre, rate and dial are
            # kept); stop() drops whatever this attempt got as far as making.
            self.radio_client.stop()
        except Exception:
            logger.debug('%s: ignored error', '_start_radio_source', exc_info=True)
        return False


def _check_radio_connection(self) -> bool:
    """False (and the source stopped, ready to reconnect) when the radio has
    closed WS Skim's connection, or when WS Skim's own panadapter has
    disappeared from the radio while TCP stayed up.  Call from the radio thread."""
    rc = self.radio_client
    if rc is None or not self._radio_started:
        return True
    if getattr(rc, 'connection_lost', False):
        logger.warning("The radio closed WS Skim's connection; reconnecting")
        self._flex_lost_at = time.monotonic()     # wsjtx/cat_watch.py checks WSJT-X's CAT after this
        self._flex_last_error = 'connection closed by the radio; reconnecting'
        _stop_radio_source(self)
        self._flex_failures = 0
        self._flex_retry_at = 0.0              # first attempt straight away
        return False
    if getattr(rc, 'pan_gone', False):
        now = time.monotonic()
        prev = getattr(self, '_flex_pan_gone_at', None)
        if prev is not None and now - prev <= PAN_GONE_BACKOFF_WINDOW_S:
            count = int(getattr(self, '_flex_pan_gone_count', 0)) + 1
        else:
            count = 1
        self._flex_pan_gone_count = count
        self._flex_pan_gone_at = now
        delay = pan_gone_delay_s(count)
        logger.warning(
            "WS Skim's panadapter disappeared on the radio; reconnecting in %.0f s",
            delay,
        )
        self._flex_lost_at = now               # wsjtx/cat_watch.py checks WSJT-X's CAT after this
        self._flex_last_error = "panadapter disappeared on the radio; reconnecting"
        _stop_radio_source(self)
        self._flex_failures = 0
        self._flex_retry_at = now + delay
        return False
    return True


def _stop_radio_source(self):
    if not self._radio_started:
        return
    try:
        self.radio_client.stop()
    except Exception:
        logger.debug('%s: ignored error', '_stop_radio_source', exc_info=True)
    self._radio_started = False


def _reconcile_flex_pan(self):
    """Owned Flex panadapter: keep its centre on the band and its rate right."""
    now = time.monotonic()
    if now - getattr(self, '_flex_pan_checked', 0.0) < 0.5:
        return
    _reconcile_flex_pan_now(self)


def _reconcile_flex_pan_now(self):
    self._flex_pan_checked = time.monotonic()
    try:
        from .. import flex_pan
        flex_pan.reconcile(self)
    except Exception as exc:
        print(f"[radio] owned-pan reconcile error: {exc}", flush=True)


def _restart_radio_client(self):
    """Re-create the Flex client after "makes its own panadapter" changed.

    Runs on the radio thread: stops the old client (an owned pan and its
    stream are removed) and builds a new one with the current setting.
    """
    self._flex_restart_pending = False
    if self.radio_client is None:
        return
    print("[radio] panadapter option changed; restarting the Flex connection", flush=True)
    _stop_radio_source(self)
    self.radio_client = None
    _connect_radio_client(self)
