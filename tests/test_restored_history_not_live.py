# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""Decodes restored from decodes.jsonl at start-up fill the decode list
with each decode's own time, so the status counts are not inflated by
old decodes stamped with this launch's clock."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from types import SimpleNamespace

from ws_skim.decode_list import DecodeList
from ws_skim.gui.captures import _restore_decode_history


def _line(when: float, msg: str) -> str:
    ts = datetime.fromtimestamp(when, timezone.utc).strftime("%Y-%m-%d_%H:%M:%S.%f")
    return json.dumps({"timestamp": ts, "message": msg, "radio_khz": 50260.0,
                       "jt9_snr_db": -3, "mode": "MSK144"}) + "\n"


def test_restore_fills_history_with_original_times(tmp_path, monkeypatch):
    monkeypatch.setenv("WS_SKIM_OUTPUT_DIR", str(tmp_path))
    now = time.time()
    (tmp_path / "decodes.jsonl").write_text(
        _line(now - 86400, "CQ K1ABC FN42") + _line(now - 3 * 86400, "CQ W9XYZ EN52"))
    panel = DecodeList()
    eng = SimpleNamespace(decode_panel=panel, calling_freq_mhz=50.260)
    _restore_decode_history(eng, n=200)

    assert len(panel) == 2
    assert panel.recent_count(600.0, now=now) == 0          # nothing heard just now
    assert all(abs(r.epoch - now) > 3600 for r in panel.records())


def test_live_decode_after_restore_is_counted(tmp_path, monkeypatch):
    monkeypatch.setenv("WS_SKIM_OUTPUT_DIR", str(tmp_path))
    now = time.time()
    (tmp_path / "decodes.jsonl").write_text(_line(now - 60, "CQ K1ABC FN42"))
    panel = DecodeList()
    eng = SimpleNamespace(decode_panel=panel, calling_freq_mhz=50.260)
    _restore_decode_history(eng, n=200)
    panel.add_decode(epoch=now, utc_time="12:00:00", mode="MSK144",
                     radio_khz=50260.0, df_hz=0, message="CQ W1AW FN31")
    assert len(panel) == 2
    assert panel.recent_count(600.0, "MSK144", now=now) == 2
