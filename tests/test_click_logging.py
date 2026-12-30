"""Every roster click leaves a line in the log.

A click that did nothing must still say why in the log.  Fake sockets and a
fake hamlib rigctl only.
"""
from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

from ws_skim.wsjtx import click_to_work, wsjtx_udp as wu
from ws_skim.roster.model import RosterSession
from ws_skim.roster.server import RosterServer
from ws_skim.sources import stream_source
from ws_skim.sources.stream_source import Capabilities, StreamState
from ws_skim.wsjtx.operator_link import OperatorLink

from wsjtx_helpers import Clock, FakeRigctl, FakeSock, WSJTX, op_status

ROW = {"call": "KC8YOM", "mode": "FT8", "freq_hz": 24_916_105, "band": "12m"}


@pytest.fixture
def rig():
    s = FakeRigctl()
    try:
        yield s
    finally:
        s.close()


def _operator_app(rig, *, status=None, with_link=True, stream=True):
    clk, sock = Clock(), FakeSock()
    lk = OperatorLink(clock=clk, sock=sock)
    app = SimpleNamespace(
        _operator_link=lk if with_link else None,
        _trx_rigctl_host=rig.host,
        _trx_rigctl_port=rig.port,
        _trx_wsjtx_id="",
        _trx_digital_mode="PKTUSB",
        _trx_restore_minutes=5,
        _trx_settings_loaded=True,
        _trx_clock=clk,
        _trx_restore=None,
    )
    if stream:
        app._stream_state = StreamState(
            centre_hz=24_912_000, bandwidth_hz=48_000, control=stream_source.CONTROL,
            capabilities=Capabilities(), source="test")
    if with_link:
        lk.feed(status if status is not None else op_status(mode="FT8"), WSJTX)
    return app, lk, sock


def _lines(caplog):
    return [r.getMessage() for r in caplog.records if r.name == "ws_skim.wsjtx.click_to_work"]


def test_request_logs_arrival_and_success(rig, caplog):
    app, lk, sock = _operator_app(rig)
    with caplog.at_level(logging.INFO, logger="ws_skim.wsjtx.click_to_work"):
        res = click_to_work.request(app, dict(ROW))
    assert res["ok"] is True, res
    lines = _lines(caplog)
    assert any("KC8YOM: click received (FT8, 24916105 Hz)" in m for m in lines)
    assert any("KC8YOM" in m and "radio" in m and "refused" not in m for m in lines)
    assert rig.freq == 24_915_000
    assert wu.parse(sock.sent[-1][0])["type"] == wu.MSG_CONFIGURE
    assert sock.sent[-1][1] == WSJTX


@pytest.mark.parametrize("name, kw, row, text", [
    ("not a click-to-work mode", {}, {**ROW, "mode": "MSK144"}, "Click-to-work is for"),
    ("WSJT-X not heard", {"with_link": False}, ROW, "could not listen for your WSJT-X"),
    ("Enable Tx on", {"status": op_status(mode="FT8", txen=True, dx="W1AW")}, ROW, "Enable Tx is on"),
    ("transmitting", {"status": op_status(mode="FT8", tx=True, txen=True, dx="W1AW")}, ROW,
     "transmitting"),
    ("other band", {}, {**ROW, "freq_hz": 14_074_000}, "same band"),
])
def test_every_refusal_is_logged(rig, caplog, name, kw, row, text):
    app, lk, _sock = _operator_app(rig, **kw)
    if not kw.get("with_link", True):
        # Listening fails: no link yet and none can be created.
        app._operator_link = None
    start = rig.freq
    with caplog.at_level(logging.INFO, logger="ws_skim.wsjtx.click_to_work"):
        if not kw.get("with_link", True):
            import unittest.mock as mock
            with mock.patch.object(click_to_work, "operator_link", lambda _app, create=True: None):
                res = click_to_work.request(app, dict(row))
        else:
            res = click_to_work.request(app, dict(row))
    assert res["ok"] is False and text in res["message"], (name, res)
    assert any("refused" in m and text in m for m in _lines(caplog)), name
    assert rig.freq == start, name           # nothing was tuned


def test_request_exception_is_logged_and_explained(rig, caplog, monkeypatch):
    app, lk, _sock = _operator_app(rig)

    def boom(*_a, **_k):
        raise RuntimeError("radio exploded")

    monkeypatch.setattr(click_to_work, "_get_freq", boom)
    with caplog.at_level(logging.INFO, logger="ws_skim.wsjtx.click_to_work"):
        res = click_to_work.request(app, dict(ROW))
    assert res["ok"] is False
    assert "unexpected problem" in res["message"] and "log" in res["message"]
    assert "radio exploded" not in res["message"]      # plain language for the operator
    errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert errors and errors[0].exc_info and "radio exploded" in str(errors[0].exc_info[1])
    assert "KC8YOM" in errors[0].getMessage()


def test_request_with_junk_body_is_logged(caplog):
    with caplog.at_level(logging.INFO, logger="ws_skim.wsjtx.click_to_work"):
        res = click_to_work.request(SimpleNamespace(), {"call": "", "freq_hz": 0})
    assert res == {"ok": False, "message": "That row has no call or frequency."}
    assert any("refused" in m for m in _lines(caplog))


# ── the roster server writes a line for each /api/work POST ────────────────

@pytest.fixture
def make_server():
    made = []

    def _make(work):
        sess = RosterSession(my_call="N1ABC", my_grid="FN42", log_path="", ttl=300)
        srv = RosterServer(sess, port=0, work=work)
        srv.start()
        time.sleep(0.05)
        made.append(srv)
        return srv

    yield _make
    for s in made:
        s.stop()


def _post(url, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=3) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())


def test_api_work_logs_call_and_outcome(make_server, caplog):
    srv = make_server(lambda b: {"ok": False, "message": "Enable Tx is on."})
    with caplog.at_level(logging.INFO, logger="ws_skim.roster.server"):
        code, out = _post(srv.url + "api/work", {"call": "k1abc", "mode": "FT8", "freq_hz": 1})
    assert code == 200 and out["ok"] is False
    msgs = [r.getMessage() for r in caplog.records]
    assert any("POST /api/work K1ABC -> refused: Enable Tx is on." in m for m in msgs)

    srv2 = make_server(lambda b: {"ok": True, "message": "Waiting for WSJT-X to decode K1ABC."})
    with caplog.at_level(logging.INFO, logger="ws_skim.roster.server"):
        _post(srv2.url + "api/work", {"call": "K1ABC"})
    assert any("POST /api/work K1ABC -> ok: Waiting" in r.getMessage() for r in caplog.records)


def test_api_work_failure_is_logged_with_plain_message(make_server, caplog):
    def bad(_body):
        raise ValueError("secret internals")

    srv = make_server(bad)
    with caplog.at_level(logging.INFO, logger="ws_skim.roster.server"):
        code, out = _post(srv.url + "api/work", {"call": "K1ABC"})
    assert code == 500 and out["ok"] is False
    assert "secret internals" not in out["message"] and "log" in out["message"]
    assert any(r.levelno >= logging.ERROR and "K1ABC" in r.getMessage() for r in caplog.records)


def test_events_stream_that_keeps_failing_closes_and_is_logged(make_server, caplog, monkeypatch):
    srv = make_server(None)
    monkeypatch.setattr(time, "sleep", lambda _s: None)     # no 1 s waits between frames

    def broken():
        raise RuntimeError("snapshot broke")

    monkeypatch.setattr(srv, "snapshot", broken)
    with caplog.at_level(logging.INFO, logger="ws_skim.roster.server"):
        req = urllib.request.Request(srv.url + "events")
        with urllib.request.urlopen(req, timeout=5) as r:
            assert r.headers.get("Connection", "").lower() == "close"
            assert r.read() == b""          # the server ended the stream: no frames, then EOF
    assert any("stream broke" in r.getMessage() for r in caplog.records)
    assert srv.client_count == 0


def test_roster_page_uses_the_press_and_updates_rows_in_place():
    """The table is refreshed every second; a click that straddled a refresh was lost."""
    from ws_skim.roster.server import STATIC
    js = (STATIC / "roster.js").read_text(encoding="utf-8")
    assert '$("ros-body").addEventListener("mousedown"' in js
    assert '$("ros-body").addEventListener("click"' not in js
    assert 'body.innerHTML = ""' not in js        # rows are reused, not rebuilt
