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
"""UDP link to the operator's existing WSJT-X for same-band click-to-work.

Listens on the same multicast group WSJT-X already uses, ignores the
"WSJT-X - Skim" copy, and keeps Status and Decodes from every other
instance.  A click sends Configure (mode, submode, Rx DF) and, once that
WSJT-X itself decodes the station, echoes the decode as a Reply so the
TX period is opposite the station.  This module never keys the radio,
never enables TX, and never asks the operator's WSJT-X to close.
"""
from __future__ import annotations

import logging
import re
import socket
import struct
import sys
import threading
import time
from collections import deque

from . import wsjtx_udp as wu
from .skim_link import (ALIVE_S, FRESH_S, PENDING_S, _base, decode_sender, is_reply_target,
                        reply_rank, valid_grid)
from .skim_wsjtx import APP_ID as SKIM_APP_ID

log = logging.getLogger("ws_skim.wsjtx.operator_link")

_ADIF_CALL = re.compile(r"<call(?::\d+)?>\s*([^<\s]+)", re.I)


def call_from_adif(adif: str) -> str:
    """The DX call from a Logged ADIF body, or empty."""
    m = _ADIF_CALL.search(adif or "")
    return (m.group(1) if m else "").strip().upper()


# Ids this link must never drive (the dedicated Skim copy is a different path).
_SKIP_IDS = {SKIM_APP_ID}


class Instance:
    """One operator WSJT-X heard on the multicast group."""

    def __init__(self):
        self.addr = None
        self.last_seen = None
        self.status: dict = {}
        self.decodes: deque = deque(maxlen=400)


class OperatorLink:
    """Listens for the operator's WSJT-X copies and drives click-to-work."""

    def __init__(self, group: str = wu.DEFAULT_HOST, port: int = wu.DEFAULT_PORT,
                 clock=time.monotonic, sock=None):
        self.group = group
        self.port = int(port)
        self._clock = clock
        self._sock = sock
        self._own_sock = sock is None
        self._tx = sock
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread = None
        self.instances: dict[str, Instance] = {}
        self.preferred_id = ""
        self.pending: dict | None = None
        self.last_event = ""
        self.sent: list[bytes] = []
        #: Optional ``fn(kind, **kw)`` for status, logged QSOs and Halt Tx.
        self.on_event = None

    def open(self) -> None:
        if self._sock is not None:
            return
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT"):
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            except OSError:
                pass
        mcast = wu.is_multicast_ip(self.group)
        s.bind((self.group if mcast and sys.platform.startswith("linux") else "", self.port))
        if mcast:
            joined = 0
            idxs = [i for i, _n in socket.if_nameindex()] if hasattr(socket, "if_nameindex") else []
            for idx in idxs:
                try:
                    s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                                 struct.pack("4s4si", socket.inet_aton(self.group), b"\0" * 4, idx))
                    joined += 1
                except OSError:
                    pass
            if not joined:
                s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                             struct.pack("4s4s", socket.inet_aton(self.group), b"\0" * 4))
        s.settimeout(0.5)
        self._sock = s
        self._tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)

    def start(self) -> None:
        self.open()
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="skim-operator-link", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._own_sock:
            for so in (self._sock, self._tx):
                try:
                    if so is not None:
                        so.close()
                except OSError:
                    pass
            self._sock = None
            self._tx = None

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                data, addr = self._sock.recvfrom(65536)
            except socket.timeout:
                self.tick()
                continue
            except OSError:
                if self._stop.is_set():
                    return
                time.sleep(0.5)
                continue
            self.feed(data, addr)

    def _send(self, inst: Instance, data: bytes) -> bool:
        if inst.addr is None or self._tx is None:
            return False
        try:
            self._tx.sendto(data, inst.addr)
        except OSError as exc:
            log.warning("Could not send to the operator's WSJT-X: %s", exc)
            return False
        self.sent = (self.sent + [data])[-20:]
        return True

    def feed(self, data: bytes, addr) -> None:
        msg = wu.parse(data)
        if not msg:
            return
        mid = msg.get("id") or ""
        if mid in _SKIP_IDS or mid.startswith("SKIM-"):
            return
        now = self._clock()
        with self._lock:
            inst = self.instances.get(mid)
            if inst is None:
                inst = Instance()
                self.instances[mid] = inst
            inst.addr = (addr[0], int(addr[1]))
            inst.last_seen = now
            t = msg.get("type")
            if t == wu.MSG_STATUS:
                previous = inst.status
                inst.status = msg
                ev = self.on_event
                if ev:
                    ev("status", app_id=mid, status=msg, previous=previous)
            elif t == wu.MSG_CLOSE:
                inst.last_seen = None
                inst.status = {}
            elif t == wu.MSG_CLEAR:
                inst.decodes.clear()
            elif t == wu.MSG_DECODE:
                msg["_at"] = now
                inst.decodes.append(msg)
                self._try_pending()
            elif t == wu.MSG_QSO_LOGGED:
                ev = self.on_event
                if ev:
                    ev("logged", app_id=mid, call=str(msg.get("dx_call") or "").upper())
            elif t == wu.MSG_LOGGED_ADIF:
                ev = self.on_event
                if ev:
                    ev("logged", app_id=mid, call=call_from_adif(msg.get("adif") or ""))
            elif t == wu.MSG_HALT_TX:
                ev = self.on_event
                if ev:
                    ev("halt", app_id=mid)

    def _alive(self, inst: Instance) -> bool:
        return inst.last_seen is not None and self._clock() - inst.last_seen < ALIVE_S

    def heard(self) -> list[str]:
        """Ids of WSJT-X copies that have sent a message recently."""
        with self._lock:
            return [i for i, inst in self.instances.items() if self._alive(inst)]

    def pick(self, band: str, preferred_id: str | None = None) -> str | None:
        """Choose a live instance on ``band``.  ``preferred_id`` wins if it qualifies."""
        want = (preferred_id or self.preferred_id or "").strip()
        with self._lock:
            live = [(i, inst) for i, inst in self.instances.items() if self._alive(inst)]
        if not live:
            return None

        def on_band(inst: Instance) -> bool:
            dial = inst.status.get("dial_frequency")
            return bool(dial) and wu.band_label(int(dial)) == band

        if want:
            for i, inst in live:
                if i == want and (not band or on_band(inst) or not inst.status):
                    return i
        if band:
            for i, inst in live:
                if on_band(inst):
                    return i
        if len(live) == 1:
            return live[0][0]
        return None

    def instance(self, app_id: str) -> Instance | None:
        with self._lock:
            inst = self.instances.get(app_id)
            if inst is not None and self._alive(inst):
                return inst
        return None

    def busy_reason(self, inst: Instance) -> str:
        """Why a click must not retune, or an empty string if it may."""
        st = inst.status or {}
        if st.get("transmitting"):
            return "WSJT-X is transmitting. Wait until that transmission ends, then click again."
        if st.get("tx_enabled"):
            return "Enable Tx is on in WSJT-X. Turn it off before clicking a station."
        return ""

    def work(self, app_id: str, call: str, mode: str | None = None,
             df_hz: int | None = None, submode: str | None = None,
             tr_period: int | None = None, grid: str | None = None) -> str:
        """Ask one operator WSJT-X to work ``call``; returns what happens next.

        The call (and grid, when known) goes into DX Call / DX Grid at once and
        WSJT-X generates its standard messages; Enable Tx is never touched.  The
        Reply that selects the station waits for a CQ or QRZ decode of it."""
        call = (call or "").strip().upper()
        if not call:
            return "No call sign."
        with self._lock:
            inst = self.instances.get(app_id)
            if inst is None or not self._alive(inst):
                return ("WS Skim could not hear that WSJT-X.  Open View → "
                        "Transceiver and WSJT-X and check that it is running.")
            busy = self.busy_reason(inst)
            if busy:
                return busy
            cur_mode = (inst.status.get("mode") or "").upper()
            cur_sub = (inst.status.get("sub_mode") or inst.status.get("submode") or "").upper()
            want = (mode or "").upper()
            want_sub = (submode or "").upper()
            need_mode = bool(want and cur_mode and want != cur_mode)
            need_sub = bool(want_sub and want_sub != cur_sub)
            dx_grid = valid_grid(grid)
            sent = self._send(inst, wu.build_configure(
                app_id, mode=want if need_mode else None,
                submode=want_sub if need_sub else None,
                tr_period=int(tr_period) if tr_period and need_mode else None,
                rx_df=int(df_hz) if df_hz else None,
                dx_call=call, dx_grid=dx_grid, generate_messages=True,
            ))
            log.info("Click-to-work %s: sent Configure to %s (DX Call %s, DX Grid %s, mode %s, "
                     "Rx DF %s Hz, generate messages; Tx not touched)%s",
                     call, app_id, call, dx_grid or "unchanged",
                     want if need_mode else "unchanged", df_hz if df_hz else "unchanged",
                     "" if sent else " - NOT SENT")
            self.pending = {"id": app_id, "call": call, "mode": want,
                            "until": self._clock() + PENDING_S, "ignored": set()}
            if self._try_pending():
                return self.last_event
            self.last_event = f"DX Call set to {call}; selecting it when WSJT-X hears its CQ."
            log.info("Click-to-work %s: waiting for %s to decode a CQ from it (up to %d s)",
                     call, app_id, int(PENDING_S))
            return self.last_event

    def cancel(self) -> None:
        with self._lock:
            self.pending = None

    def tick(self) -> None:
        with self._lock:
            p = self.pending
            if p and self._clock() > p["until"]:
                self.last_event = (f"WSJT-X did not decode a CQ from {p['call']}; stopped waiting. "
                                   f"DX Call is still {p['call']}.")
                log.info("Click-to-work %s: no CQ decoded within %d s; gave up (DX Call left set)",
                         p["call"], int(PENDING_S))
                self.pending = None

    def _try_pending(self) -> bool:
        p = self.pending
        if not p:
            return False
        now = self._clock()
        if now > p["until"]:
            self.pending = None
            return False
        inst = self.instances.get(p["id"])
        if inst is None:
            return False
        best = None
        ignored = p.setdefault("ignored", set())
        for d in reversed(inst.decodes):
            if now - d.get("_at", now) > FRESH_S:
                break
            msg = d.get("message", "")
            if _base(decode_sender(msg)) != _base(p["call"]):
                continue
            if not is_reply_target(msg):
                # WSJT-X ignores a Reply to anything but a CQ / QRZ: keep waiting.
                if msg not in ignored:
                    ignored.add(msg)
                    log.info("Click-to-work %s: %s decoded %r, which is not a CQ; "
                             "still waiting for its CQ", p["call"], p["id"], msg)
                continue
            rank = reply_rank(msg)
            if best is None or rank > best[0]:
                best = (rank, d)
        if best is None:
            return False
        d = best[1]
        if self._send(inst, wu.build_reply(d, p["id"])):
            self.pending = None
            self.last_event = (f"DX Call set to {p['call']}; WSJT-X has selected it. "
                               "Enable Tx when you are ready.")
            log.info("Click-to-work %s: sent Reply to %s for its decode %r",
                     p["call"], p["id"], d.get("message", ""))
            return True
        return False

    def status_text(self, band: str = "", preferred_id: str = "") -> str:
        mid = self.pick(band, preferred_id)
        if mid is None:
            return "WSJT-X: not heard yet"
        with self._lock:
            inst = self.instances.get(mid)
            st = (inst.status or {}) if inst is not None else {}
        if st.get("transmitting"):
            return f"{mid}: transmitting to {st.get('dx_call') or '…'}"
        if self.pending and self.pending.get("id") == mid:
            return f"{mid}: waiting to decode {self.pending['call']}"
        if st.get("tx_enabled") and st.get("dx_call"):
            return f"{mid}: working {st.get('dx_call')}"
        mode = st.get("mode") or "?"
        return f"{mid}: listening ({mode})"
