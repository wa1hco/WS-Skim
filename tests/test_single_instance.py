# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""One WS Skim per user: hand off to the open window, take over a stale name."""

from __future__ import annotations

import os
import socket
import sys
import time
import types
import uuid
from pathlib import Path

import pytest
from PyQt5 import QtCore, QtWidgets

from ws_skim.single_instance import (
    HANDOFF_FAILED_TEXT,
    HANDOFF_FAILED_TITLE,
    SERVER_PREFIX,
    activate_application_window,
    apply_pending_raise,
    claim_or_handoff,
    notify_existing,
    raise_window,
    server_name,
    user_key,
)

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def _unique_name() -> str:
    return f"{SERVER_PREFIX}-test-{os.getpid()}-{uuid.uuid4().hex[:10]}"


def _pump_until(app, pred, timeout_s: float = 1.0) -> bool:
    """Run the Qt event loop until *pred* is true or the timeout elapses."""
    end = time.monotonic() + timeout_s
    while not pred() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    return pred()


@pytest.fixture
def socket_name(qapp):
    name = _unique_name()
    yield name
    from PyQt5.QtNetwork import QLocalServer
    QLocalServer.removeServer(name)


def test_server_name_is_per_user_and_not_the_router(monkeypatch):
    if hasattr(os, "getuid"):
        monkeypatch.setattr(os, "getuid", lambda: 1001)
        a = server_name()
        monkeypatch.setattr(os, "getuid", lambda: 1002)
        b = server_name()
    else:
        monkeypatch.setenv("USERNAME", "alice")
        monkeypatch.setattr("ws_skim.single_instance.getpass.getuser", lambda: "alice")
        a = server_name()
        monkeypatch.setenv("USERNAME", "bob")
        monkeypatch.setattr("ws_skim.single_instance.getpass.getuser", lambda: "bob")
        b = server_name()
    assert a.startswith(SERVER_PREFIX + "-")
    assert b.startswith(SERVER_PREFIX + "-")
    assert a != b
    assert "router" not in a


def test_windows_user_key_is_socket_safe(monkeypatch):
    import ws_skim.single_instance as si

    # Simulate Windows, where os.getuid is missing and USERNAME may have
    # spaces or punctuation that a pipe name cannot use.
    fake_os = types.SimpleNamespace(environ={"USERNAME": "Jeff Millar/admin"})
    monkeypatch.setattr(si, "os", fake_os)
    monkeypatch.setattr(si.getpass, "getuser", lambda: "unused")
    assert user_key() == "Jeff_Millar_admin"
    assert server_name() == f"{SERVER_PREFIX}-Jeff_Millar_admin"


def test_second_launch_asks_the_first_to_raise_and_does_not_listen(qapp, socket_name):
    raised = []
    first = claim_or_handoff(name=socket_name, on_activate=lambda: raised.append("yes"))
    assert first.is_primary and first.guard is not None
    try:
        second = claim_or_handoff(name=socket_name, on_activate=lambda: raised.append("no"))
        assert second.status == "handoff"
        assert not second.is_primary
        assert second.guard is None
        assert _pump_until(qapp, lambda: raised == ["yes"])
    finally:
        first.guard.close()


def test_stale_server_name_is_taken_over(qapp, socket_name):
    leftover = claim_or_handoff(name=socket_name, on_activate=lambda: None)
    assert leftover.is_primary
    path = leftover.guard._server.fullServerName()
    # Close the Qt server object without removeServer, then leave a bound
    # socket file behind, which is what a crash looks like on Unix.
    server = leftover.guard._server
    leftover.guard._server = None
    leftover.guard._clients.clear()
    server.close()
    # After Qt close the file is often unlinked.  Recreate a stale bind.
    if sys.platform == "win32":
        # Windows named pipes vanish with the process/handle; just confirm
        # a fresh claim can listen after a clean close.
        from PyQt5.QtNetwork import QLocalServer
        QLocalServer.removeServer(socket_name)
        again = claim_or_handoff(name=socket_name)
        assert again.is_primary
        again.guard.close()
        return

    stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        if path:
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass
            stale.bind(path)
        again = claim_or_handoff(name=socket_name, timeout_ms=200, retries=3, retry_s=0.05)
        assert again.is_primary, "a leftover socket name must be reusable"
        again.guard.close()
    finally:
        stale.close()
        if path:
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass


def test_lock_is_released_on_close_so_a_restart_can_listen(qapp, socket_name):
    first = claim_or_handoff(name=socket_name)
    assert first.is_primary
    first.guard.close()
    # Same as the self-updater: the old copy has exited, a new one starts.
    second = claim_or_handoff(name=socket_name)
    assert second.is_primary
    second.guard.close()


def test_notify_fails_when_nothing_is_listening(qapp, socket_name):
    assert notify_existing(socket_name, timeout_ms=150) is False


def test_raise_window_shows_and_unminimizes(qapp):
    w = QtWidgets.QWidget()
    try:
        w.setWindowState(QtCore.Qt.WindowMinimized)
        w.hide()
        raise_window(w)
        qapp.processEvents()
        assert w.isVisible()
        assert not (w.windowState() & QtCore.Qt.WindowMinimized)
    finally:
        w.close()
        w.deleteLater()


def test_pending_raise_waits_for_the_main_window(qapp):
    class _App:
        pass

    app = _App()
    activate_application_window(app)
    assert app._pending_raise is True
    w = QtWidgets.QWidget()
    try:
        w.hide()
        app._window = w
        apply_pending_raise(app)
        qapp.processEvents()
        assert w.isVisible()
        assert app._pending_raise is False
    finally:
        w.close()
        w.deleteLater()


def test_handoff_failed_wording_is_plain_and_brief():
    blob = HANDOFF_FAILED_TITLE + " " + HANDOFF_FAILED_TEXT
    assert "WS Skim" in blob
    for banned in ("QLocal", "socket", "argv", "python -m", "environ", "--"):
        assert banned not in blob


def test_main_entry_uses_the_lock_and_router_does_not():
    main = (ROOT / "ws_skim.py").read_text(encoding="utf-8")
    assert "claim_or_handoff" in main
    assert "show_handoff_failed_message" in main
    router = (ROOT / "router_app.py").read_text(encoding="utf-8")
    assert "single_instance" not in router
    assert "claim_or_handoff" not in router
    run_sh = (ROOT / "scripts" / "run.sh").read_text(encoding="utf-8")
    run_bat = (ROOT / "scripts" / "windows" / "run.bat").read_text(encoding="utf-8")
    assert "ws_skim.py" in run_sh and "ws_skim.py" in run_bat
    update = (ROOT / "ws_skim" / "update_check.py").read_text(encoding="utf-8")
    assert "WSS_PID" in update
    assert "scripts/run.sh" in update
    assert "WSS_MAIN" in update


def test_user_key_uses_uid_when_available(monkeypatch):
    if not hasattr(os, "getuid"):
        pytest.skip("no getuid")
    monkeypatch.setattr(os, "getuid", lambda: 4242)
    assert user_key() == "4242"
    assert server_name() == f"{SERVER_PREFIX}-4242"
