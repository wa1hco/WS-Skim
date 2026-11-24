# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# Licensed under GPL-3.0-or-later.
"""tools/dev/ab_blocks.py — the A/B bake-in tool's comparison logic."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("ab_blocks", ROOT / "tools" / "dev" / "ab_blocks.py")
ab = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ab)


def _run(path, msgs, launches=10, dropped=0, failed=False):
    return {"path": path, "launches": launches, "decodes": len(msgs),
            "messages": {m: 1 for m in msgs}, "iq_dropped": dropped,
            "block_failed": failed, "seconds": 1.0}


def _compare(a, b, tmp_path):
    with mock.patch.object(ab, "replay", side_effect=[a, b]):
        return ab.compare_capture(tmp_path / "x.wav", tmp_path)


def test_pass_when_blocks_decode_everything_legacy_does(tmp_path):
    r = _compare(_run("legacy", ["CQ K1JT FN20"]), _run("blocks", ["CQ K1JT FN20", "W1AW K1JT R-02"]), tmp_path)
    assert r["pass"] and r["blocks_only"] == ["W1AW K1JT R-02"]
    assert "RESULT: PASS" in ab.format_capture(r)


def test_fail_on_a_legacy_only_decode(tmp_path):
    r = _compare(_run("legacy", ["CQ K1JT FN20", "AP07"]), _run("blocks", ["CQ K1JT FN20"]), tmp_path)
    assert not r["pass"] and r["legacy_only"] == ["AP07"]
    assert "decoded by legacy only: AP07" in ab.format_capture(r)


def test_fail_when_block_graph_drops_iq_or_switches_off(tmp_path):
    assert not _compare(_run("legacy", []), _run("blocks", [], dropped=3), tmp_path)["pass"]
    assert not _compare(_run("legacy", []), _run("blocks", [], failed=True), tmp_path)["pass"]


def test_live_summary_splits_by_pipeline_and_hour(tmp_path):
    p = tmp_path / "launches.jsonl"
    rows = [
        {"detect_ts": "2026-11-24T20:01:02", "outcome": "decoded"},
        {"detect_ts": "2026-11-24T20:05:00", "outcome": "no_decode"},
        {"detect_ts": "2026-11-24T21:00:00", "outcome": "decoded", "pipeline": "blocks"},
    ]
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n")
    s = ab.summarise_live(p)
    assert s["legacy"]["2026-11-24T20"] == {"launches": 2, "decodes": 1}
    assert s["blocks"]["2026-11-24T21"] == {"launches": 1, "decodes": 1}
    txt = ab.format_live(s)
    assert "legacy: 1 hour(s), 2 launches, 1 decodes, decode rate 50.0%" in txt


def test_menu_launcher_starts_the_tool_in_its_own_process():
    from ws_skim import block_pipeline
    assert block_pipeline.ab_tool_path().exists()
    with mock.patch("subprocess.Popen") as popen:
        block_pipeline.launch_ab_tool()
    args = popen.call_args[0][0]
    assert args[-1].endswith("ab_blocks.py")


def test_capture_center_frequency_comes_from_its_sidecar(tmp_path):
    w = tmp_path / "c.wav"
    w.with_suffix(".json").write_text(json.dumps({"center_freq_mhz": 50.275}))
    assert ab.capture_center_mhz(w) == 50.275
    assert ab.capture_center_mhz(tmp_path / "none.wav") == 50.260
