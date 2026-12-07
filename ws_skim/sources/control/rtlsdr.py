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
"""RTL-SDR receiver: connect, start and stop.
"""

from .. import rates
import logging
from .common import _clear_decode_panel_on_source_start, _set_dual_pol

logger = logging.getLogger(__name__)


def _connect_rtlsdr_client(self):
    """Instantiate NesdrSmartSource on first use (called from on_select_source_rtlsdr)."""
    if getattr(self, 'rtlsdr_client', None) is not None:
        self.rtlsdr_client.center_freq_mhz = self.calling_freq_mhz
        return
    try:
        from ..rtlsdr_source import NesdrSmartSource
        self.rtlsdr_client = NesdrSmartSource(
            center_freq_mhz=self.calling_freq_mhz,
            target_rate=rates.BASE_RATE,
        )
        print("[rtlsdr] NesdrSmartSource created", flush=True)
    except Exception as exc:
        print(f"[rtlsdr] NesdrSmartSource creation failed: {exc}", flush=True)
        self.rtlsdr_client = None


def _start_rtlsdr_source(self) -> bool:
    if getattr(self, '_rtlsdr_started', False):
        return True
    if getattr(self, 'rtlsdr_client', None) is None:
        return False
    try:
        _set_dual_pol(self, False)
        self.rtlsdr_client.start()
        self._rtlsdr_started = True
        if hasattr(self, '_jt9_markers'):
            self._jt9_markers.clear()
        _clear_decode_panel_on_source_start(self)
        return True
    except Exception as exc:
        print(f"[rtlsdr] start error: {exc}", flush=True)
        import traceback; traceback.print_exc()
        self.rtlsdr_client = None   # prevent retry spam — user must re-select source
        return False


def _stop_rtlsdr_source(self):
    if not getattr(self, '_rtlsdr_started', False):
        return
    try:
        self.rtlsdr_client.stop()
    except Exception:
        logger.debug('%s: ignored error', '_stop_rtlsdr_source', exc_info=True)
    self._rtlsdr_started = False
