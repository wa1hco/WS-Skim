# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# Licensed under GPL-3.0-or-later.
"""WS Skim's own slice sits on the mode's dial, not on the pan centre.

On 40 m with FT8 and FT4 the pan is centred between the two sub-bands
(7.0624 MHz) but the slice, and the WSJT-X that follows it, must stay on the
FT8 dial (7.074).  Checked at start-up (a restart), on a band or mode change,
after a click-to-work QSO, for 40 m, 20 m and 6 m with MSK144 alongside, and
with the rule that no slice but ours is ever tuned.
"""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from flexclient.client import FlexDAXIQ
from ws_skim.wsjtx import click_to_work
from ws_skim.sources import flex_pan
from ws_skim.wsjtx.skim_link import SkimLink

from test_flex_owned_pan import OP_SLICE, FakeRadio, _owned, _touches_operator

FS = 96_000


def _eng(mode="FT8", pm=("FT8", "FT4"), calling=7.074, along=False):
    return SimpleNamespace(mode=mode, period_modes=pm, source_mode="radio",
                           _flex_own_pan=True, _msk144_alongside=along,
                           calling_freq_mhz=calling, sample_rate=FS)


def _start(radio, eng, tmp_path=None):
    """What a restart does: the dial is known before the pan is created."""
    o = _owned(radio, tmp_path)
    o.home_dial_mhz = flex_pan.home_dial_mhz(eng)
    o.create(flex_pan.wanted_center_mhz(eng, FS))
    return o


def _slice_mhz(radio, o):
    return radio.slices[o.slice_id]["freq"]


def _tunes(radio):
    return [c for c in radio.cmds if c.startswith("slice tune ")]


# ── the dial the slice belongs on ────────────────────────────────────────────

def test_home_dial_is_the_modes_last_used_dial():
    assert flex_pan.home_dial_mhz(_eng()) == 7.074
    assert flex_pan.home_dial_mhz(_eng(mode="FT4", pm=("FT4",), calling=7.0475)) == 7.0475
    assert flex_pan.home_dial_mhz(_eng(calling=14.074)) == 14.074
    assert flex_pan.home_dial_mhz(_eng(mode="MSK144", pm=(), calling=50.260)) is None


# ── 40 m, 20 m, 6 m ──────────────────────────────────────────────────────────

def test_40m_pan_7_0624_slice_7_074():
    radio = FakeRadio()
    o = _start(radio, _eng())
    pan = o.pan_id
    assert radio.pans[pan]["center"] == pytest.approx(7.0624, abs=1e-4)
    assert _slice_mhz(radio, o) == pytest.approx(7.074)
    assert _touches_operator(radio.cmds) == []


def test_20m_pan_centre_and_slice_dial():
    radio = FakeRadio()
    o = _start(radio, _eng(calling=14.074, pm=("FT8", "FT4")))
    assert radio.pans[o.pan_id]["center"] == pytest.approx(14.071, abs=1e-4)
    assert _slice_mhz(radio, o) == pytest.approx(14.074)


def test_6m_with_msk144_alongside_slice_on_ft8_dial_50_313():
    e = _eng(calling=50.313, along=True)
    radio = FakeRadio()
    o = _start(radio, e)
    c = radio.pans[o.pan_id]["center"]
    assert 50.278 <= c <= 50.281                       # fitted for MSK144 + FT8 + FT4
    assert _slice_mhz(radio, o) == pytest.approx(50.313)
    assert abs(_slice_mhz(radio, o) - c) * 1000 <= o.HOLD_MAX_OFFSET_KHZ


def test_restart_puts_the_slice_back_without_any_click():
    # Yesterday's click-to-work hold is gone with the old process; the new one
    # parks on the dial straight away, never at the centre first.
    radio = FakeRadio()
    o = _start(radio, _eng())
    assert o.slice_hold_mhz is None
    assert _slice_mhz(radio, o) == pytest.approx(7.074)
    assert all(abs(float(c.split()[3]) - 7.074) < 1e-6 for c in _tunes(radio)[-1:])


def test_dial_too_far_from_the_centre_stays_at_the_centre_and_says_so(caplog):
    radio = FakeRadio()
    o = _owned(radio)
    o.home_dial_mhz = 7.200
    with caplog.at_level("WARNING"):
        o.create(7.0624)
    assert _slice_mhz(radio, o) == pytest.approx(7.0624)
    assert "more than 40 kHz" in caplog.text


# ── band and mode changes ────────────────────────────────────────────────────

def test_band_change_parks_on_the_new_dial_never_on_the_new_centre():
    radio = FakeRadio()
    o = _start(radio, _eng())
    n0 = len(radio.cmds)
    o.set_home_dial(14.074, tune=False)       # the dial first (what the worker does)
    o.steer(14.071)
    assert _slice_mhz(radio, o) == pytest.approx(14.074)
    new_tunes = [c for c in radio.cmds[n0:] if c.startswith("slice tune ")]
    assert [float(c.split()[3]) for c in new_tunes] == [pytest.approx(14.074)]


def test_mode_change_on_the_same_band_retunes_the_slice():
    radio = FakeRadio()
    o = _start(radio, _eng())
    assert o.set_home_dial(7.0475) is True            # FT4 only
    assert _slice_mhz(radio, o) == pytest.approx(7.0475)
    assert o.set_home_dial(7.0475) is False           # nothing changed, nothing sent


def test_click_hold_wins_then_a_band_change_lets_go():
    radio = FakeRadio()
    o = _start(radio, _eng())
    assert o.hold_slice(7.0475)
    assert _slice_mhz(radio, o) == pytest.approx(7.0475)
    o.set_home_dial(7.074)                               # no change, hold stays
    assert o.park_now("x") is False and _slice_mhz(radio, o) == pytest.approx(7.0475)
    o.set_home_dial(14.074, tune=False)
    o.steer(14.071)
    assert o.slice_hold_mhz is None
    assert _slice_mhz(radio, o) == pytest.approx(14.074)


# ── after a click-to-work QSO ────────────────────────────────────────────────

def test_after_a_qso_the_slice_returns_to_the_modes_dial():
    radio = FakeRadio()
    o = _start(radio, _eng())
    assert o.hold_slice(7.0475)                          # an FT4 station was clicked
    o.hold_slice(None)
    assert o.slice_hold_mhz is None
    assert _slice_mhz(radio, o) == pytest.approx(7.074)  # the dial, not the 7.0624 centre


class _FakeLink:
    def __init__(self):
        self.modes = []

    def set_mode(self, m):
        self.modes.append(m)


def test_logged_qso_event_releases_hold_and_resets_wsjtx_mode(caplog):
    radio = FakeRadio()
    o = _start(radio, _eng())
    o.hold_slice(7.0475)
    rc = SimpleNamespace(owned=o, hold_slice=o.hold_slice)
    app = SimpleNamespace(radio_client=rc, mode="FT8", _skim_link=_FakeLink())
    with caplog.at_level("INFO"):
        click_to_work._on_skim_event(app, "logged", call="EX7CQ")
    assert _slice_mhz(radio, o) == pytest.approx(7.074)
    assert app._skim_link.modes == ["FT8"]
    assert "EX7CQ logged" in caplog.text


def test_dial_event_logs_pan_centre_hold_and_wsjtx_dial(caplog):
    radio = FakeRadio()
    o = _start(radio, _eng())
    app = SimpleNamespace(radio_client=SimpleNamespace(owned=o), mode="FT8")
    with caplog.at_level("INFO"):
        click_to_work._on_skim_event(app, "dial", dial_hz=7074000, mode="FT8")
    t = caplog.text
    assert "dial 7.074000 MHz" in t and "pan centre 7.0623" in t
    assert "hold none" in t and "mode dial 7.074000" in t


def _status(dial):
    from ws_skim.wsjtx import wsjtx_udp as wu
    return wu.build_status(dial, "WA1HCO", "FN42EV", "FT8", "WSJT-X - Skim")


def _qso_logged(call):
    import struct
    from ws_skim.wsjtx import wsjtx_udp as wu
    return (wu.header(wu.MSG_QSO_LOGGED, "WSJT-X - Skim", wu.SCHEMA)
            + struct.pack(">qIB", 2461000, 0, 1)          # QDateTime (UTC)
            + wu.pack_utf8(call) + wu.pack_utf8("KO50") + wu.pack_u64(7074000)
            + wu.pack_utf8("FT8"))


def test_skim_link_reports_dial_changes_once_and_logged_qsos():
    seen = []
    lk = SkimLink(sock=object())
    lk.on_event = lambda kind, **kw: seen.append((kind, kw))
    addr = ("127.0.0.1", 40000)
    lk.feed(_status(7074000), addr)
    lk.feed(_status(7074000), addr)
    assert seen == [("up", {}), ("dial", {"dial_hz": 7074000, "mode": "FT8"})]
    lk.feed(_status(7047500), addr)
    assert seen[-1][1]["dial_hz"] == 7047500
    seen.clear()
    lk.feed(_qso_logged("EX7CQ"), addr)
    assert seen == [("logged", {"call": "EX7CQ"})]


def test_set_mode_sends_only_a_mode_configure_and_never_while_busy():
    lk = SkimLink(sock=object())
    lk._tx = object()
    sent = []
    lk._send = lambda data: sent.append(data) or True
    addr = ("127.0.0.1", 40000)
    def st(**kw):
        from ws_skim.wsjtx import wsjtx_udp as wu
        return wu.build_status(7047500, "WA1HCO", "FN42EV", "FT4", "WSJT-X - Skim", **kw)
    lk.feed(st(), addr)
    assert lk.set_mode("FT8") == "FT8" and len(sent) == 1
    lk.feed(st(tx_enabled=True), addr)
    assert lk.set_mode("FT8") == "" and len(sent) == 1       # Enable Tx on: left alone
    lk.feed(_status(7074000), addr)
    assert lk.set_mode("FT8") == "" and len(sent) == 1       # already FT8


# ── only our slice, ever ─────────────────────────────────────────────────────

def test_never_tunes_a_slice_that_is_not_ours():
    radio = FakeRadio()
    o = _start(radio, _eng())
    o.slice_id = OP_SLICE                     # pretend the id points at the operator's slice A
    n0 = len(radio.cmds)
    o.steer(14.071)
    o.hold_slice(7.074)
    o.hold_slice(None)
    o.set_home_dial(7.0475)
    o.park_now("x")
    assert [c for c in radio.cmds[n0:] if c.startswith("slice ")] == []
    assert radio.slices[OP_SLICE]["freq"] == pytest.approx(7.074)
    assert _touches_operator(radio.cmds[n0:]) == []


def test_never_tunes_on_an_empty_snapshot():
    radio = FakeRadio()
    o = _start(radio, _eng())
    with o.state.lock:
        o.state.pans.clear()
    n0 = len(radio.cmds)
    assert o._tune_slice(7.074, "x") is False
    assert not any(c.startswith("slice tune") for c in radio.cmds[n0:])


# ── the client's worker applies dial before centre ───────────────────────────

def _client_with(radio, o, eng):
    cl = FlexDAXIQ(own_pan=True)
    cl.owned = o
    cl._dax_setup = SimpleNamespace(pan_frequency_mhz=None, pan_bandwidth_hz=None)
    o.start_stream(FS)
    return cl


def _run_worker(cl, seconds=1.2):
    t = threading.Thread(target=cl._owned_loop, daemon=True)
    t.start()
    time.sleep(seconds)
    cl._owned_stop.set()
    cl._owned_wake.set()
    t.join(3)


def test_worker_band_change_parks_on_the_new_dial_only():
    radio = FakeRadio()
    e = _eng()
    o = _start(radio, e)
    cl = _client_with(radio, o, e)
    n0 = len(radio.cmds)
    e.calling_freq_mhz = 14.074
    cl.set_home_dial(flex_pan.home_dial_mhz(e))
    cl.retune(flex_pan.wanted_center_mhz(e, FS))
    _run_worker(cl)
    tunes = [float(c.split()[3]) for c in radio.cmds[n0:] if c.startswith("slice tune ")]
    assert tunes and all(abs(f - 14.074) < 1e-6 for f in tunes), tunes
    assert radio.pans[o.pan_id]["center"] == pytest.approx(14.071, abs=1e-4)


def test_worker_mode_change_retunes_without_moving_the_pan():
    radio = FakeRadio()
    e = _eng()
    o = _start(radio, e)
    cl = _client_with(radio, o, e)
    centre = radio.pans[o.pan_id]["center"]
    cl.set_home_dial(7.0475)
    _run_worker(cl)
    assert _slice_mhz(radio, o) == pytest.approx(7.0475)
    assert radio.pans[o.pan_id]["center"] == centre


def test_reconcile_gives_the_client_the_dial_before_the_centre():
    order = []

    class RC:
        own_pan = True
        wanted_rate = FS
        wanted_center_mhz = None
        wanted_home_mhz = None

        def set_target_rate(self, r): self.wanted_rate = r

        def set_home_dial(self, d):
            order.append("dial"); self.wanted_home_mhz = d

        def retune(self, c):
            order.append("centre"); self.wanted_center_mhz = c

    e = _eng(); e.radio_client = RC()
    flex_pan.reconcile(e)
    assert order == ["dial", "centre"]
    assert e.radio_client.wanted_home_mhz == 7.074
    assert 7.0507 < e.radio_client.wanted_center_mhz < 7.074
    order.clear()
    flex_pan.reconcile(e)                                  # nothing changed: nothing sent
    assert order == []
