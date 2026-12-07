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
"""USRP B210 receiver: connect, start and stop.
"""

from .. import rates
import logging
from .common import _clear_decode_panel_on_source_start, _fg_resize_for_plot_count, _set_dual_pol, _setup_wsjtx_audio_export, _teardown_wsjtx_audio_export

logger = logging.getLogger(__name__)


def _connect_usrp_client(self):
    """Instantiate USRPSource on first use (called from on_select_source_usrp)."""
    if getattr(self, 'usrp_client', None) is not None:
        self.usrp_client.center_freq_mhz = self.calling_freq_mhz
        return
    try:
        from ..usrp_source import USRPSource
        from ...gui.visualizer import _SETTINGS as _S
        try:
            _gain = float(_S.value('usrp_gain_db', 50.0))
        except (ValueError, TypeError):
            _gain = 50.0
        _ant  = str(_S.value('usrp_antenna',      'RX2'))
        _ant1 = str(_S.value('usrp_antenna_ch1', 'RX2'))
        try:
            _gain1 = float(_S.value('usrp_gain_db_ch1', _gain))
        except (ValueError, TypeError):
            _gain1 = _gain
        self.usrp_client = USRPSource(
            center_freq_mhz=self.calling_freq_mhz,
            target_rate=rates.BASE_RATE,
            gain_db=_gain,
            antenna=_ant,
            dual_channel=True,        # RX 1 always enabled for polarization diversity
        )
        self.usrp_client._gain_ch1    = _gain1
        self.usrp_client._antenna_ch1 = _ant1
        # Auto-restore MAP65 export: re-apply the persisted settings (enable / IP /
        # port / centres / level) and attach the exporter to the freshly-created
        # source.  The export window's own startup Apply runs before this source
        # exists, so without this the exporter would never attach on restart.
        # No-op if the export window isn't built yet (its deferred Apply attaches
        # then); idempotent if both run.
        if getattr(self, 'map65_exporter', None) is not None:
            try:
                from ...gui.map65_window import _on_map65_apply
                _on_map65_apply(self)
            except Exception as exc:
                logger.warning("[map65] auto-restore failed: %s", exc)
        logger.debug("[usrp] USRPSource created")
        _fg_resize_for_plot_count(self)
    except Exception as exc:
        logger.error("[usrp] USRPSource creation failed: %s", exc)
        self.usrp_client = None


def _start_usrp_source(self) -> bool:
    if getattr(self, '_usrp_started', False):
        return True
    if getattr(self, 'usrp_client', None) is None:
        return False
    try:
        _dual = getattr(self.usrp_client, 'dual_channel', False)
        _set_dual_pol(self, _dual)
        _setup_wsjtx_audio_export(self, _dual)
        self.usrp_client.start()
        self._usrp_started = True
        if hasattr(self, '_jt9_markers'):
            self._jt9_markers.clear()
        _clear_decode_panel_on_source_start(self)
        return True
    except Exception as exc:
        logger.error("[usrp] start error: %s", exc)
        import traceback; traceback.print_exc()
        if getattr(self, 'usrp_client', None) is not None:
            self.usrp_client._startup_active = False   # stop the startup watcher
        self.usrp_client = None   # prevent retry spam
        return False


def _stop_usrp_source(self):
    if not getattr(self, '_usrp_started', False):
        return
    try:
        self.usrp_client.stop()
    except Exception:
        logger.debug('%s: ignored error', '_stop_usrp_source', exc_info=True)
    _teardown_wsjtx_audio_export(self)
    self._usrp_started = False
