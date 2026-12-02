# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""One running WS Skim per user, with a request to raise the open window.

The main GUI (``ws_skim.py``) listens on a per-user local socket.  A
second launch asks that socket to bring the existing window forward and
then exits.  The router and other entry points do not use this module,
so they are unaffected.

A crash can leave the socket name behind.  After a failed connect this
module removes that name and listens again.  The lock is released when
the process exits, so the self-updater can start a new copy once the
old one has quit.  If listen races with a shutdown, a few short retries
cover the gap.

Activation uses Qt's own ``raise_`` / ``activateWindow`` /
``requestActivate``.  On GNOME/Wayland that may only show a "ready"
notification; that is the desktop's choice and is left as-is.
"""

from __future__ import annotations

import getpass
import logging
import os
import re
import time

log = logging.getLogger(__name__)

# Local-socket prefix; the per-user suffix is added by server_name().
SERVER_PREFIX = "wa1hco-ws-skim"
RAISE_CMD = b"raise\n"
ACK_CMD = b"ok\n"

CONNECT_TIMEOUT_MS = 500
LISTEN_RETRIES = 5
LISTEN_RETRY_S = 0.2

HANDOFF_FAILED_TITLE = "WS Skim is already running"
HANDOFF_FAILED_TEXT = (
    "WS Skim could not reach the copy that is already open. "
    "Close that window, then start WS Skim again."
)

_STATUS_PRIMARY = "primary"
_STATUS_HANDOFF = "handoff"
_STATUS_FAILED = "failed"


def user_key() -> str:
    """A short, socket-safe token that is unique to this login."""
    if hasattr(os, "getuid"):
        return str(os.getuid())
    raw = (
        os.environ.get("USERNAME")
        or os.environ.get("USER")
        or getpass.getuser()
        or "user"
    )
    return re.sub(r"[^A-Za-z0-9._-]", "_", str(raw)) or "user"


def server_name(key: str | None = None) -> str:
    """QLocalServer name for this user.  Distinct from the router."""
    return f"{SERVER_PREFIX}-{key if key is not None else user_key()}"


def raise_window(window) -> None:
    """Ask the main window to come forward.  No window-manager workarounds."""
    if window is None:
        return
    from PyQt5.QtCore import Qt

    try:
        state = window.windowState()
        if state & Qt.WindowMinimized:
            window.setWindowState(state & ~Qt.WindowMinimized)
        window.show()
        window.raise_()
        window.activateWindow()
        handle = window.windowHandle() if hasattr(window, "windowHandle") else None
        if handle is not None and hasattr(handle, "requestActivate"):
            handle.requestActivate()
    except Exception:
        log.debug("raise_window: ignored error", exc_info=True)


def activate_application_window(app) -> None:
    """Raise ``app._window`` once it exists; otherwise remember the request."""
    if app is None:
        return
    window = getattr(app, "_window", None)
    if window is None:
        app._pending_raise = True
        return
    app._pending_raise = False
    raise_window(window)


def apply_pending_raise(app) -> None:
    """Honour a raise that arrived before the main window was shown."""
    if app is not None and getattr(app, "_pending_raise", False):
        activate_application_window(app)


def notify_existing(name: str, timeout_ms: int = CONNECT_TIMEOUT_MS) -> bool:
    """Tell a listening copy to raise its window.  True if the write landed."""
    from PyQt5.QtNetwork import QLocalSocket

    sock = QLocalSocket()
    sock.connectToServer(name)
    if not sock.waitForConnected(timeout_ms):
        sock.close()
        return False
    n = sock.write(RAISE_CMD)
    if n == -1 or not sock.waitForBytesWritten(timeout_ms):
        sock.close()
        return False
    # An ack is nice-to-have (and pumps the server event loop in-process)
    # but is not required: the first copy may still be starting up.
    sock.waitForReadyRead(min(200, timeout_ms))
    if sock.state() != QLocalSocket.UnconnectedState:
        sock.disconnectFromServer()
        if sock.state() != QLocalSocket.UnconnectedState:
            sock.waitForDisconnected(timeout_ms)
    sock.close()
    return True


def _try_listen(name: str):
    from PyQt5.QtNetwork import QLocalServer

    server = QLocalServer()
    if hasattr(QLocalServer, "UserAccessOption") and hasattr(server, "setSocketOptions"):
        server.setSocketOptions(QLocalServer.UserAccessOption)
    if server.listen(name):
        return server
    server.close()
    return None


class InstanceGuard:
    """Owns the listening socket for the primary copy and releases it on close."""

    def __init__(self, name: str, server, on_activate=None):
        self.name = name
        self._server = server
        self._on_activate = on_activate
        self._clients: list = []
        server.newConnection.connect(self._on_new_connection)

    def _on_new_connection(self) -> None:
        server = self._server
        if server is None:
            return
        while server.hasPendingConnections():
            sock = server.nextPendingConnection()
            if sock is None:
                return
            self._clients.append(sock)
            sock.readyRead.connect(lambda s=sock: self._on_ready(s))
            sock.disconnected.connect(lambda s=sock: self._drop(s))
            if sock.bytesAvailable():
                self._on_ready(sock)

    def _on_ready(self, sock) -> None:
        data = bytes(sock.readAll())
        if RAISE_CMD.strip() not in data and b"raise" not in data:
            return
        sock.write(ACK_CMD)
        sock.flush()
        if self._on_activate is not None:
            try:
                self._on_activate()
            except Exception:
                log.debug("on_activate: ignored error", exc_info=True)

    def _drop(self, sock) -> None:
        try:
            self._clients.remove(sock)
        except ValueError:
            pass
        sock.deleteLater()

    def close(self) -> None:
        from PyQt5.QtNetwork import QLocalServer

        server = self._server
        self._server = None
        for sock in list(self._clients):
            sock.close()
        self._clients.clear()
        if server is not None:
            name = server.fullServerName() or self.name
            server.close()
            QLocalServer.removeServer(self.name)
            if name and name != self.name:
                QLocalServer.removeServer(name)
            server.deleteLater()


class ClaimResult:
    """Outcome of :func:`claim_or_handoff`."""

    def __init__(self, status: str, guard: InstanceGuard | None = None):
        self.status = status
        self.guard = guard

    @property
    def is_primary(self) -> bool:
        return self.status == _STATUS_PRIMARY

    @property
    def failed(self) -> bool:
        return self.status == _STATUS_FAILED


def claim_or_handoff(
    *,
    name: str | None = None,
    on_activate=None,
    app=None,
    timeout_ms: int = CONNECT_TIMEOUT_MS,
    retries: int = LISTEN_RETRIES,
    retry_s: float = LISTEN_RETRY_S,
) -> ClaimResult:
    """Become the primary copy, or ask the existing copy to come forward.

    ``QApplication`` (or ``QCoreApplication``) must already exist.
    When this process is primary, *on_activate* (or, if omitted, a raise
    of ``app._window``) is called when another launch sends a raise
    request.  The returned guard must be kept alive and closed on exit.
    """
    from PyQt5.QtCore import QCoreApplication
    from PyQt5.QtNetwork import QLocalServer

    if QCoreApplication.instance() is None:
        raise RuntimeError("claim_or_handoff requires a QCoreApplication")

    name = name if name is not None else server_name()
    if on_activate is None and app is not None:
        def on_activate(a=app):
            activate_application_window(a)

    for attempt in range(max(1, retries)):
        if notify_existing(name, timeout_ms=timeout_ms):
            log.info("WS Skim is already running; asked the open window to come forward")
            return ClaimResult(_STATUS_HANDOFF)

        server = _try_listen(name)
        if server is None:
            # Stale name from a crash, or a copy that just started.
            QLocalServer.removeServer(name)
            server = _try_listen(name)

        if server is not None:
            guard = InstanceGuard(name, server, on_activate=on_activate)
            log.debug("single-instance server listening as %s", name)
            return ClaimResult(_STATUS_PRIMARY, guard)

        if attempt + 1 < retries:
            time.sleep(retry_s)

    log.warning("could not reach the open WS Skim or take over its socket")
    return ClaimResult(_STATUS_FAILED)


def show_handoff_failed_message(parent=None) -> None:
    """Brief dialog when the open copy could not be reached.  No-op offscreen."""
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return
    from PyQt5 import QtWidgets

    QtWidgets.QMessageBox.information(
        parent, HANDOFF_FAILED_TITLE, HANDOFF_FAILED_TEXT
    )
