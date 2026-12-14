"""Reconnect after the radio drops the connection, and the pieces around it.

The radio closed WS Skim's TCP connection at 22:36 and nothing noticed for 43
minutes: the receive loop just ended.  These tests use a real local socket (no
radio) for the TCP client and plain stand-ins for the radio thread's state.
"""
from __future__ import annotations

import socket
import threading
import time
from types import SimpleNamespace

import pytest

from flexclient.client import FlexDAXIQ
from flexclient.models import FlexRadio
from flexclient.tcp_client import FlexTCPClient
from ws_skim.sources.control import flex as ctl


@pytest.fixture
def server():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    yield srv
    srv.close()


def _client(server):
    port = server.getsockname()[1]
    c = FlexTCPClient(FlexRadio(ip="127.0.0.1", port=port))
    c.connect()
    conn, _ = server.accept()
    return c, conn


def _wait(pred, secs=3.0):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


def test_connection_lost_is_flagged_when_the_radio_closes(server):
    c, conn = _client(server)
    assert not c.connection_lost
    conn.close()
    assert _wait(lambda: c.connection_lost)
    c.disconnect()


def test_our_own_disconnect_is_not_a_lost_connection(server):
    c, conn = _client(server)
    c.disconnect()
    time.sleep(0.2)
    assert not c.connection_lost
    conn.close()


def test_command_fails_at_once_after_the_connection_is_lost(server):
    c, conn = _client(server)
    conn.close()
    assert _wait(lambda: c.connection_lost)
    t0 = time.monotonic()
    with pytest.raises(RuntimeError, match="closed"):
        c.send_command("client list", timeout=5.0)
    assert time.monotonic() - t0 < 1.0
    c.disconnect()


def test_a_waiting_command_does_not_sit_out_its_timeout(server):
    c, conn = _client(server)
    out = {}

    def ask():
        t0 = time.monotonic()
        try:
            c.send_command("slice list", timeout=5.0)
        except RuntimeError as exc:
            out["err"] = str(exc)
        out["secs"] = time.monotonic() - t0

    th = threading.Thread(target=ask)
    th.start()
    time.sleep(0.3)
    conn.close()                    # no reply ever comes
    th.join(4.0)
    assert "closed" in out["err"] and out["secs"] < 2.0
    c.disconnect()


def test_restart_after_stop_clears_the_old_stop_request():
    """The owned-pan worker used to see the previous run's stop flag and exit at
    once, so nothing moved the new pan's centre or rate."""
    fd = FlexDAXIQ(radio_ip="127.0.0.1", own_pan=True)
    fd._owned_stop.set()
    fd._owned_wake.set()
    fd.sample_queue.put("stale block")
    fd._agc_gen = 3
    fd._reset_for_start()
    assert not fd._owned_stop.is_set() and not fd._owned_wake.is_set()
    assert fd.sample_queue.empty()
    assert fd._agc_gen == 4
    assert fd.owned is None and fd.owned_error is None


def test_stop_after_a_lost_connection_sends_nothing(server):
    c, conn = _client(server)
    fd = FlexDAXIQ(radio_ip="127.0.0.1", own_pan=True)
    fd._tcp = c
    sent = []
    fd.owned = SimpleNamespace(teardown=lambda: sent.append("teardown"))
    conn.close()
    assert _wait(lambda: fd.connection_lost)
    fd.stop()
    assert sent == [] and fd._owned_stop.is_set()


def test_reconnect_delays_back_off():
    assert ctl.reconnect_delay_s(0) == 0.0
    d = [ctl.reconnect_delay_s(n) for n in range(1, 9)]
    assert d[0] == 1.0 and d == sorted(d) and d[-1] == 30.0


def _radio_self(client):
    return SimpleNamespace(radio_client=client, _radio_started=False,
                           _flex_last_error="", _jt9_markers=[])


@pytest.fixture
def quiet(monkeypatch):
    monkeypatch.setattr(ctl, "_set_dual_pol", lambda self, on: None)
    monkeypatch.setattr(ctl, "_clear_decode_panel_on_source_start", lambda self: None)


def test_failed_start_keeps_the_client_and_backs_off(quiet):
    calls = []

    def start():
        calls.append(time.monotonic())
        raise RuntimeError("No FlexRadio found on network")

    client = SimpleNamespace(start=start, stop=lambda: None, own_pan=False)
    me = _radio_self(client)
    assert ctl._start_radio_source(me) is False
    assert me.radio_client is client                  # not thrown away
    assert len(calls) == 1 and me._flex_failures == 1
    assert ctl._start_radio_source(me) is False       # still backing off
    assert len(calls) == 1
    me._flex_retry_at = 0.0                           # the wait is over
    ctl._start_radio_source(me)
    assert len(calls) == 2 and me._flex_failures == 2
    assert "No FlexRadio" in me._flex_last_error


def test_start_succeeds_after_failures_and_resets_the_backoff(quiet):
    state = {"n": 0}

    def start():
        state["n"] += 1
        if state["n"] < 2:
            raise RuntimeError("down")

    me = _radio_self(SimpleNamespace(start=start, stop=lambda: None, own_pan=False))
    assert not ctl._start_radio_source(me)
    me._flex_retry_at = 0.0
    assert ctl._start_radio_source(me)
    assert me._radio_started and me._flex_failures == 0 and me._flex_last_error == ""


def test_lost_connection_stops_the_source_for_a_prompt_reconnect(quiet):
    stopped = []
    client = SimpleNamespace(start=lambda: None, stop=lambda: stopped.append(1),
                             own_pan=False, connection_lost=False)
    me = _radio_self(client)
    assert ctl._start_radio_source(me)
    assert ctl._check_radio_connection(me) is True
    client.connection_lost = True                     # the radio hung up
    assert ctl._check_radio_connection(me) is False
    assert stopped == [1] and not me._radio_started
    assert me.radio_client is client and me._flex_retry_at == 0.0
    client.connection_lost = False
    assert ctl._start_radio_source(me)                # reconnects straight away
