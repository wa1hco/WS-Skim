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
"""Airspy HF+ receiver: connect, start and stop.
"""

from .. import rates
import logging
from .common import _clear_decode_panel_on_source_start, _set_dual_pol

logger = logging.getLogger(__name__)


def _connect_airspy_client(self):
    """Instantiate AirspyHFSource on first use (called from on_select_source_airspy)."""
    if getattr(self, 'airspy_client', None) is not None:
        self.airspy_client.center_freq_mhz = self.calling_freq_mhz
        return
    try:
        from ..airspy_source import AirspyHFSource
        self.airspy_client = AirspyHFSource(
            center_freq_mhz=self.calling_freq_mhz,
            target_rate=rates.BASE_RATE,
        )
        print("[airspy] AirspyHFSource created", flush=True)
    except Exception as exc:
        print(f"[airspy] AirspyHFSource creation failed: {exc}", flush=True)
        self.airspy_client = None


def _start_airspy_source(self) -> bool:
    if getattr(self, '_airspy_started', False):
        return True
    if getattr(self, 'airspy_client', None) is None:
        return False
    try:
        _set_dual_pol(self, False)
        self.airspy_client.start()
        self._airspy_started = True
        if hasattr(self, '_jt9_markers'):
            self._jt9_markers.clear()
        _clear_decode_panel_on_source_start(self)
        return True
    except Exception as exc:
        print(f"[airspy] start error: {exc}", flush=True)
        import traceback; traceback.print_exc()
        return False


def _stop_airspy_source(self):
    if not getattr(self, '_airspy_started', False):
        return
    try:
        self.airspy_client.stop()
    except Exception:
        logger.debug('%s: ignored error', '_stop_airspy_source', exc_info=True)
    self._airspy_started = False
