# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""Decodes restored from decodes.jsonl at start-up must not become live roster rows.

Jeff's report: starting WS Skim in MSK144 mode showed bogus calls aged a few
seconds, after every restart, until the mode was changed.  Cause: the restore
fed old decodes to the roster stamped with this launch's clock.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from types import SimpleNamespace

from ws_skim.gui.captures import _restore_decode_history
from ws_skim.roster import RosterSession


def _line(when: float, msg: str) -> str:
    ts = datetime.fromtimestamp(when, timezone.utc).strftime("%Y-%m-%d_%H:%M:%S.%f")
    return json.dumps({"timestamp": ts, "message": msg, "radio_khz": 50260.0,
                       "jt9_snr_db": -3, "mode": "MSK144"}) + "\n"


def _session(tmp_path):
    return RosterSession(my_call="N1ABC", my_grid="FN42", log_path="", ttl=300)


def test_restore_fills_history_but_not_the_live_roster(tmp_path, monkeypatch):
    monkeypatch.setenv("WS_SKIM_OUTPUT_DIR", str(tmp_path))
    now = time.time()
    (tmp_path / "decodes.jsonl").write_text(
        _line(now - 86400, "CQ K1ABC FN42") + _line(now - 3 * 86400, "CQ W9XYZ EN52"))
    sess = _session(tmp_path)
    eng = SimpleNamespace(decode_panel=sess.decodes, calling_freq_mhz=50.260)
    _restore_decode_history(eng, n=200)

    assert len(sess.decodes) == 2                       # right-click history kept
    snap = sess.snapshot(now=now)
    assert snap["roster"]["candidates"] == []                      # nothing "heard" just now


def test_live_decode_after_restore_is_still_a_roster_row(tmp_path, monkeypatch):
    monkeypatch.setenv("WS_SKIM_OUTPUT_DIR", str(tmp_path))
    now = time.time()
    (tmp_path / "decodes.jsonl").write_text(_line(now - 60, "CQ K1ABC FN42"))
    sess = _session(tmp_path)
    eng = SimpleNamespace(decode_panel=sess.decodes, calling_freq_mhz=50.260)
    _restore_decode_history(eng, n=200)
    sess.decodes.add_decode(epoch=now, utc_time="12:00:00", mode="MSK144",
                            radio_khz=50260.0, df_hz=0, message="CQ W1AW FN31", now=now)
    calls = [c["call"] for c in sess.snapshot(now=now)["roster"]["candidates"]]
    assert calls == ["W1AW"]
