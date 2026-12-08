"""Roster click-to-work: the DX grid, the Audio column and a station that never calls CQ.

Regression for VP2MAA on 2026-12-08: a DX operator answering a pile-up never sends
CQ (or its own grid), so the click set DX Call only, then waited 150 s for a CQ that
never came.  Fake sockets and a fake roster session only.
"""
from __future__ import annotations

import logging
from types import SimpleNamespace

from ws_skim.needed.adif import Qso
from ws_skim.roster.model import RosterSession
from ws_skim.roster.server import STATIC
from ws_skim.wsjtx import click_to_work, skim_session, wsjtx_udp as wu
from ws_skim.wsjtx.skim_link import SkimLink

from test_skim_wsjtx import Clock, FakeSock, WSJTX, _decode, _status

T0 = 1_700_000_000.0
REC = {"letter": "B", "udp_group": "224.0.0.73", "udp_port": 2237}
# What the roster sent for VP2MAA: no grid, FT8 at 10.136712 MHz.
VP2MAA = {"call": "VP2MAA", "mode": "FT8", "freq_hz": 10_136_712, "band": "30m", "grid": None}


def _session(**kw):
    return RosterSession(my_call="N1ABC", my_grid="FN42", log_path="", ttl=300, **kw)


def _add(sess, msg, *, t=T0, khz=14074.5, mode="FT8", df=500):
    return sess.decodes.add_decode(epoch=t, utc_time="00:00:00", mode=mode, radio_khz=khz,
                                   df_hz=df, message=msg, snr=-10, now=t)


# ── where a grid can come from ─────────────────────────────────────────────

def test_known_grid_prefers_the_roster_then_decodes_then_the_log():
    sess = _session()
    assert sess.known_grid("K1ABC") == ("", "")
    sess.log.load([Qso(id="1", call="K1ABC", band="20m", grid="FN31"),
                   Qso(id="2", call="K1ABC", band="40m", grid="FN32"),
                   Qso(id="3", call="K1ABC", band="40m")],      # no grid: skipped
                  path="x.adi", label="x", why="")
    assert sess.known_grid("k1abc") == ("FN32", "the log")      # newest QSO that has a grid
    # An older decode that has left the roster beats the log.
    _add(sess, "CQ K1ABC FN20", t=T0)
    sess._entries.clear()
    assert sess.known_grid("K1ABC") == ("FN20", "an earlier decode")
    # A live roster row beats both.
    _add(sess, "CQ K1ABC FN21", t=T0 + 15)
    assert sess.known_grid("K1ABC") == ("FN21", "the roster")


def test_known_grid_never_guesses_from_another_call():
    sess = _session()
    _add(sess, "K1ABC W9XYZ EN52")          # the grid belongs to W9XYZ, not K1ABC
    assert sess.known_grid("K1ABC") == ("", "")
    assert sess.known_grid("W9XYZ")[0] == "EN52"


def _own_pan_app(monkeypatch, sess=None):
    monkeypatch.setattr(click_to_work, "load_record", lambda: REC)
    rc = SimpleNamespace(
        owned=SimpleNamespace(target_center_mhz=10.136, HOLD_MAX_OFFSET_KHZ=40.0),
        own_pan=True, own_slice_letter="B", hold_slice=lambda mhz: None)
    clk, sock = Clock(), FakeSock()
    lk = SkimLink(clock=clk, sock=sock)
    lk.feed(_status(mode="FT8"), WSJTX)
    app = SimpleNamespace(radio_client=rc, _skim_link=lk, _roster_session=sess)
    app._skim_session = skim_session.SkimSession(running=lambda: True, record_loader=lambda: REC)
    sock.sent.clear()
    return app, lk, clk, sock


def _configure(sock):
    return [wu.parse(d) for d, _a in sock.sent if wu.parse(d)["type"] == wu.MSG_CONFIGURE][0]


def test_click_fills_the_grid_from_an_earlier_decode_when_the_row_has_none(monkeypatch, caplog):
    sess = _session()
    _add(sess, "CQ VP2MAA FK68", khz=10136.7, t=T0)
    sess._entries.clear()                                     # row gone, history kept
    app, lk, clk, sock = _own_pan_app(monkeypatch, sess)
    with caplog.at_level(logging.INFO, logger="ws_skim.wsjtx.click_to_work"):
        res = click_to_work.request(app, dict(VP2MAA))
    assert res["ok"]
    assert _configure(sock)["dx_grid"] == "FK68"
    assert any("row has no grid; using FK68 from an earlier decode" in r.getMessage()
               for r in caplog.records)


def test_click_without_any_known_grid_sends_none_and_says_nothing_false(monkeypatch):
    app, lk, clk, sock = _own_pan_app(monkeypatch, _session())
    assert click_to_work.request(app, dict(VP2MAA))["ok"]
    assert not _configure(sock)["dx_grid"]


def test_the_rows_own_grid_is_used_as_before(monkeypatch):
    app, lk, clk, sock = _own_pan_app(monkeypatch, _session())
    assert click_to_work.request(app, {**VP2MAA, "grid": "FK68"})["ok"]
    assert _configure(sock)["dx_grid"] == "FK68"


# ── VP2MAA: no CQ, no grid ─────────────────────────────────────────────────

def test_vp2maa_click_selects_the_station_from_its_answer_to_a_caller(monkeypatch):
    """The decode WSJT-X had at the click (ALL.TXT 054930-055030 UTC): '<...> VP2MAA -13'."""
    app, lk, clk, sock = _own_pan_app(monkeypatch)
    lk.feed(_decode("7X2KF VP2MAA -13", t=53_370_000, df=712, snr=11), WSJTX)
    lk.feed(_decode("<...> VP2MAA -13", t=53_430_000, df=712, snr=6), WSJTX)
    res = click_to_work.request(app, dict(VP2MAA))
    assert res["ok"]
    types = [wu.parse(d)["type"] for d, _a in sock.sent]
    assert types == [wu.MSG_CONFIGURE, wu.MSG_REPLY]
    reply = wu.parse(sock.sent[1][0])
    assert reply["message"] == "<...> VP2MAA -13" and reply["delta_frequency"] == 712
    assert lk.pending is None
    # The page is told the truth: WSJT-X selected it, but Enable Tx is the operator's.
    assert "has not sent CQ" in res["message"] and "Enable Tx" in res["message"]


def test_vp2maa_click_waits_when_nothing_is_decoded_yet_then_selects(monkeypatch):
    app, lk, clk, sock = _own_pan_app(monkeypatch)
    assert click_to_work.request(app, dict(VP2MAA))["ok"]
    assert lk.pending["call"] == "VP2MAA"
    sock.sent.clear()
    clk.t += 20
    lk.feed(_decode("HK1E VP2MAA R+07", t=53_490_000, df=712), WSJTX)
    assert [wu.parse(d)["type"] for d, _a in sock.sent] == [wu.MSG_REPLY]
    assert lk.pending is None


# ── Audio column ───────────────────────────────────────────────────────────

def test_snapshot_carries_the_audio_offset_of_each_decode():
    sess = _session()
    _add(sess, "CQ K1ABC FN42", khz=10136.712, df=712)
    _add(sess, "CQ W9XYZ EN52", khz=14074.9, t=T0 + 1, df=900)
    cands = {c["call"]: c for c in sess.snapshot(now=T0 + 5)["roster"]["candidates"]}
    assert cands["K1ABC"]["audio_hz"] == 712 and cands["W9XYZ"]["audio_hz"] == 900


def test_snapshot_audio_is_none_when_the_decode_has_no_offset():
    sess = _session()
    sess.decodes.add_decode(epoch=T0, utc_time="00:00:00", mode="FT8", radio_khz=14074.5,
                            df_hz=None, message="CQ K1ABC FN42", snr=-10, now=T0)
    assert sess.snapshot(now=T0 + 5)["roster"]["candidates"][0]["audio_hz"] is None


def test_audio_column_is_optional_has_a_tooltip_and_shows_a_number():
    js = (STATIC / "roster.js").read_text()
    col = js[js.index('{key:"audio_hz"'):js.index('{key:"az"')]
    assert 'label:"Audio"' in col and "hint:" in col and "num:1" in col
    default = js[js.index("const ROS_COLS_DEFAULT"):].split("\n", 1)[0]
    assert "audio_hz" not in default                         # off until the operator ticks it
    fn = js[js.index("function rosAudio"):js.index("function rosAzDx")]
    assert 'title="' in fn and "c.audio_hz" in fn            # a number, with a tooltip
