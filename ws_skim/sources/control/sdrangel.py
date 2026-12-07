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
"""SDRangel receiver: connect, start, stop and the SSB demod service.
"""

from .. import rates
import logging
from .common import _clear_decode_panel_on_source_start, _set_dual_pol

logger = logging.getLogger(__name__)


def _connect_sdrangel_client(self):
    """Instantiate SDRAngelSource(s) on first use (called from on_select_source_sdrangel).

    Reads connection settings from QSettings.  Always creates both H (device set N)
    and V (device set N+1) clients — MAP144 always uses SDRangel with a USRP B210
    which has two RX streams.  auto_configure_b210() creates the device sets if
    they don't yet exist.  V-channel UDP port is primary port - 1.
    """
    if getattr(self, 'sdrangel_client', None) is not None:
        self.sdrangel_client.calling_freq_mhz = self.calling_freq_mhz
        sc_v = getattr(self, 'sdrangel_client_v', None)
        if sc_v is not None:
            sc_v.calling_freq_mhz = self.calling_freq_mhz
        return
    try:
        from ..sdrangel_source import SDRAngelSource
        from ...gui.visualizer import _SETTINGS as _S
        _host = str(_S.value('sdrangel_host', 'localhost'))
        try:
            _rest_port = int(_S.value('sdrangel_rest_port', 8091))
        except (ValueError, TypeError):
            _rest_port = 8091
        try:
            _udp_port = int(_S.value('sdrangel_udp_port', 9999))
        except (ValueError, TypeError):
            _udp_port = 9999
        try:
            _dev_set = int(_S.value('sdrangel_device_set', 0))
        except (ValueError, TypeError):
            _dev_set = 0
        try:
            _lo_offset = float(_S.value('sdrangel_lo_offset_khz', 50.0))
        except (ValueError, TypeError):
            _lo_offset = 50.0
        try:
            _dev_rate = int(_S.value('sdrangel_dev_sample_rate', 192000))
        except (ValueError, TypeError):
            _dev_rate = 192000
        try:
            _gain = float(_S.value('sdrangel_gain_db', 40.0))
        except (ValueError, TypeError):
            _gain = 40.0
        try:
            _rx_scale_raw = float(_S.value('sdrangel_rx_scale', 0.0))
            _rx_scale = _rx_scale_raw if _rx_scale_raw > 0 else None
        except (ValueError, TypeError):
            _rx_scale = None
        _exe_path = str(_S.value('sdrangel_exe', '')).strip() or None

        # H channel (device set _dev_set, stream 0).
        self.sdrangel_client = SDRAngelSource(
            host             = _host,
            rest_port        = _rest_port,
            udp_port         = _udp_port,
            device_set       = _dev_set,
            calling_freq_mhz = self.calling_freq_mhz,
            lo_offset_khz    = _lo_offset,
            target_rate      = rates.BASE_RATE,
            exe_path         = _exe_path,
            dev_sample_rate  = _dev_rate,
            gain_db          = _gain,
            stream_index     = 0,
            rx_scale         = _rx_scale,
        )
        print("[sdrangel] SDRAngelSource (H/stream0) created", flush=True)

        # V channel (device set _dev_set+1, stream 1) — always created for B210.
        _udp_port_v = _udp_port - 1
        _dev_set_v  = _dev_set + 1
        self.sdrangel_client_v = SDRAngelSource(
            host             = _host,
            rest_port        = _rest_port,
            udp_port         = _udp_port_v,
            device_set       = _dev_set_v,
            calling_freq_mhz = self.calling_freq_mhz,
            lo_offset_khz    = _lo_offset,
            target_rate      = rates.BASE_RATE,
            exe_path         = _exe_path,
            dev_sample_rate  = _dev_rate,
            gain_db          = _gain,
            stream_index     = 1,
            rx_scale         = _rx_scale,
        )
        print(f"[sdrangel] SDRAngelSource (V/stream1) created: device_set={_dev_set_v}"
              f"  UDP port={_udp_port_v}", flush=True)

    except Exception as exc:
        print(f"[sdrangel] SDRAngelSource creation failed: {exc}", flush=True)
        self.sdrangel_client   = None
        self.sdrangel_client_v = None


def _start_sdrangel_source(self) -> bool:
    if getattr(self, '_sdrangel_started', False):
        return True
    if getattr(self, 'sdrangel_client', None) is None:
        return False
    try:
        sc_v  = getattr(self, 'sdrangel_client_v', None)
        is_dual = sc_v is not None
        _set_dual_pol(self, is_dual)
        self.sdrangel_client.start()
        if is_dual:
            try:
                sc_v.start()
            except Exception as exc:
                print(f"[sdrangel] V-channel start failed: {exc}", flush=True)
                self.sdrangel_client_v = None
                _set_dual_pol(self, False)
        self._sdrangel_started = True
        if hasattr(self, '_jt9_markers'):
            self._jt9_markers.clear()
        _clear_decode_panel_on_source_start(self)
        return True
    except Exception as exc:
        print(f"[sdrangel] start error: {exc}", flush=True)
        import traceback; traceback.print_exc()
        self.sdrangel_client = None
        return False


def _stop_sdrangel_source(self):
    if not getattr(self, '_sdrangel_started', False):
        return
    try:
        self.sdrangel_client.stop()
    except Exception:
        logger.debug('%s: ignored error', '_stop_sdrangel_source', exc_info=True)
    sc_v = getattr(self, 'sdrangel_client_v', None)
    if sc_v is not None:
        try:
            sc_v.stop()
        except Exception:
            logger.debug('%s: ignored error', '_stop_sdrangel_source', exc_info=True)
    self._sdrangel_started = False
    # Close the SDRangel process so hardware is released for other sources.
    sc = getattr(self, 'sdrangel_client', None)
    if sc is not None:
        from ..sdrangel_source import _terminate_sdrangel, _save_sdrangel_layout
        _terminate_sdrangel(sc.host, sc.rest_port)
        # SDRangel has now exited and flushed its Qt settings file.
        # Auto-save the layout so the next launch restores it.
        _save_sdrangel_layout()


def _sdrangel_ensure_ssb_service(self):
    """Find or create SSBDemod + virtual audio device for WSJT-X use.

    Creates a PipeWire/PulseAudio null sink named 'MAP144-WSJT-X' (and
    'MAP144-WSJT-X-V' for the V channel when dual-pol is active).
    Configures SSBDemod in each device set to output to the respective sink.
    Returns a dict with keys 'audio_h', 'audio_v' (or None if not created).
    """
    from ..sdrangel_source import create_virtual_audio_sink
    sc   = getattr(self, 'sdrangel_client',   None)
    sc_v = getattr(self, 'sdrangel_client_v', None)
    result = {'audio_h': None, 'audio_v': None}

    if sc is None:
        return result

    # H channel.
    name_h = 'MAP144-WSJT-X'
    dev_h  = create_virtual_audio_sink(name_h)
    if dev_h:
        ch_h = sc.ensure_ssb_receiver(audio_device=dev_h)
        result['audio_h'] = dev_h
        print(f"[sdrangel] SSB service H: sink='{dev_h}'  ch={ch_h}", flush=True)
    else:
        ch_h = sc.ensure_ssb_receiver()
        print(f"[sdrangel] SSB service H: ch={ch_h} (no virtual audio created)", flush=True)

    # V channel (dual-pol only).
    if sc_v is not None:
        name_v = 'MAP144-WSJT-X-V'
        dev_v  = create_virtual_audio_sink(name_v)
        if dev_v:
            ch_v = sc_v.ensure_ssb_receiver(audio_device=dev_v)
            result['audio_v'] = dev_v
            print(f"[sdrangel] SSB service V: sink='{dev_v}'  ch={ch_v}", flush=True)
        else:
            ch_v = sc_v.ensure_ssb_receiver()
            print(f"[sdrangel] SSB service V: ch={ch_v} (no virtual audio created)",
                  flush=True)

    return result
