# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""Click-to-work: WS Skim talks to "WSJT-X for WS Skim" over WSJT-X UDP.

WS Skim joins the multicast group that WSJT-X sends to and keeps the
latest Status and recent Decodes from the instance whose id is
``WSJT-X - Skim``.  Double-clicking a station in the roster calls
:meth:`SkimLink.work`:

1. the caller has already tuned WS Skim's slice to the station's dial
   (WSJT-X follows the slice through nCAT);
2. if WSJT-X is in another mode, a Configure message switches it;
3. as soon as WSJT-X itself decodes that station (usually the next
   period), WS Skim echoes that decode back as a Reply.  That is exactly
   what a double-click in WSJT-X's Band Activity does; WSJT-X refuses a
   Reply that does not match one of its own decodes.

WS Skim never keys the radio.  WSJT-X transmits only as its own Enable Tx
and its own settings allow.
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
from ..needed.message import interpret
from .skim_wsjtx import APP_ID

log = logging.getLogger("ws_skim.wsjtx.skim_link")

#: How long a double-click keeps waiting for WSJT-X to decode the station.
PENDING_S = 150.0
#: How recent a WSJT-X decode may be to answer right away.
FRESH_S = 30.0
#: WSJT-X counts as running while its heartbeats/status keep coming.
ALIVE_S = 40.0


def _base(call: str | None) -> str:
    return (call or "").strip().upper().split("/")[0]


def decode_sender(message: str) -> str:
    """The station that sent ``message`` (CQ caller or second call)."""
    _cq, dx, _to, _grid, _tail = interpret(message or "")
    return (dx or "").upper()


def is_reply_target(message: str) -> bool:
    """True for a CQ or QRZ message.

    WSJT-X accepts a Reply for ANY of its own decodes and selects the station
    (DX Call, Tx period, Tx message), but only treats a CQ / QRZ (or a "73")
    as a call to answer and turns Enable Tx on for it (``replyToCQ`` in
    mainwindow.cpp sets its double-clicked flag only for those).  A station
    that never sends CQ, such as a DX operator answering a pile-up, can
    therefore still be selected, but Enable Tx stays off.
    """
    toks = (message or "").split()
    return bool(toks) and toks[0].upper() in ("CQ", "QRZ")


def valid_grid(grid: str | None) -> str | None:
    """A 4- or 6-character Maidenhead locator, or None (RR73 is a sign-off)."""
    g = (grid or "").strip().upper()
    if g == "RR73" or not re.fullmatch(r"[A-R]{2}[0-9]{2}(?:[A-X]{2})?", g):
        return None
    return g


def reply_rank(message: str) -> int:
    """Higher is better to answer: 3 for a CQ / QRZ, 2 for a 73 / RR73 (WSJT-X
    turns Enable Tx on for both), 1 for anything else (it only selects the station)."""
    is_cq, _dx, to, _grid, tail = interpret(message or "")
    toks = {t.upper() for t in (tail or "").split()}
    if is_cq or (to or "").upper() == "QRZ":
        return 3
    if toks & {"73", "RR73"}:
        return 2
    return 1


def grid_from_decodes(decodes, call: str) -> str | None:
    """The newest grid ``call`` itself sent in any of WSJT-X's decodes (a CQ or
    its first call to someone), or None."""
    want = _base(call)
    for d in reversed(list(decodes)):
        msg = d.get("message", "")
        if _base(decode_sender(msg)) != want:
            continue
        g = valid_grid(interpret(msg)[3])
        if g:
            return g
    return None


def pick_reply_decode(decodes, call: str, now: float, fresh_s: float):
    """``(rank, decode)`` of the best recent decode sent BY ``call``, or None.

    Any message from the station will do (WSJT-X selects it); a CQ / QRZ
    ranks above a 73 / RR73, which ranks above a report to someone else.
    Among equals the newest wins.
    """
    best = None
    for d in reversed(list(decodes)):
        if now - d.get("_at", now) > fresh_s:
            break
        msg = d.get("message", "")
        if _base(decode_sender(msg)) != _base(call):
            continue
        rank = reply_rank(msg)
        if best is None or rank > best[0]:
            best = (rank, d)
    return best


def reply_note(call: str, message: str, own_pan: bool = False) -> str:
    """What to tell the operator after a Reply for ``message`` from ``call``."""
    if reply_rank(message) >= 2:
        if own_pan:
            return f"DX Call set to {call}; WSJT-X for WS Skim is calling {call}."
        return f"DX Call set to {call}; WSJT-X has selected it. Enable Tx when you are ready."
    _is_cq, _dx, to, _grid, _tail = interpret(message or "")
    heard = f" answering {to}" if to and to.upper() not in ("CQ", "QRZ", "DE") else ""
    return (f"DX Call set to {call}; WSJT-X has selected it from a message{heard}. "
            f"{call} has not sent CQ, so WSJT-X does not turn Enable Tx on. "
            "Turn it on when you are ready.")


class SkimLink:
    """Listens to WSJT-X for WS Skim and drives click-to-work."""

    def __init__(self, group: str = wu.DEFAULT_HOST, port: int = wu.DEFAULT_PORT,
                 app_id: str = APP_ID, clock=time.monotonic, sock=None):
        self.group = group
        self.port = int(port)
        self.app_id = app_id
        self._clock = clock
        self._sock = sock
        self._own_sock = sock is None
        self._tx = sock               # replies go out from an unbound socket
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread = None
        self.addr = None             # (ip, port) WSJT-X sends from
        self.last_seen = None
        self.status: dict = {}
        self.decodes: deque = deque(maxlen=400)
        self.pending: dict | None = None
        self.last_event = ""
        self.sent: list[bytes] = []  # for tests / diagnostics (last few)
        #: Set when WS Skim has just started WSJT-X for WS Skim: the first
        #: message from it is answered with Halt Tx (Enable Tx off), then any
        #: queued click-to-work request is sent.
        self.halt_next = False
        self.queued: tuple | None = None
        #: Optional ``fn(kind, **kw)``: "dial" (WSJT-X's dial changed),
        #: "up" (WSJT-X for WS Skim appeared or came back) and
        #: "logged" (a QSO was logged in WSJT-X for WS Skim).
        self.on_event = None
        self._last_dial = None

    # ── socket ──────────────────────────────────────────────────────────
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
        # Bind to the group address itself so only multicast arrives here:
        # bound to "" this socket would share (steal) unicast datagrams other
        # programs on this port receive, e.g. WS Hub on 127.0.0.1:2237.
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
        self._thread = threading.Thread(target=self._run, name="skim-wsjtx-link", daemon=True)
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

    def _send(self, data: bytes) -> bool:
        if self.addr is None or self._tx is None:
            return False
        try:
            self._tx.sendto(data, self.addr)
        except OSError as exc:
            log.warning("Could not send to WSJT-X for WS Skim: %s", exc)
            return False
        self.sent = (self.sent + [data])[-20:]
        return True

    # ── incoming ────────────────────────────────────────────────────────
    def feed(self, data: bytes, addr) -> None:
        msg = wu.parse(data)
        if not msg or msg.get("id") != self.app_id:
            return
        now = self._clock()
        with self._lock:
            was_down = not self.alive
            self.addr = (addr[0], int(addr[1]))
            self.last_seen = now
            t = msg.get("type")
            if was_down and t != wu.MSG_CLOSE:
                self._event("up")
            if t != wu.MSG_CLOSE and self.halt_next:
                if self._send(wu.build_halt_tx(self.app_id, auto_only=True)):
                    self.halt_next = False
                    log.info("WSJT-X for WS Skim is up; Enable Tx turned off")
            if t != wu.MSG_CLOSE and self.queued and not self.halt_next:
                q, self.queued = self.queued, None
                log.info("Click-to-work %s: WSJT-X for WS Skim is up; %s", q[0].upper(), self.work(*q))
            if t == wu.MSG_STATUS:
                self.status = msg
                dial = msg.get("dial_frequency")
                if dial and dial != self._last_dial:
                    self._last_dial = dial
                    self._event("dial", dial_hz=int(dial), mode=msg.get("mode") or "")
            elif t == wu.MSG_CLOSE:
                self.last_seen = None
                self.status = {}
            elif t == wu.MSG_CLEAR:
                self.decodes.clear()
            elif t == wu.MSG_DECODE:
                msg["_at"] = now
                self.decodes.append(msg)
                self._try_pending()
            elif t == wu.MSG_QSO_LOGGED:     # (the ADIF copy of the same QSO is ignored)
                call = str(msg.get("dx_call") or "").upper()
                self._event("logged", call=call)

    def _event(self, kind: str, **kw) -> None:
        ev = self.on_event
        if ev is None:
            return
        try:
            ev(kind, **kw)
        except Exception:
            log.exception("WSJT-X for WS Skim event %s failed", kind)

    def set_mode(self, mode: str) -> str:
        """Put WSJT-X for WS Skim back in ``mode`` (FT8/FT4) with a Configure that
        changes nothing else.  Not while it is transmitting or Enable Tx is on."""
        mode = (mode or "").upper()
        with self._lock:
            cur = (self.status.get("mode") or "").upper()
            if not self.alive or mode not in ("FT8", "FT4") or not cur or cur == mode:
                return ""
            busy = self.busy_reason()
            if busy:
                log.info("WSJT-X for WS Skim stays in %s (not changed to %s): %s", cur, mode, busy)
                return ""
            sent = self._send(wu.build_configure(self.app_id, mode=mode))
            log.info("WSJT-X for WS Skim: mode %s -> %s after the contact%s", cur, mode,
                     "" if sent else " - NOT SENT, no address yet")
            return mode if sent else ""

    @property
    def alive(self) -> bool:
        with self._lock:
            return self.last_seen is not None and self._clock() - self.last_seen < ALIVE_S

    # ── click-to-work ───────────────────────────────────────────────────
    def busy_reason(self) -> str:
        """Why a double-click must not touch WSJT-X for WS Skim now, or ""."""
        with self._lock:
            if not self.alive:
                return ""
            st = self.status or {}
            if st.get("transmitting"):
                return ("WSJT-X for WS Skim is transmitting. Wait until that transmission "
                        "ends, then double-click again.")
            if st.get("tx_enabled"):
                return ("Enable Tx is on in WSJT-X for WS Skim. Turn it off before "
                        "double-clicking a station.")
            return ""

    def work(self, call: str, mode: str | None = None, df_hz: int | None = None,
             grid: str | None = None) -> str:
        """Ask WSJT-X for WS Skim to work ``call``; returns what happens next.

        The call (and grid, when known) goes into DX Call / DX Grid at once, with
        WSJT-X's standard messages generated and Enable Tx left alone.  The
        Reply that starts the contact waits until WSJT-X itself decodes that
        station's CQ.
        """
        call = (call or "").strip().upper()
        if not call:
            return "No call sign."
        with self._lock:
            if not self.alive:
                return ("WSJT-X for WS Skim is not running.  Start it from its "
                        "launcher (Flex Radio window → Set up WSJT-X makes one).")
            busy = self.busy_reason()
            if busy:
                return busy
            cur_mode = (self.status.get("mode") or "").upper()
            want = (mode or "").upper()
            set_mode = want if want in ("FT8", "FT4") and cur_mode and want != cur_mode else None
            dx_grid = valid_grid(grid) or grid_from_decodes(self.decodes, call)
            sent = self._send(wu.build_configure(
                self.app_id, mode=set_mode, rx_df=int(df_hz) if df_hz else None,
                dx_call=call, dx_grid=dx_grid, generate_messages=True))
            log.info("Click-to-work %s: sent Configure to WSJT-X for WS Skim "
                     "(DX Call %s, DX Grid %s, mode %s, Rx DF %s Hz, generate messages; Tx not touched)%s",
                     call, call, dx_grid or "unchanged", set_mode or "unchanged",
                     df_hz if df_hz else "unchanged", "" if sent else " - NOT SENT, no address yet")
            self.pending = {"call": call, "mode": want, "until": self._clock() + PENDING_S,
                            "ignored": set()}
            if self._try_pending():
                return self.last_event
            self.last_event = (f"DX Call set to {call}; selecting it as soon as WSJT-X hears it.")
            log.info("Click-to-work %s: waiting for WSJT-X for WS Skim to decode it "
                     "(up to %d s)", call, int(PENDING_S))
            return self.last_event

    def queue(self, call: str, mode: str | None, df_hz: int | None,
              grid: str | None = None) -> str:
        """WSJT-X for WS Skim is starting: work ``call`` once it is up."""
        with self._lock:
            self.queued = (call, mode, df_hz, grid)
            self.last_event = f"Starting WSJT-X for WS Skim; it sets DX Call to {call.upper()} when it is up."
            log.info("Click-to-work %s: waiting for WSJT-X for WS Skim to start", call.upper())
            return self.last_event

    def close_wsjtx(self) -> bool:
        """Ask WSJT-X for WS Skim to close (it saves its settings).  Sent only
        to the address WSJT-X for WS Skim itself sends from, so no other
        WSJT-X can receive it (WSJT-X does not check the id on requests)."""
        with self._lock:
            ok = self.alive and self._send(wu.build_close(self.app_id))
            if ok:
                self.last_seen = None
                self.status = {}
            return bool(ok)

    def cancel(self) -> None:
        with self._lock:
            self.pending = None
            self.queued = None

    def tick(self) -> None:
        with self._lock:
            p = self.pending
            if p and self._clock() > p["until"]:
                self.last_event = (f"WSJT-X did not decode {p['call']}; stopped waiting. "
                                   f"DX Call is still {p['call']}.")
                log.info("Click-to-work %s: not decoded within %d s; gave up (DX Call left set)",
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
        best = pick_reply_decode(self.decodes, p["call"], now, FRESH_S)
        if best is None:
            return False
        busy = self.busy_reason()
        if busy:
            # The operator started transmitting since the click: a Reply could
            # switch the QSO under them.  Leave WSJT-X alone.
            self.pending = None
            self.last_event = f"{p['call']} was decoded, but not selected. {busy}"
            log.info("Click-to-work %s: not sending the Reply, %s", p["call"], busy)
            return False
        d = best[1]
        if self._send(wu.build_reply(d, self.app_id)):
            self.pending = None
            self.last_event = reply_note(p["call"], d.get("message", ""), own_pan=True)
            log.info("Click-to-work %s: sent Reply to WSJT-X for WS Skim for its decode %r "
                     "(rank %d)", p["call"], d.get("message", ""), best[0])
            return True
        return False

    # ── for the UI ──────────────────────────────────────────────────────
    def state(self) -> dict:
        with self._lock:
            st = self.status or {}
            return {
                "running": self.alive,
                "transmitting": bool(st.get("transmitting")) if self.alive else False,
                "tx_enabled": bool(st.get("tx_enabled")) if self.alive else False,
                "dx_call": st.get("dx_call") or "",
                "mode": st.get("mode") or "",
                "dial_hz": st.get("dial_frequency"),
                "pending": (self.pending or {}).get("call", ""),
                "event": self.last_event,
            }

    def status_text(self) -> str:
        s = self.state()
        if not s["running"]:
            return "WSJT-X for WS Skim: not running"
        if s["transmitting"]:
            return f"WSJT-X for WS Skim: transmitting to {s['dx_call'] or '…'}"
        if s["pending"]:
            return f"WSJT-X for WS Skim: waiting to decode {s['pending']}"
        if s["tx_enabled"] and s["dx_call"]:
            return f"WSJT-X for WS Skim: working {s['dx_call']}"
        return f"WSJT-X for WS Skim: listening ({s['mode'] or '?'})"
