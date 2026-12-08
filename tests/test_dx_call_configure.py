"""A double-click puts the call into WSJT-X's DX Call at once.

The Reply that selects the station goes out for the best decode WSJT-X has of it:
a CQ / QRZ first, then a 73 / RR73, then any other message from it (a DX operator
who only answers callers never sends CQ).  Fake sockets only.
"""
from __future__ import annotations

import logging
import threading
from types import SimpleNamespace

import pytest

from ws_skim.wsjtx import click_to_work, skim_session, wsjtx_udp as wu
from ws_skim.wsjtx.operator_link import OperatorLink
from ws_skim.roster.model import RosterSession
from ws_skim.wsjtx.skim_link import SkimLink, is_reply_target, valid_grid

from test_skim_wsjtx import Clock, FakeSock, WSJTX, _decode, _status

REC = {"letter": "B", "udp_group": "224.0.0.73", "udp_port": 2237}
ROW = {"call": "EX7CQ", "mode": "FT8", "freq_hz": 7_075_876, "band": "40m", "grid": "MN72"}


def _types(sock):
    return [wu.parse(d)["type"] for d, _a in sock.sent]


def _configure_msgs(sock):
    return [wu.parse(d) for d, _a in sock.sent if wu.parse(d)["type"] == wu.MSG_CONFIGURE]


# ── the Configure payload ──────────────────────────────────────────────────

def test_configure_carries_dx_call_grid_and_generate_messages():
    msg = wu.parse(wu.build_configure("WSJT-X - Skim", rx_df=1876, dx_call="EX7CQ",
                                      dx_grid="MN72", generate_messages=True))
    assert msg["type"] == wu.MSG_CONFIGURE
    assert (msg["dx_call"], msg["dx_grid"], msg["generate_messages"], msg["rx_df"]) == \
        ("EX7CQ", "MN72", True, 1876)
    assert not msg["mode"]


def test_configure_defaults_change_nothing_else():
    msg = wu.parse(wu.build_configure("WSJT-X - Skim", rx_df=10))
    assert not msg["dx_call"] and not msg["dx_grid"] and msg["generate_messages"] is False


def test_configure_has_no_way_to_turn_tx_on():
    """The message has no Enable Tx field: its encoding ends at Generate Messages."""
    raw = wu.build_configure("x", dx_call="K1ABC", generate_messages=True)
    assert raw.endswith(b"\x01")                       # Generate Messages, then the end
    assert wu.parse(raw).get("tx_enabled") in (None, False)


def test_grid_validation():
    assert valid_grid("mn72") == "MN72" and valid_grid("FN42ab") == "FN42AB"
    assert valid_grid("RR73") is None and valid_grid("") is None and valid_grid(None) is None
    assert valid_grid("ZZ99") is None


# ── own-pan WSJT-X for WS Skim ─────────────────────────────────────────────

def _link():
    clk, sock = Clock(), FakeSock()
    lk = SkimLink(clock=clk, sock=sock)
    lk.feed(_status(mode="FT8"), WSJTX)
    return lk, clk, sock


def test_work_sets_dx_call_before_any_decode_and_does_not_enable_tx(caplog):
    lk, clk, sock = _link()
    with caplog.at_level(logging.INFO, logger="ws_skim.wsjtx.skim_link"):
        msg = lk.work("EX7CQ", "FT8", 1876, "MN72")
    assert msg == "DX Call set to EX7CQ; selecting it as soon as WSJT-X hears it."
    assert _types(sock) == [wu.MSG_CONFIGURE]                # no Reply, nothing else
    c = _configure_msgs(sock)[0]
    assert (c["dx_call"], c["dx_grid"], c["rx_df"], c["generate_messages"]) == \
        ("EX7CQ", "MN72", 1876, True)
    assert lk.pending["call"] == "EX7CQ"
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "sent Configure" in text and "DX Call EX7CQ" in text and "Tx not touched" in text
    assert "waiting for WSJT-X for WS Skim to decode it" in text


def test_a_station_that_never_sends_cq_is_still_selected(caplog):
    """VP2MAA case: a DX operator only answers callers, so no CQ ever arrives."""
    lk, clk, sock = _link()
    lk.work("EX7CQ", "FT8", 1876)
    sock.sent.clear()
    clk.t += 5
    with caplog.at_level(logging.INFO, logger="ws_skim.wsjtx.skim_link"):
        lk.feed(_decode("SV5ADM EX7CQ -15", t=16000, df=712), WSJTX)   # EX7CQ answering someone
    assert _types(sock) == [wu.MSG_REPLY]
    r = wu.parse(sock.sent[0][0])
    assert r["message"] == "SV5ADM EX7CQ -15" and r["delta_frequency"] == 712
    assert lk.pending is None
    assert "answering SV5ADM" in lk.last_event and "has not sent CQ" in lk.last_event
    assert "Turn it on when you are ready" in lk.last_event
    assert "rank 1" in " ".join(r.getMessage() for r in caplog.records)


def test_a_cq_beats_a_73_beats_a_report():
    lk, clk, sock = _link()
    lk.feed(_decode("W9XYZ EX7CQ -10", t=1000), WSJTX)
    lk.feed(_decode("W9XYZ EX7CQ RR73", t=16000), WSJTX)
    lk.work("EX7CQ", "FT8")
    assert [wu.parse(d)["message"] for d, _a in sock.sent if wu.parse(d)["type"] == wu.MSG_REPLY] \
        == ["W9XYZ EX7CQ RR73"]
    lk, clk, sock = _link()
    lk.feed(_decode("W9XYZ EX7CQ RR73", t=1000), WSJTX)
    lk.feed(_decode("CQ EX7CQ MN72", t=16000), WSJTX)
    lk.feed(_decode("W9XYZ EX7CQ -10", t=31000), WSJTX)
    lk.work("EX7CQ", "FT8")
    assert [wu.parse(d)["message"] for d, _a in sock.sent if wu.parse(d)["type"] == wu.MSG_REPLY] \
        == ["CQ EX7CQ MN72"]


def test_only_the_stations_own_messages_are_answered():
    lk, clk, sock = _link()
    lk.work("EX7CQ", "FT8", 1876)
    sock.sent.clear()
    lk.feed(_decode("EX7CQ SV5ADM -15"), WSJTX)           # someone calling EX7CQ
    lk.feed(_decode("W9XYZ K1ABC RR73"), WSJTX)           # unrelated
    assert sock.sent == [] and lk.pending is not None


def test_no_reply_goes_out_once_the_operator_has_enabled_tx(caplog):
    """A late decode must not switch a QSO the operator started meanwhile."""
    lk, clk, sock = _link()
    lk.work("EX7CQ", "FT8", 1876)
    sock.sent.clear()
    lk.feed(_status(mode="FT8", txen=True, dx="W1AW"), WSJTX)
    with caplog.at_level(logging.INFO, logger="ws_skim.wsjtx.skim_link"):
        lk.feed(_decode("CQ EX7CQ MN72"), WSJTX)
    assert wu.MSG_REPLY not in _types(sock)
    assert lk.pending is None and "not selected" in lk.last_event
    assert "not sending the Reply" in " ".join(r.getMessage() for r in caplog.records)


def test_grid_comes_from_a_decode_when_the_row_has_none():
    lk, clk, sock = _link()
    lk.feed(_decode("CQ EX7CQ MN72", t=1000), WSJTX)      # old CQ, too old to answer
    clk.t += 300
    lk.feed(_status(mode="FT8"), WSJTX)                   # still running
    lk.work("EX7CQ", "FT8", 1876)                         # no grid from the roster
    c = _configure_msgs(sock)[0]
    assert c["dx_grid"] == "MN72"


def test_qrz_counts_as_a_target_and_other_messages_do_not():
    assert is_reply_target("CQ K1ABC FN42") and is_reply_target("CQ DX K1ABC FN42")
    assert is_reply_target("QRZ K1ABC FN42") and is_reply_target("cq k1abc")
    assert not is_reply_target("W9XYZ K1ABC RR73") and not is_reply_target("W9XYZ K1ABC -10")
    assert not is_reply_target("") and not is_reply_target("K1ABC W9XYZ 73")


def test_a_fresh_cq_is_answered_at_once_after_the_configure():
    lk, clk, sock = _link()
    lk.feed(_decode("CQ EX7CQ MN72", t=16000), WSJTX)
    clk.t += 1
    msg = lk.work("EX7CQ", "FT8", 1876, "MN72")
    assert _types(sock) == [wu.MSG_CONFIGURE, wu.MSG_REPLY]
    assert "WSJT-X for WS Skim is calling EX7CQ" in msg


def test_giving_up_keeps_dx_call_and_says_so(caplog):
    lk, clk, sock = _link()
    lk.work("EX7CQ", "FT8", 1876)
    clk.t += 200
    with caplog.at_level(logging.INFO, logger="ws_skim.wsjtx.skim_link"):
        lk.tick()
    assert lk.pending is None
    assert "DX Call is still EX7CQ" in lk.last_event
    assert "gave up" in " ".join(r.getMessage() for r in caplog.records)


# ── busy refusal on the own-pan path ───────────────────────────────────────

def _own_pan_app(monkeypatch, status):
    monkeypatch.setattr(click_to_work, "load_record", lambda: REC)
    held = []
    rc = SimpleNamespace(
        owned=SimpleNamespace(target_center_mhz=7.074, HOLD_MAX_OFFSET_KHZ=40.0),
        own_pan=True, own_slice_letter="B", hold_slice=held.append)
    app = SimpleNamespace(radio_client=rc, held=held)
    lk, clk, sock = _link()
    lk.feed(status, WSJTX)
    app._skim_link = lk
    app._skim_session = skim_session.SkimSession(running=lambda: True, record_loader=lambda: REC)
    sock.sent.clear()
    return app, lk, sock


@pytest.mark.parametrize("status, text", [
    (_status(mode="FT8", txen=True, dx="W1AW"), "Enable Tx is on in WSJT-X for WS Skim"),
    (_status(mode="FT8", tx=True, txen=True, dx="W1AW"), "is transmitting"),
])
def test_own_pan_refuses_while_enable_tx_is_on_or_transmitting(monkeypatch, caplog, status, text):
    app, lk, sock = _own_pan_app(monkeypatch, status)
    with caplog.at_level(logging.INFO, logger="ws_skim.wsjtx.click_to_work"):
        res = click_to_work.request(app, dict(ROW))
    assert res["ok"] is False and text in res["message"]
    assert sock.sent == []                    # nothing sent to WSJT-X
    assert app.held == []                     # the slice did not move
    assert any("refused" in r.getMessage() and text in r.getMessage() for r in caplog.records)


def test_own_pan_double_click_sends_configure_with_the_rows_grid(monkeypatch):
    app, lk, sock = _own_pan_app(monkeypatch, _status(mode="FT8"))
    res = click_to_work.request(app, dict(ROW))
    assert res["ok"] and "DX Call set to EX7CQ" in res["message"]
    c = _configure_msgs(sock)[0]
    assert c["dx_call"] == "EX7CQ" and c["dx_grid"] == "MN72" and c["generate_messages"] is True
    assert wu.MSG_REPLY not in _types(sock)
    assert app.held == [7.074]


def test_assumed_or_bogus_grid_is_not_sent(monkeypatch):
    for row in ({**ROW, "grid_assumed": True}, {**ROW, "grid": "RR73"}, {**ROW, "grid": None}):
        app, lk, sock = _own_pan_app(monkeypatch, _status(mode="FT8"))
        assert click_to_work.request(app, row)["ok"]
        assert _configure_msgs(sock)[0]["dx_grid"] in (None, "")


# ── the operator's WSJT-X gets the same treatment ──────────────────────────

def test_operator_work_sets_dx_call_and_waits_for_a_cq():
    clk, sock = Clock(), FakeSock()
    lk = OperatorLink(clock=clk, sock=sock)
    mid = "WSJT-X - flex"
    lk.feed(_status(mode="FT8", mid=mid), WSJTX)
    msg = lk.work(mid, "k1abc", "FT8", 1200, grid="FN42")
    assert msg == "DX Call set to K1ABC; selecting it as soon as WSJT-X hears it."
    c = _configure_msgs(sock)[0]
    assert (c["dx_call"], c["dx_grid"], c["generate_messages"]) == ("K1ABC", "FN42", True)
    sock.sent.clear()
    lk.feed(_decode("W9XYZ N0CALL RR73", mid=mid), WSJTX)      # not from K1ABC
    assert sock.sent == [] and lk.pending is not None
    lk.feed(_decode("CQ K1ABC FN42", mid=mid), WSJTX)
    assert _types(sock) == [wu.MSG_REPLY] and lk.pending is None


# ── roster snapshot under concurrent decodes ───────────────────────────────

def test_snapshot_survives_decodes_arriving_on_other_threads():
    sess = RosterSession(my_call="N1ABC", my_grid="FN42", log_path="", ttl=3600)
    stop, errors = threading.Event(), []

    def feeder(base):
        i = 0
        while not stop.is_set() and i < 400:      # a few hundred stations each, then stop
            i += 1
            call = f"K{base}{chr(65 + i % 26)}{chr(65 + (i // 26) % 26)}{chr(65 + (i // 676) % 26)}"
            sess.decodes.add_decode(epoch=1_700_000_000.0 + i, utc_time="00:00:00", mode="FT8",
                                    radio_khz=14075.0 + (i % 50) / 10, message=f"CQ {call} FN{i % 90:02d}",
                                    snr=-10, now=1_700_000_000.0 + i)

    threads = [threading.Thread(target=feeder, args=(b,), daemon=True) for b in range(4)]
    for t in threads:
        t.start()
    try:
        for _ in range(25):
            try:
                sess.snapshot(now=1_700_000_000.0 + 100)
            except RuntimeError as exc:           # "dictionary changed size during iteration"
                errors.append(exc)
    finally:
        stop.set()
        for t in threads:
            t.join(5)
    assert errors == []
    assert sess.snapshot(now=1_700_000_000.0 + 100)["roster"]["count"] > 0


def test_operator_link_selects_a_station_that_only_answers_callers_and_uses_decode_grid():
    clk, sock = Clock(), FakeSock()
    lk = OperatorLink(clock=clk, sock=sock)
    mid = "WSJT-X - flex"
    lk.feed(_status(mode="FT8", mid=mid), WSJTX)
    lk.feed(_decode("CQ K1ABC FN42", mid=mid, t=1000), WSJTX)     # too old to answer, has a grid
    clk.t += 300
    lk.feed(_status(mode="FT8", mid=mid), WSJTX)
    lk.work(mid, "K1ABC", "FT8", 712)                             # the row had no grid
    assert _configure_msgs(sock)[0]["dx_grid"] == "FN42"
    sock.sent.clear()
    lk.feed(_decode("W9XYZ K1ABC -13", mid=mid, df=712), WSJTX)
    assert _types(sock) == [wu.MSG_REPLY] and lk.pending is None
    assert "has not sent CQ" in lk.last_event
    # ... and never while the operator has Enable Tx on.
    lk.work(mid, "K1ABC", "FT8", 712)
    sock.sent.clear()
    lk.feed(_status(mode="FT8", txen=True, dx="W1AW", mid=mid), WSJTX)
    lk.feed(_decode("W9XYZ K1ABC RR73", mid=mid, df=712, t=2000), WSJTX)
    assert sock.sent == [] and lk.pending is None
