# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""WSJT-X for WS Skim follows the letter of the slice WS Skim's own pan got.

Jeff, Dec 7, 2026: after a Flex restart with no active slices, "Pan is created
and slice a is assigned to pan and wstjx is not started".  With slice A of the
operator's present, Skim got slice B and WSJT-X started.  The auto-start
required Skim's slice letter to equal the letter saved by Set up WSJT-X (B).
"""
from __future__ import annotations

import json
import re
import sys
from types import SimpleNamespace

import pytest

from ws_skim.wsjtx import click_to_work, skim_wsjtx as sw

from test_flex_owned_pan import OP_PAN, OP_SLICE, FakeRadio, _owned
from test_skim_wsjtx import _link, _session

linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"),
                                reason="WSJT-X for WS Skim auto-start is Linux only")

HELPERS_A_B = [
    (10, ["/home/op/ham/nCAT/nCAT", "-station", "FLEX-8600M", "-slice", "A", "-listen", ":4532"]),
    (11, ["/home/op/ham/nCAT/nCAT", "-station", "FLEX-8600M", "-slice", "B", "-listen", ":4533"]),
    (12, ["/home/op/ham/nDAX/nDAX", "-station", "FLEX-8600M", "-slice", "A", "-daxch", "1",
          "-source", "flex.sliceA.rx", "-sink", "flex.tx"]),
    (13, ["/home/op/ham/nDAX/nDAX", "-station", "FLEX-8600M", "-slice", "B", "-daxch", "2",
          "-source", "flex.sliceB.rx", "-tx=false"]),
]
RUNNING_SKIM_WSJTX = (20, ["/usr/local/bin/wsjtx", "--rig-name", "Skim"])

SKIM_INI_B = """[Common]
DialFreq=24915000
Mode=FT8
[Configuration]
CATNetworkPort=localhost:4533
MyCall=WA1HCO
Rig=Hamlib NET rigctl
SoundInName=flex.sliceB.rx
SoundOutName=flex.tx
"""


class LetterRadio(FakeRadio):
    """A Flex that reports ``index_letter`` and gives a new slice the lowest
    free index, as measured (B while the operator's A exists)."""

    def __init__(self, slices=()):
        super().__init__(with_operator=False)
        self.pans[OP_PAN] = {"center": 7.074, "daxiq_channel": 1, "rxant": "RX_A"}
        for n in slices:
            self.slices[n] = {"pan": OP_PAN, "freq": 7.074, "tx": "1", "audio_mute": "0"}
        self.next_pan = 0x40000001
        self.dump()

    def dump(self):
        super().dump()
        for n in self.slices:
            self.emit(f"slice {n} in_use=1 index_letter={chr(ord('A') + n)}")


def _setup_files(letter="B", port=4533, dax=2):
    ini = sw.ini_path()
    ini.parent.mkdir(parents=True, exist_ok=True)
    ini.write_text(SKIM_INI_B.replace("4533", str(port)).replace("sliceB", f"slice{letter}"))
    rec = {"letter": letter, "cat_port": port, "dax_channel": dax,
           "rx_source": f"flex.slice{letter}.rx", "tx_sink": "flex.tx",
           "udp_group": "224.0.0.73", "udp_port": 2237}
    sw.save_record_dict(rec)
    return ini


class FakeOwnedRC:
    own_pan = True

    def __init__(self, owned):
        self.owned = owned
        self.held = []
        self.dax = []

    @property
    def own_slice_letter(self):
        return self.owned.slice_letter

    def set_dax_audio(self, ch, letter):
        self.dax.append((ch, letter))

    def hold_slice(self, mhz):
        self.held.append(mhz)


def _app(tmp_path, owned, monkeypatch, cmdlines):
    monkeypatch.setattr(click_to_work.sys, "platform", "linux")
    monkeypatch.setattr(sw, "find_helpers",
                        lambda letter, cmdlines_=None: _real_find(letter, cmdlines))
    # The "is WSJT-X for WS Skim running" check reads /proc: use the mock list.
    monkeypatch.setattr(sw, "_proc_cmdlines", lambda *a, **k: iter(cmdlines))
    rc = FakeOwnedRC(owned)
    lk, _clk, _sock = _link()
    s = _session(tmp_path, record={"set": True}, program="/usr/local/bin/wsjtx")
    app = SimpleNamespace(radio_client=rc, _skim_link=lk, _skim_session=s)
    return app, s


_real_find = sw.find_helpers


def _record():
    return json.loads(sw.record_path().read_text())


def _radio_cmds_on_other_slices(radio, ours):
    return [c for c in radio.cmds
            if re.match(r"(slice|stream) ", c) and not re.match(rf"slice (set|tune) {ours}\b", c)]


# ── the reported case ───────────────────────────────────────────────────────

@linux_only
def test_zero_slices_after_flex_restart_starts_wsjtx_on_slice_a(tmp_path, monkeypatch):
    radio = LetterRadio(slices=())                 # Flex restarted: no slices
    o = _owned(radio)
    o.create(50.270)
    assert o.slice_id == 0 and o.slice_letter == "A"
    ini = _setup_files("B", 4533, 2)               # set up earlier, for slice B
    app, s = _app(tmp_path, o, monkeypatch, HELPERS_A_B)

    click_to_work.apply_dax_audio(app)
    click_to_work.session_tick(app)

    assert [p.args for p in s.procs] == [["/usr/local/bin/wsjtx", "--rig-name", "Skim"]]
    text = ini.read_text()
    assert "CATNetworkPort=localhost:4532" in text and "SoundInName=flex.sliceA.rx" in text
    assert "MyCall=WA1HCO" in text                 # the operator's settings kept
    rec = _record()
    assert rec["letter"] == "A" and rec["cat_port"] == 4532 and rec["dax_channel"] == 1
    assert app.radio_client.dax[-1] == (1, "A")    # A's nDAX channel on our slice
    assert "WSJT-X for WS Skim now uses slice A" in s.note and "4532" in s.note
    # Nothing of the radio was changed except our own slice.
    assert _radio_cmds_on_other_slices(radio, o.slice_id) == []
    assert not any(re.search(r"\btx(=|\b)", c) or c.startswith("xmit") for c in radio.cmds)


@linux_only
def test_operator_slice_a_present_skim_gets_b_unchanged(tmp_path, monkeypatch):
    radio = LetterRadio(slices=(0,))               # the operator's slice A
    o = _owned(radio)
    o.create(50.270)
    assert o.slice_letter == "B"
    ini = _setup_files("B", 4533, 2)
    before = ini.read_text()
    app, s = _app(tmp_path, o, monkeypatch, HELPERS_A_B)
    click_to_work.session_tick(app)
    assert len(s.procs) == 1
    assert ini.read_text() == before and _record()["letter"] == "B"


@linux_only
def test_moves_back_to_b_when_the_operator_has_slice_a_again(tmp_path, monkeypatch):
    ini = _setup_files("A", 4532, 1)               # last session: Skim had slice A
    radio = LetterRadio(slices=(0,))
    o = _owned(radio)
    o.create(50.270)
    assert o.slice_letter == "B"
    app, s = _app(tmp_path, o, monkeypatch, HELPERS_A_B)
    click_to_work.apply_dax_audio(app)
    click_to_work.session_tick(app)
    assert len(s.procs) == 1
    assert "CATNetworkPort=localhost:4533" in ini.read_text()
    assert "SoundInName=flex.sliceB.rx" in ini.read_text()
    rec = _record()
    assert rec["letter"] == "B" and rec["cat_port"] == 4533 and rec["dax_channel"] == 2
    assert app.radio_client.dax[-1] == (2, "B")


@linux_only
def test_refuses_to_move_while_wsjtx_for_ws_skim_is_running(tmp_path, monkeypatch):
    radio = LetterRadio(slices=())
    o = _owned(radio)
    o.create(50.270)
    ini = _setup_files("B", 4533, 2)
    before = ini.read_text()
    app, s = _app(tmp_path, o, monkeypatch, HELPERS_A_B + [RUNNING_SKIM_WSJTX])
    click_to_work.apply_dax_audio(app)
    click_to_work.session_tick(app)
    assert s.procs == []                           # nothing new started
    assert ini.read_text() == before and _record()["letter"] == "B"
    assert app.radio_client.dax == []              # B's DAX channel not put on slice A
    assert "Close WSJT-X for WS Skim" in s.note
    res = click_to_work.request(app, {"call": "K1ABC", "mode": "FT8", "freq_hz": 50_276_000})
    assert res["ok"] is False and "Close WSJT-X for WS Skim" in res["message"]


@linux_only
def test_missing_helpers_for_the_new_letter_says_which(tmp_path, monkeypatch):
    radio = LetterRadio(slices=())
    o = _owned(radio)
    o.create(50.270)
    _setup_files("B", 4533, 2)
    only_b = [c for c in HELPERS_A_B if "B" in c[1]]
    app, s = _app(tmp_path, o, monkeypatch, only_b)
    click_to_work.session_tick(app)
    assert s.procs == [] and _record()["letter"] == "B"
    assert "nCAT for slice A" in s.note and "nDAX for slice A" in s.note


@linux_only
def test_missing_ini_refuses_and_writes_no_stub():
    rec_path = sw.record_path()
    sw.save_record_dict({"letter": "B", "cat_port": 4533})
    res = sw.follow_slice_letter("A", cmdlines=HELPERS_A_B, running=False)
    assert not res.ok and "Press Set up WSJT-X" in res.note
    assert not sw.ini_path().exists()
    assert json.loads(rec_path.read_text())["letter"] == "B"


# ── transmit hand-back wording ──────────────────────────────────────────────

def test_handback_note_when_there_never_was_another_slice():
    radio = LetterRadio(slices=())
    o = _owned(radio)
    o.create(24.912)
    radio.emit(f"slice {o.slice_id} tx=1")
    for st in ("TRANSMITTING", "READY"):
        radio.emit(f"interlock state={st}")
    assert o.handback_tx() is None
    assert not any(re.search(r"\btx=1", c) for c in radio.cmds)
    assert "no other slice" in o.handback_note and "gone" not in o.handback_note


def test_handback_note_when_the_earlier_slice_is_gone_still_says_gone():
    radio = FakeRadio()
    o = _owned(radio)
    o.create(24.912)
    radio.emit(f"slice {OP_SLICE} tx=1")
    from test_skim_wsjtx import _skim_sends, _tx_cmds
    _skim_sends(radio, o)
    radio.emit(f"slice {OP_SLICE} in_use=0")
    assert o.handback_tx() is None and _tx_cmds(radio) == []
    assert "gone" in o.handback_note
