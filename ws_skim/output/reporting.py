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
"""Reporting: outbound WSJT-X UDP publishing of decoded spots to WS Hub.

WSJT-X UDP (224.0.0.73:2237 by default, the WS Hub multicast group)
    One emulated WSJT-X instance per active region (source, band, mode,
    dial), each with its own id named by the dial's kHz within the band
    (``SKIM-FLEX-40m-FT8-74`` for 7074 kHz), Heartbeat (type 0, every
    15 s), Status (type 1, on change and with each heartbeat), and Decode
    (type 2) whose mode field is the WSJT-X character and whose
    delta_frequency is the audio offset from that instance's dial.  A
    region is announced only when it decodes something, and closed
    (Clear + Close) after ``IDLE_PERIODS`` periods with no decodes, on a
    band change, and on shutdown.  The wire
    format follows NetworkMessage.hpp from the WSJT-X source.  WS Hub
    ingests these datagrams the same way it ingests a real WSJT-X
    instance.

    Publishing is strictly outbound: WS Skim is receive-only and never
    listens for or controls WSJT-X.  External spot reporting (PSKReporter,
    DX cluster) belongs to WS Hub.

Usage
    reporter = Reporter()
    reporter.start()                       # opens UDP socket, starts threads
    reporter.report_decode(decode_dict)    # from displays.py decode drain
    reporter.stop()                        # close instances and UDP socket
"""

import queue
import socket
import threading
import time


# ── Constants ────────────────────────────────────────────────────────────────

from ..wsjtx.wsjtx_udp import (  # noqa: E402
    HEARTBEAT_INTERVAL_S,
    DEFAULT_HOST as WSJTX_DEFAULT_HOST,
    DEFAULT_PORT as WSJTX_DEFAULT_PORT,
    MULTICAST_TTL,
    build_heartbeat, build_status, build_decode, build_clear, build_close,
    instance_id, rf_dial_audio, mode_name, in_passband, is_multicast_ip, source_tag,
)
import logging

log = logging.getLogger(__name__)

#: An emulated instance with no decode for this many T/R periods of its
#: mode is closed: 2 min of FT8, 1 min of FT4, 8 min of Q65 / JT65 / JT4 (their
#: periods run to 60 s).  MSK144 has no periods; it gets the FT8 2 min.
IDLE_PERIODS            = 8
IDLE_PERIOD_S           = {"FT8": 15.0, "FT4": 7.5, "Q65": 60.0, "JT65": 60.0, "JT4": 60.0}
IDLE_DEFAULT_PERIOD_S   = 15.0


def idle_limit_s(mode: str | None) -> float:
    """Seconds without a decode before ``mode``'s instance is closed."""
    return IDLE_PERIODS * IDLE_PERIOD_S.get(mode_name(mode), IDLE_DEFAULT_PERIOD_S)




# ── Reporter class ────────────────────────────────────────────────────────────

class Reporter:
    """Publishes decodes as outbound WSJT-X UDP (Heartbeat, Status, Decode) for WS Hub.

    Instantiate once, call start(), feed report_decode() from the GUI
    decode-drain loop, call stop() on shutdown.
    """

    def __init__(self):
        # Settings — populated by apply_settings() from the UI
        self.my_call   = ''
        self.my_grid   = ''

        self.wsjtx_enabled = False
        self.wsjtx_host    = WSJTX_DEFAULT_HOST
        self.wsjtx_port    = WSJTX_DEFAULT_PORT

        self.dial_freq_hz        = 0    # updated by report_freq()

        # Emulated WSJT-X instances: id -> {dial_hz, mode, rx_df, last_decode}
        # One per active region (source, band, mode, dial): added on its
        # first decode, closed when idle.  Guarded by _udp_lock.
        self._udp_lock   = threading.Lock()
        self._instances: dict[str, dict] = {}
        self.source      = ''
        self.center_hz   = 0
        self.bandwidth_hz = 0

        # Runtime state
        self._sock       = None
        self._running    = False
        self._decode_q   = queue.SimpleQueue()
        # Stats (read by the UI)
        self.stat_udp_sent      = 0
        self.stat_last_error    = ''

        self._hb_thread   = None
        self._work_thread = None

    # ── Public API ────────────────────────────────────────────────────────────

    def apply_settings(self, my_call: str, my_grid: str,
                       wsjtx_enabled: bool, wsjtx_host: str, wsjtx_port: int):
        self.my_call   = my_call.strip().upper()
        self.my_grid   = my_grid.strip().upper()
        self.wsjtx_enabled = wsjtx_enabled
        self.wsjtx_host    = wsjtx_host.strip()
        self.wsjtx_port    = int(wsjtx_port)

        self._open_udp_socket(reopen=True)
        self._send_all_heartbeats()
        self._send_all_status()

    def start(self):
        if self._running:
            return
        self._running = True
        self._open_udp_socket()

        self._hb_thread = threading.Thread(target=self._heartbeat_loop,
                                           daemon=True, name='reporter-hb')
        self._hb_thread.start()
        # Instances appear only with their first decode; this re-announces
        # any kept from before a restart of the reporter.
        self._send_all_heartbeats()
        self._send_all_status()

        self._work_thread = threading.Thread(target=self._work_loop,
                                             daemon=True, name='reporter-work')
        self._work_thread.start()

    def stop(self):
        self._running = False
        # Unblock work thread
        self._decode_q.put(None)
        if self._work_thread:
            self._work_thread.join(timeout=3.0)
        # WSJT-X sends Clear then Close immediately before a graceful exit.
        self._send_shutdown()
        if self._sock:
            try:
                self._sock.close()
            except Exception:
                log.debug('%s: ignored error', 'stop', exc_info=True)
            self._sock = None

    def report_decode(self, decode: dict):
        """Called from the GUI decode-drain loop for every successful decode."""
        self._decode_q.put(decode)

    def report_freq(self, freq_hz: int):
        """Record the IQ centre.  Does not emit Status for that frequency:
        Status dials are the region (section / calling) dials, not the
        panadaptor centre.  Closes instances that left the passband.
        """
        self.center_hz = int(freq_hz)
        self.dial_freq_hz = int(freq_hz)
        self._refresh_passband_instances()

    def set_context(self, source: str | None = None,
                    center_hz: int | None = None,
                    bandwidth_hz: int | None = None):
        """Tell the reporter which radio and passband are live.

        Called from the display loop.  Nothing is announced here: a
        region becomes a WSJT-X instance with its first decode.  Instances
        whose dial left the passband (a band change) or that belong to an
        earlier source are closed.
        """
        changed = False
        if source is not None and source != self.source:
            self.source = str(source)
            changed = True
        if center_hz is not None and int(center_hz) != self.center_hz:
            self.center_hz = int(center_hz)
            self.dial_freq_hz = int(center_hz)
            changed = True
        if bandwidth_hz is not None and int(bandwidth_hz) != self.bandwidth_hz:
            self.bandwidth_hz = int(bandwidth_hz)
            changed = True
        if changed:
            self._refresh_passband_instances()

    def set_receiver_context(self, source: str, center_hz: int | None,
                             bandwidth_hz: int | None) -> None:
        """A second receiver's passband (RSPduo tuner 2), next to the main one.

        Its decodes carry ``source`` (e.g. ``"second receiver"``) and become
        their own WSJT-X instances (``SKIM-RSP2-…``).  ``center_hz=None``
        drops the receiver and closes its instances.
        """
        extra = getattr(self, "_extra_rx", None)
        if extra is None:
            extra = self._extra_rx = {}
        tag = source_tag(source)
        if center_hz is None or not bandwidth_hz:
            if extra.pop(tag, None) is None:
                return
        else:
            want = (int(center_hz), int(bandwidth_hz))
            if extra.get(tag) == want:
                return
            extra[tag] = want
        self._refresh_passband_instances()

    def instance_ids(self) -> list[str]:
        """Live emulated WSJT-X ids, for the read-only GUI list."""
        with self._udp_lock:
            return list(self._instances)

    # ── Internal threads ──────────────────────────────────────────────────────

    def _open_udp_socket(self, reopen: bool = False):
        """Create (or recreate) the datagram socket.  Multicast destinations
        get TTL=1 (LAN) and loopback enabled so a WS Hub on this PC hears us.
        """
        if self._sock is not None and not reopen:
            return
        if reopen and self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                log.debug('%s: ignored error', '_open_udp_socket', exc_info=True)
            self._sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if is_multicast_ip(self.wsjtx_host):
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL,
                                MULTICAST_TTL)
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
            self._sock = sock
        except OSError as e:
            self.stat_last_error = f"UDP socket: {e}"

    def _udp_send(self, pkt: bytes):
        if not (self.wsjtx_enabled and self.my_call and self._sock):
            return
        try:
            self._sock.sendto(pkt, (self.wsjtx_host, self.wsjtx_port))
            self.stat_udp_sent += 1
        except OSError as e:
            self.stat_last_error = f"UDP send: {e}"

    def _register_instance(self, mid: str, dial_hz: int, mode: str,
                           rx_df: int = 1500,
                           now: float | None = None,
                           sub_mode: str = "",
                           tr_period: int | None = None) -> tuple[bool, bool]:
        """Add or update an instance that just decoded.

        Returns ``(new, changed)``: ``new`` when the id was not live (send
        a Heartbeat first), ``changed`` when its Status fields changed.
        """
        mode_n = mode_name(mode)
        t = time.time() if now is None else float(now)
        with self._udp_lock:
            prev = self._instances.get(mid)
            rec = {"dial_hz": int(dial_hz), "mode": mode_n, "rx_df": int(rx_df),
                   "last_decode": t, "sub_mode": sub_mode, "tr_period": tr_period}
            self._instances[mid] = rec
        if prev is None:
            return True, True
        changed = any(prev.get(k) != rec[k] for k in
                      ("dial_hz", "mode", "rx_df", "sub_mode", "tr_period"))
        return False, changed

    def _retire_instances(self, ids: list[str]):
        """Send Clear+Close and drop instances that went idle, left the
        passband, or belonged to a previous source."""
        for mid in ids:
            self._udp_send(build_clear(id=mid))
            self._udp_send(build_close(id=mid))
            with self._udp_lock:
                self._instances.pop(mid, None)

    def _retire_idle(self, now: float | None = None) -> list[str]:
        """Close instances with no decode for ``idle_limit_s`` of their mode."""
        t = time.time() if now is None else float(now)
        with self._udp_lock:
            idle = [mid for mid, rec in self._instances.items()
                    if t - rec.get("last_decode", t) >= idle_limit_s(rec.get("mode"))]
        if idle:
            self._retire_instances(idle)
        return idle

    def _refresh_passband_instances(self):
        """Close instances that no longer belong to the live radio.

        Instances whose dial has left the passband (a band change) or
        whose id does not match the current source are closed so WS Hub
        does not keep a stale 2m instance after a QSY to 6m.  Dials with
        no decodes are not announced: a region appears with its first
        decode (:meth:`_handle_decode`).
        """
        if not (self.center_hz and self.bandwidth_hz):
            return
        live = [(f"SKIM-{source_tag(self.source)}-", self.center_hz, self.bandwidth_hz)]
        for tag, (c_hz, bw_hz) in dict(getattr(self, "_extra_rx", {})).items():
            live.append((f"SKIM-{tag}-", c_hz, bw_hz))

        def _keep(mid, rec):
            return any(mid.startswith(prefix) and in_passband(rec["dial_hz"], c, bw)
                       for prefix, c, bw in live)

        with self._udp_lock:
            stale = [mid for mid, rec in self._instances.items() if not _keep(mid, rec)]
        if stale:
            self._retire_instances(stale)

    def _send_heartbeat(self, mid: str):
        self._udp_send(build_heartbeat(id=mid))

    def _send_status(self, mid: str, *, decoding: bool = False):
        with self._udp_lock:
            rec = self._instances.get(mid)
        if not rec:
            return
        pkt = build_status(rec["dial_hz"], self.my_call, self.my_grid,
                           mode=rec["mode"], id=mid, decoding=decoding,
                           rx_df=rec.get("rx_df", 1500),
                           tx_df=rec.get("rx_df", 1500),
                           sub_mode=rec.get("sub_mode") or "",
                           tr_period=rec.get("tr_period"))
        self._udp_send(pkt)

    def _send_all_heartbeats(self):
        with self._udp_lock:
            ids = list(self._instances)
        for mid in ids:
            self._send_heartbeat(mid)

    def _send_all_status(self, *, decoding: bool = False):
        with self._udp_lock:
            ids = list(self._instances)
        for mid in ids:
            self._send_status(mid, decoding=decoding)

    def _send_shutdown(self):
        with self._udp_lock:
            ids = list(self._instances)
        # Leave UDP enabled long enough to emit Clear + Close.
        for mid in ids:
            self._udp_send(build_clear(id=mid))
            self._udp_send(build_close(id=mid))

    def _heartbeat_loop(self):
        while self._running:
            self._retire_idle()
            self._send_all_heartbeats()
            self._send_all_status(decoding=False)
            for _ in range(HEARTBEAT_INTERVAL_S * 10):
                if not self._running:
                    return
                time.sleep(0.1)

    def _work_loop(self):
        while self._running:
            self._retire_idle()
            try:
                decode = self._decode_q.get(timeout=5.0)
            except queue.Empty:
                continue
            if decode is None:
                break

            self._handle_decode(decode)

    def _handle_decode(self, decode: dict):
        radio_khz = float(decode.get('radio_khz', 0.0))
        freq_hz   = int(round(radio_khz * 1000))
        mode = mode_name(decode.get("mode") or "MSK144")

        # ── WSJT-X UDP ────────────────────────────────────────────────────────
        # One instance per active region (source, band, mode, dial).  Status
        # dial is the section / calling frequency; Decode delta_frequency is
        # RF − dial.  A region's first decode announces it (Heartbeat first,
        # as WSJT-X does on start-up).
        src = decode.get("source") or self.source
        # A second receiver's decode still in the queue after that receiver
        # stopped must not re-open its (already closed) WSJT-X instance.
        live_rx = (src == self.source
                   or source_tag(src) in (getattr(self, "_extra_rx", None) or {}))
        if self.wsjtx_enabled and self.my_call and self._sock and live_rx:
            rf_hz, dial_hz, audio_hz = rf_dial_audio(decode, freq_hz or self.center_hz)
            mid = instance_id(src, dial_hz, mode)
            rx_df = int(round(audio_hz or 1500))
            new, _changed = self._register_instance(
                mid, dial_hz, mode, rx_df=rx_df,
                sub_mode=str(decode.get("sub_mode") or ""),
                tr_period=decode.get("tr_period"))
            if new:
                self._send_heartbeat(mid)
            self._send_status(mid, decoding=True)
            payload = dict(decode)
            payload.setdefault("mode", mode)
            self._udp_send(build_decode(payload, self.my_call, dial_hz, id=mid))
            self._send_status(mid, decoding=False)
