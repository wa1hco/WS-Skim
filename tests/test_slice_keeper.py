# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# Licensed under GPL-3.0-or-later.
"""WS Skim's slice goes back to the home dial when WSJT-X for WS Skim moves it
(on Dec 7, 2026 it jumped to 7.052 two milliseconds after reporting 7.074)."""
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from ws_skim.wsjtx import click_to_work
from ws_skim.sources import slice_keeper as sk
from ws_skim.wsjtx import wsjtx_udp as wu
from ws_skim.wsjtx.skim_link import SkimLink

from test_flex_owned_pan import OP_SLICE, FakeRadio, _touches_operator
from test_slice_home_dial import _eng, _start

ADDR = ("127.0.0.1", 40000)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class FakeTimer:
    made: list = []

    def __init__(self, delay, fn):
        self.delay, self.fn, self.daemon = delay, fn, False
        FakeTimer.made.append(self)

    def start(self):
        pass


def _status(dial, mode="FT8", **kw):
    return wu.build_status(dial, "WA1HCO", "FN42EV", mode, "WSJT-X - Skim", **kw)


class Rig:
    def __init__(self, hold=None, eng=None):
        FakeTimer.made = []
        self.radio = FakeRadio()
        self.eng = eng or _eng()
        self.o = _start(self.radio, self.eng)
        if hold is not None:
            self.o.hold_slice(hold)
        self.clk = Clock()
        self.lk = SkimLink(clock=self.clk, sock=object())
        self.app = SimpleNamespace(radio_client=SimpleNamespace(owned=self.o), _skim_link=self.lk,
                                   mode=getattr(self.eng, "mode", "FT8") or "FT8")
        self.keeper = sk.SliceKeeper(clock=self.clk, timer=FakeTimer)
        self.n0 = len(self.radio.cmds)

    def status(self, dial, **kw):
        self.lk.feed(_status(dial, **kw), ADDR)

    def dial(self, hz, mode="FT8", **kw):
        self.status(hz, mode=mode, **kw)
        return self.keeper.on_dial(self.app, hz, mode)

    def tunes(self):
        return [c for c in self.radio.cmds[self.n0:] if c.startswith("slice tune ")]


def test_wsjtx_jumps_to_7_052_slice_goes_back_to_7_074():
    r = Rig()
    assert r.dial(7_074_000) == "home"
    assert r.tunes() == []
    assert r.dial(7_052_000) == "tuned"
    assert r.tunes() == [f"slice tune {r.o.slice_id} 7.074000"]
    assert _touches_operator(r.radio.cmds[r.n0:]) == []


def test_within_500_hz_is_left_alone():
    r = Rig()
    assert r.dial(7_074_400) == "home"
    assert r.dial(7_073_600) == "home"
    assert r.tunes() == []
    assert r.dial(7_074_600) == "tuned"


def test_click_to_work_hold_is_respected():
    r = Rig(hold=7.0475)
    n = len(r.tunes())
    assert r.dial(7_047_500) == "hold"
    assert r.dial(7_052_000) == "hold"
    assert len(r.tunes()) == n          # only the hold's own tune


@pytest.mark.parametrize("kw", [{"tx_enabled": True}, {"transmitting": True},
                                {"tx_enabled": True, "transmitting": True}])
def test_nothing_is_sent_while_enable_tx_is_on_or_transmitting(kw):
    r = Rig()
    assert r.dial(7_052_000, **kw) == "busy"
    assert r.tunes() == []
    assert r.radio.cmds[r.n0:] == []


def test_never_tunes_a_slice_that_is_not_ours():
    r = Rig()
    r.o.slice_id = OP_SLICE
    assert r.dial(7_052_000) == "no target"
    assert [c for c in r.radio.cmds[r.n0:] if c.startswith("slice ")] == []


def test_no_wsjtx_slice_or_home_dial_does_nothing():
    r = Rig()
    r.app.radio_client = SimpleNamespace(owned=None)
    assert r.keeper.on_dial(r.app, 7_052_000) == "no slice"
    r2 = Rig()
    r2.o.home_dial_mhz = None
    assert r2.dial(7_052_000) == "no target"
    assert r2.tunes() == []


def test_rate_limited_then_rechecked_later():
    r = Rig()
    assert r.dial(7_052_000) == "tuned"
    r.clk.t += 0.3
    assert r.dial(7_050_000) == "rate limited"
    assert len(r.tunes()) == 1
    assert [t.delay for t in FakeTimer.made] == [sk.MIN_INTERVAL_S]
    r.clk.t += 1.0
    FakeTimer.made[0].fn()                              # the recheck sees WSJT-X still off
    assert len(r.tunes()) == 2 and r.tunes()[-1].endswith("7.074000")


def test_gives_up_with_a_warning_after_a_few_tries_in_a_row(caplog):
    r = Rig()
    results = []
    with caplog.at_level("WARNING"):
        for _ in range(sk.MAX_TRIES + 3):
            r.clk.t += 2.0
            results.append(r.dial(7_052_000))
    assert results[:sk.MAX_TRIES] == ["tuned"] * sk.MAX_TRIES
    assert set(results[sk.MAX_TRIES:]) == {"gave up"}
    assert len(r.tunes()) == sk.MAX_TRIES
    assert caplog.text.count("keeps leaving 7.074000 MHz") == 1


def test_gives_up_only_until_wsjtx_reports_home_again():
    r = Rig()
    for _ in range(sk.MAX_TRIES + 1):
        r.clk.t += 2.0
        r.dial(7_052_000)
    assert r.dial(7_074_000) == "home"
    r.clk.t += 2.0
    assert r.dial(7_030_000) == "tuned"


def test_a_later_independent_change_is_tried_again_after_a_minute():
    r = Rig()
    for _ in range(sk.MAX_TRIES + 1):
        r.clk.t += 2.0
        r.dial(7_052_000)
    r.clk.t += sk.RESET_S + 1
    assert r.dial(7_052_000) == "tuned"


def test_start_up_race_one_park_after_wsjtx_is_up():
    r = Rig()
    r.keeper.on_up(r.app)
    r.keeper.on_up(r.app)                               # one pending look, not two
    assert [t.delay for t in FakeTimer.made] == [sk.UP_DELAY_S]
    r.status(7_052_000)                                 # WSJT-X applied its own list
    r.clk.t += 1.5
    FakeTimer.made[0].fn()
    assert r.tunes() == [f"slice tune {r.o.slice_id} 7.074000"]


def test_start_up_look_does_nothing_when_wsjtx_is_already_home_or_busy_or_holding():
    r = Rig()
    r.status(7_074_000)
    r.keeper.on_up(r.app)
    FakeTimer.made[0].fn()
    assert r.tunes() == []
    r = Rig()
    r.status(7_052_000, tx_enabled=True)
    r.keeper.on_up(r.app)
    FakeTimer.made[0].fn()
    assert r.tunes() == []
    r = Rig(hold=7.0475)
    n = len(r.tunes())
    r.status(7_052_000)
    r.keeper.on_up(r.app)
    FakeTimer.made[0].fn()
    assert len(r.tunes()) == n


def test_start_up_look_before_any_status_does_not_guess_a_mode():
    # WSJT-X may come up in MSK144; with no Status yet, do not park to the FT8 dial.
    r = Rig()
    r.keeper.on_up(r.app)
    FakeTimer.made[0].fn()
    assert r.tunes() == []


def test_link_events_reach_the_keeper_through_click_to_work():
    r = Rig()
    r.app._slice_keeper = r.keeper
    r.lk.on_event = lambda kind, **kw: click_to_work._on_skim_event(r.app, kind, **kw)
    r.lk.feed(_status(7_074_000), ADDR)
    assert [t.delay for t in FakeTimer.made] == [sk.UP_DELAY_S]      # "up"
    r.clk.t += 2
    r.lk.feed(_status(7_052_000), ADDR)
    end = time.time() + 5
    while not r.tunes() and time.time() < end:
        time.sleep(0.02)
    assert r.tunes() == [f"slice tune {r.o.slice_id} 7.074000"]


def test_skim_link_says_up_once_and_again_after_a_close():
    seen = []
    lk = SkimLink(sock=object())
    lk.on_event = lambda kind, **kw: seen.append(kind)
    lk.feed(_status(7_074_000), ADDR)
    lk.feed(_status(7_074_000), ADDR)
    assert seen == ["up", "dial"]
    lk.feed(wu.build_close("WSJT-X - Skim"), ADDR)
    lk.feed(_status(7_074_000), ADDR)
    assert seen == ["up", "dial", "up"]


def test_msk144_on_6m_is_not_yanked_back_to_the_ft8_dial():
    """Jeff, Dec 7, 2026 (test.48 log): WSJT-X for WS Skim was on MSK144 at
    50.320 MHz while Skim's FT8 home was 50.313.  Re-parking must not pull it back."""
    r = Rig(eng=_eng(calling=50.313, along=True))
    assert r.o.home_dial_mhz == pytest.approx(50.313)
    assert r.dial(50_320_000, mode="MSK144") == "other mode"
    assert r.tunes() == []
    assert _touches_operator(r.radio.cmds[r.n0:]) == []


def test_startup_look_leaves_msk144_alone():
    r = Rig(eng=_eng(calling=50.313, along=True))
    r.status(50_320_000, mode="MSK144")
    r.keeper.on_up(r.app)
    FakeTimer.made[0].fn()
    assert r.tunes() == []


def test_jt65_is_left_alone_too():
    r = Rig()
    assert r.dial(7_076_000, mode="JT65") == "other mode"
    assert r.tunes() == []


def test_ft4_is_parked_to_the_ft4_pref_not_the_ft8_home(monkeypatch, tmp_path):
    from ws_skim.sources import flex_pan
    from test_wsjtx_freqlist import ini_text, JEFF
    p = tmp_path / "WSJT-X - Skim.ini"
    p.write_text(ini_text(JEFF))
    monkeypatch.setattr(flex_pan, "pref_ini_path", lambda: p)
    r = Rig()
    assert r.o.home_dial_mhz == pytest.approx(7.074)          # Skim itself is on FT8
    assert r.dial(7_074_000, mode="FT4") == "tuned"
    assert r.tunes() == [f"slice tune {r.o.slice_id} 7.047500"]

