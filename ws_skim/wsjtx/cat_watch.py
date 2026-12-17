# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""Bring WSJT-X for WS Skim back after its CAT connection went stale.

Dec 17, 2026: the Flex crashed and restarted.  WS Skim reconnected by
itself, but WSJT-X for WS Skim stayed on a CAT connection to nCAT (slice B,
localhost:4533) that no longer led anywhere, and it does not reconnect on
its own.  nCAT accepts connections before it has found its slice and only
answers once it has, so a port that merely accepts is not enough.

What this does, every PROBE_EVERY_S seconds while WS Skim's own panadapter
is in use:

* Asks the CAT port in WSJT-X for WS Skim's settings for the frequency, as
  hamlib does ("f").  A number back means nCAT is working.
* The CAT becomes suspect when the radio closed WS Skim's connection, when
  the port stops answering, or when it starts answering again (nCAT was
  restarted, so WSJT-X's old connection is dead).
* Once the CAT answers again (and, after a radio restart, WS Skim has been
  connected to the radio for FLEX_SETTLE_S), a WSJT-X for WS Skim that was
  started before that is asked to close (WSJT-X's own Close request, sent
  only to WSJT-X for WS Skim's address) and started again when it has gone.
  Never while it is transmitting or Enable Tx is on, and at most once per
  MIN_RESTART_GAP_S.

Only WSJT-X for WS Skim is ever touched: no other WSJT-X, no .ini file, no
radio command.  If it does not close, it is left alone and a note says so.
"""
from __future__ import annotations

import logging
import socket
import threading
import time
from pathlib import Path

from . import skim_wsjtx as sw

log = logging.getLogger("ws_skim.wsjtx.cat_watch")

LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1", "")


def hamlib_responds(port: int, host: str = "127.0.0.1", timeout: float = 2.0) -> bool:
    """True when a hamlib NET rigctl server on host:port answers a frequency
    query with a number (accepting the connection is not enough)."""
    try:
        with socket.create_connection((host, int(port)), timeout=timeout) as s:
            s.settimeout(timeout)
            s.sendall(b"f\n")
            buf = b""
            deadline = time.monotonic() + timeout
            while b"\n" not in buf and time.monotonic() < deadline:
                chunk = s.recv(256)
                if not chunk:
                    break
                buf += chunk
    except (OSError, ValueError):
        return False
    line = buf.split(b"\n", 1)[0].strip().decode("ascii", "replace")
    try:
        return float(line) > 0
    except ValueError:
        return False


def cat_port_from_ini(ini=None):
    """The local hamlib NET rigctl port WSJT-X for WS Skim uses, or None.
    Only reads the .ini."""
    try:
        text = Path(ini or sw.ini_path()).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    rig = sw.ini_get(text, "Configuration", "Rig") or ""
    if rig.strip() != "Hamlib NET rigctl":
        return None
    val = (sw.ini_get(text, "Configuration", "CATNetworkPort") or "").strip()
    host, _, port = val.rpartition(":")
    if host.strip("[]") not in LOCAL_HOSTS or not port.isdigit():
        return None
    return int(port)


class CatWatch:
    PROBE_EVERY_S = 5.0
    #: After a radio restart, nCAT needs WS Skim's slice before it works.
    FLEX_SETTLE_S = 15.0
    CLOSE_WAIT_S = 30.0
    MIN_RESTART_GAP_S = 120.0

    def __init__(self, *, probe=hamlib_responds, port_finder=cat_port_from_ini,
                 clock=time.monotonic):
        self._probe = probe
        self._port_finder = port_finder
        self._clock = clock
        self.cat_ok = None            # last answer (None: not asked yet)
        self.ok_since = None          # clock() when it started answering
        self.pending_since = None     # CAT suspect since (None: all well)
        self.pending_why = ""
        self.closing_until = None     # waiting for WSJT-X for WS Skim to close
        self.last_restart = None
        self.last_flex_lost = None
        self.flex_up_since = None
        self.note = ""
        self._app = None
        self._thread = None
        self._stop = threading.Event()

    def _arm(self, why: str, now: float) -> None:
        if self.pending_since is None:
            self.pending_since = now
            self.pending_why = why
            log.info("WSJT-X for WS Skim's CAT may be stale (%s); WS Skim restarts WSJT-X "
                     "for WS Skim once the CAT answers again", why)

    def reset(self) -> None:
        self.pending_since = None
        self.closing_until = None

    def step(self, session, link, *, flex_lost_at=None, flex_up=True) -> str:
        """One look.  Returns what happened ("" when nothing did)."""
        now = self._clock()
        if flex_up:
            if self.flex_up_since is None:
                self.flex_up_since = now
        else:
            self.flex_up_since = None
        if flex_lost_at is not None and flex_lost_at != self.last_flex_lost:
            self.last_flex_lost = flex_lost_at
            self._arm("the radio closed WS Skim's connection", now)

        # A restart in progress: start it again once it has closed.
        if self.closing_until is not None:
            if not session.is_running(link):
                self.closing_until = None
                self.pending_since = None
                if session.start(link):
                    log.info("Started WSJT-X for WS Skim again; its CAT is answering")
                    return "restarted"
                return "start failed"
            if now > self.closing_until:
                self.closing_until = None
                self.pending_since = None
                self.note = ("WSJT-X for WS Skim did not close by itself.  Close it; it "
                             "starts again when you click a station.")
                log.warning(self.note)
                session.note = self.note      # shown in the Flex window
                return "close timed out"
            return "closing"

        port = self._port_finder()
        if port is None:
            return ""
        ok = bool(self._probe(port))
        prev, self.cat_ok = self.cat_ok, ok
        if ok and prev is not True:
            self.ok_since = now
        if prev is True and not ok:
            log.warning("CAT for WSJT-X for WS Skim (localhost:%d) stopped answering", port)
            self._arm(f"localhost:{port} stopped answering", now)
        elif prev is False and ok:
            log.info("CAT for WSJT-X for WS Skim (localhost:%d) answers again", port)
            self._arm(f"localhost:{port} came back", now)

        if self.pending_since is None or not ok:
            return ""
        if self.flex_up_since is None or now - self.flex_up_since < self.FLEX_SETTLE_S:
            return "waiting for the radio"
        if not session.is_running(link):
            self.pending_since = None      # a copy started later gets the working CAT
            return ""
        started = getattr(session, "started_at", None)
        if started is not None and self.ok_since is not None and started >= self.ok_since:
            self.pending_since = None      # started after the CAT came back
            return ""
        busy = link.busy_reason() if link is not None else ""
        if busy:
            return "busy"
        if self.last_restart is not None and now - self.last_restart < self.MIN_RESTART_GAP_S:
            return "too soon"
        if link is None or not link.close_wsjtx():
            self.pending_since = None
            self.note = ("WSJT-X for WS Skim's CAT went stale after the radio or nCAT "
                         "restarted.  Close WSJT-X for WS Skim; it starts again when you "
                         "click a station.")
            log.warning(self.note)
            session.note = self.note
            return "could not close"
        self.last_restart = now
        self.closing_until = now + self.CLOSE_WAIT_S
        self.note = ""
        log.info("Restarting WSJT-X for WS Skim: its CAT (localhost:%d) answers again after "
                 "%s", port, self.pending_why)
        return "closing"

    # ── background thread ──────────────────────────────────────────────
    def step_app(self, app) -> str:
        rc = getattr(app, "radio_client", None)
        own = bool(rc is not None and getattr(rc, "own_pan", False))
        sess = getattr(app, "_skim_session", None)
        if not own or sess is None:
            self.reset()
            return ""
        flex_up = (bool(getattr(app, "_radio_started", False))
                   and getattr(rc, "owned", None) is not None
                   and not getattr(rc, "connection_lost", False)
                   and not getattr(rc, "pan_gone", False))
        return self.step(sess, getattr(app, "_skim_link", None),
                         flex_lost_at=getattr(app, "_flex_lost_at", None), flex_up=flex_up)

    def _run(self) -> None:
        while not self._stop.wait(self.PROBE_EVERY_S):
            try:
                self.step_app(self._app)
            except Exception:
                log.debug("CAT watch", exc_info=True)

    def ensure_thread(self, app) -> None:
        self._app = app
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="wsjtx-skim-cat-watch",
                                        daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()


def get(app) -> CatWatch:
    w = getattr(app, "_skim_cat_watch", None)
    if w is None:
        w = CatWatch()
        app._skim_cat_watch = w
    return w


def poke(app) -> None:
    """Called from the Flex window's 2 s tick; the looks run on their own thread."""
    get(app).ensure_thread(app)
