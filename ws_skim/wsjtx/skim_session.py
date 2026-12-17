# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""WSJT-X for WS Skim as a helper that lives for the WS Skim session.

Jeff, Nov 24, 2026: "Open during skim, op shrinks hides window but skim
restores when contact mode".

* :meth:`SkimSession.tick` (every 2 s from the Flex window) starts WSJT-X for
  WS Skim once, when WS Skim's own panadapter is up on the slice it was set
  up for, if it is not already running (WSJT-X heartbeat id ``WSJT-X - Skim``
  or a ``wsjtx --rig-name Skim`` process).  The command is the launcher's.
* Enable Tx is off at start: WSJT-X never saves Enable Tx (``m_auto`` starts
  false), and WS Skim also answers the first message from a copy it started
  with Halt Tx (auto only).  Settings are not edited while it runs.
* If it is closed or crashes, it is not started again by itself; the next
  roster click starts it (with a note).
* :meth:`SkimSession.show` brings the window back for a contact: WSJT-X's own
  "accepted UDP request restores window / brings to front" settings (set by
  Set up WSJT-X) act on the Configure / Reply WS Skim sends, and on X11 (or
  an XWayland window) ``wmctrl`` / ``xdotool`` raise it as well.
* :meth:`SkimSession.close` (own panadapter turned off, WS Skim stopping)
  sends WSJT-X's Close request to WSJT-X for WS Skim only.

Nothing here keys the radio or touches the radio's slices.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import skim_wsjtx as sw

log = logging.getLogger("ws_skim.wsjtx.skim_session")

#: QSettings key for "Start WSJT-X for WS Skim with WS Skim" (default on).
SETTING_KEY = "skim_wsjtx_autostart"

#: Start of the note click_to_work.follow_slice sets when WSJT-X for WS Skim's
#: settings were moved to another slice letter; a start keeps that note.
SLICE_MOVED_PREFIX = "WSJT-X for WS Skim now uses slice "


def session_type(env=None) -> str:
    env = os.environ if env is None else env
    t = (env.get("XDG_SESSION_TYPE") or "").lower()
    if t:
        return t
    if env.get("WAYLAND_DISPLAY"):
        return "wayland"
    return "x11" if env.get("DISPLAY") else ""


def raise_commands(title: str = sw.WINDOW_TITLE, which=shutil.which) -> list[list[str]]:
    """X11 window-manager commands that un-minimise and raise ``title``."""
    cmds = []
    if which("wmctrl"):
        cmds.append(["wmctrl", "-a", title])
    if which("xdotool"):
        cmds.append(["xdotool", "search", "--limit", "1", "--name", "^" + title,
                     "windowactivate"])
    return cmds


class SkimSession:
    def __init__(self, *, program_finder=sw.find_wsjtx_program, running=None,
                 popen=subprocess.Popen, run=subprocess.run, which=shutil.which,
                 env=None, ini=None, record_loader=sw.load_record, clock=time.monotonic):
        self._find_program = program_finder
        self._running = running or (lambda: sw.wsjtx_running(sw.RIG_NAME))
        self._popen = popen
        self._run = run
        self._which = which
        self._env = env
        self._ini = ini
        self._load_record = record_loader
        self._clock = clock
        self.started_at = None        # clock() when WS Skim last started it
        self._lock = threading.Lock()
        self.proc = None              # the copy WS Skim started (Popen)
        self.seen = False             # it was running at some point this session
        self.note = ""

    # ── what is running ────────────────────────────────────────────────
    def _reap(self) -> None:
        """Collect the exit status of the copy WS Skim started once it has
        exited, so it does not stay behind as a defunct [wsjtx] process (seen
        Dec 17, 2026: the launcher's child was only polled while WSJT-X's UDP
        link was down, which it never was)."""
        p = self.proc
        if p is not None and p.poll() is not None:
            self.proc = None

    def is_running(self, link=None) -> bool:
        self._reap()
        if link is not None and getattr(link, "alive", False):
            return True
        if self.proc is not None:
            return True
        try:
            return bool(self._running())
        except Exception:
            return False

    # ── start ──────────────────────────────────────────────────────────
    def _prepare_ini(self) -> None:
        """Window-restore settings in its .ini; only while it is not running."""
        ini = Path(self._ini or sw.ini_path())
        try:
            text = ini.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        if all(sw.ini_get(text, "Configuration", k) == v for k, v in sw.WINDOW_KEYS.items()):
            return
        tmp = ini.with_suffix(".ini.tmp")
        tmp.write_text(sw.ini_set(text, "Configuration", dict(sw.WINDOW_KEYS)), encoding="utf-8")
        os.replace(tmp, ini)

    def start(self, link=None) -> bool:
        """Start WSJT-X for WS Skim (never a second copy).  True if started."""
        with self._lock:
            if self.is_running(link):
                self.seen = True
                return False
            prog = self._find_program()
            if not prog:
                self.note = "WS Skim could not find the WSJT-X program."
                return False
            try:
                self._prepare_ini()
            except OSError as exc:
                log.warning("Could not update WSJT-X for WS Skim's settings: %s", exc)
            if link is not None:
                link.halt_next = True
            try:
                self.proc = self._popen([prog, "--rig-name", sw.RIG_NAME],
                                        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL, start_new_session=True,
                                        close_fds=True)
            except OSError as exc:
                if link is not None:
                    link.halt_next = False
                self.note = f"WS Skim could not start WSJT-X for WS Skim: {exc}"
                log.warning(self.note)
                return False
            self.seen = True
            self.started_at = self._clock()
            if not self.note.startswith(SLICE_MOVED_PREFIX):
                self.note = ""
            log.info("Started WSJT-X for WS Skim (%s --rig-name %s)", prog, sw.RIG_NAME)
            return True

    def tick(self, *, ready: bool, enabled: bool, link=None) -> None:
        """Start it once per session when WS Skim's pan and slice are ready."""
        if not enabled or not ready or self._load_record() is None:
            return
        if self.seen:
            if self.is_running(link):
                if self.note.startswith("WSJT-X for WS Skim was closed"):
                    self.note = ""
            elif not self.note:
                self.note = ("WSJT-X for WS Skim was closed.  It starts again when you "
                             "click a station.")
            return
        self.start(link)

    def for_contact(self, link=None, *, enabled: bool = True) -> str:
        """Roster click.  Returns "" if it is running, "started" if
        WS Skim just started it, or a note why not."""
        if self.is_running(link):
            self.seen = True
            return ""
        if not enabled:
            return ("WSJT-X for WS Skim is not running.  Start it from its launcher, or tick "
                    "\"Start WSJT-X for WS Skim with WS Skim\" in View → Flex Radio.")
        if self.start(link):
            self.note = ""
            return "started"
        return self.note or "WSJT-X for WS Skim is not running."

    # ── show for a contact ─────────────────────────────────────────────
    def show(self) -> str:
        """Bring the window up; returns a note when WS Skim cannot be sure."""
        st = session_type(self._env)
        for cmd in raise_commands(which=self._which):
            try:
                r = self._run(cmd, capture_output=True, timeout=3, check=False)
            except (OSError, subprocess.SubprocessError):
                continue
            if getattr(r, "returncode", 1) == 0:
                return ""
        if st == "x11" and not sys.platform.startswith("win"):
            return ""                 # WSJT-X raises itself on the request
        if st == "wayland":
            return ("If WSJT-X for WS Skim stays hidden, click it in the dock "
                    "(this desktop does not let programs raise other windows).")
        return ""

    # ── close ──────────────────────────────────────────────────────────
    def close(self, link=None) -> bool:
        """Close WSJT-X for WS Skim (Close request to it only)."""
        with self._lock:
            sent = bool(link is not None and link.close_wsjtx())
            if link is not None:
                link.halt_next = False
                link.queued = None
            if sent:
                log.info("Asked WSJT-X for WS Skim to close")
            p, self.proc = self.proc, None
            if p is not None:
                _reap_later(p)
            self.seen = False
            self.note = ""
            return sent


def _reap_later(proc, timeout: float = 120.0) -> None:
    """Wait for a closing copy in the background so it is reaped, not left defunct."""
    def wait():
        try:
            proc.wait(timeout=timeout)
        except Exception:
            pass
    threading.Thread(target=wait, name="wsjtx-skim-reap", daemon=True).start()


def get(app) -> SkimSession:
    s = getattr(app, "_skim_session", None)
    if s is None:
        s = SkimSession()
        app._skim_session = s
    return s
