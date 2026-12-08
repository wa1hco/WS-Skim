"""Every roster double-click leaves a line in the log.

The Flex own-pan path used to refuse (or fail) without writing anything, so
a double-click that did nothing could not be diagnosed.  Fake sockets and a
fake radio client only.
"""
from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

from ws_skim.wsjtx import click_to_work, skim_session, wsjtx_udp as wu
from ws_skim.roster.model import RosterSession
from ws_skim.roster.server import RosterServer
from ws_skim.wsjtx.skim_link import SkimLink

from test_skim_wsjtx import Clock, FakeSock, WSJTX, _status

REC = {"letter": "B", "udp_group": "224.0.0.73", "udp_port": 2237}
ROW = {"call": "KC8YOM", "mode": "FT8", "freq_hz": 14_076_105, "band": "20m"}


def _own_pan_app(monkeypatch, *, letter="B", centre=14.071, rec=REC, running=True,
                 with_link=True):
    monkeypatch.setattr(click_to_work, "load_record", lambda: rec)
    held = []
    rc = SimpleNamespace(
        owned=SimpleNamespace(target_center_mhz=centre, HOLD_MAX_OFFSET_KHZ=40.0),
        own_pan=True, own_slice_letter=letter, hold_slice=held.append)
    app = SimpleNamespace(radio_client=rc, held=held)
    clk, sock = Clock(), FakeSock()
    lk = SkimLink(clock=clk, sock=sock)
    if with_link:
        app._skim_link = lk
        lk.feed(_status(mode="FT8"), WSJTX)
    app._skim_session = skim_session.SkimSession(
        running=lambda: running, record_loader=lambda: rec)
    return app, lk, sock


def _lines(caplog):
    return [r.getMessage() for r in caplog.records if r.name == "ws_skim.wsjtx.click_to_work"]


def test_request_logs_arrival_and_success(monkeypatch, caplog):
    app, lk, sock = _own_pan_app(monkeypatch)
    with caplog.at_level(logging.INFO, logger="ws_skim.wsjtx.click_to_work"):
        res = click_to_work.request(app, dict(ROW))
    assert res["ok"] is True
    lines = _lines(caplog)
    assert any("KC8YOM: double-click received (FT8, 14076105 Hz)" in m for m in lines)
    assert any("KC8YOM" in m and "slice → 14.074000 MHz" in m and "refused" not in m for m in lines)
    assert app.held == [14.074]
    # WSJT-X for WS Skim is told the audio offset (and nothing else) to listen at
    assert wu.parse(sock.sent[-1][0])["type"] == wu.MSG_CONFIGURE
    assert sock.sent[-1][1] == WSJTX


@pytest.mark.parametrize("name, kw, row, text", [
    ("not FT8/FT4", {}, {**ROW, "mode": "MSK144"}, "Click-to-work is for FT8 and FT4"),
    ("no WSJT-X set up", {"rec": None}, ROW, "Set up WSJT-X"),
    ("wrong slice letter, no helpers for it", {"letter": "C"}, ROW, "nCAT for slice C"),
    ("outside the panadapter", {"centre": 14.2}, ROW, "outside WS Skim's panadapter"),
    ("WSJT-X for WS Skim not running", {"running": False, "with_link": True}, ROW, "not running"),
])
def test_every_own_pan_refusal_is_logged(monkeypatch, caplog, name, kw, row, text):
    app, lk, _sock = _own_pan_app(monkeypatch, **kw)
    if kw.get("running") is False:
        lk.last_seen = None
        app._skim_session.seen = False
        app._skim_autostart = False          # View → Flex Radio box unticked
    with caplog.at_level(logging.INFO, logger="ws_skim.wsjtx.click_to_work"):
        res = click_to_work.request(app, dict(row))
    assert res["ok"] is False and text in res["message"], name
    assert any("refused" in m and text in m for m in _lines(caplog)), name
    assert app.held == [], name              # nothing was tuned


def test_refusal_when_link_cannot_listen_is_logged(monkeypatch, caplog):
    app, lk, _sock = _own_pan_app(monkeypatch, with_link=False)
    monkeypatch.setattr(click_to_work, "link", lambda _app, create=True: None)
    with caplog.at_level(logging.INFO, logger="ws_skim.wsjtx.click_to_work"):
        res = click_to_work.request(app, dict(ROW))
    assert not res["ok"]
    assert any("refused" in m and "could not listen" in m for m in _lines(caplog))


def test_request_exception_is_logged_and_explained(monkeypatch, caplog):
    app, lk, _sock = _own_pan_app(monkeypatch)

    def boom(*_a, **_k):
        raise RuntimeError("radio exploded")

    app.radio_client.hold_slice = boom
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
        res = click_to_work.request(SimpleNamespace(radio_client=None), {"call": "", "freq_hz": 0})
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
