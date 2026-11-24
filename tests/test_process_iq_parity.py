# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# Licensed under GPL-3.0-or-later.
"""R3 gate: the stage-split ``process_iq_data`` matches the pre-split golden.

See ``tests/process_iq_golden.py`` for the harness.  Attributes that the
split moves out of the Engine (state now owned by a stage) are listed in
``process_iq_golden.RELOCATED`` so the comparison still checks their content
at the new home.
"""
from __future__ import annotations

import json
import os

import pytest

from tests import process_iq_golden as g


def _golden():
    return json.loads(g.GOLDEN.read_text())


@pytest.mark.parametrize("scenario", g.SCENARIOS)
def test_process_iq_matches_pre_split_golden(scenario, tmp_path):
    got = g.run_scenario(scenario, tmp_path)
    if os.environ.get("WS_SKIM_REGEN_PROCESS_IQ_GOLDEN") == "1":
        data = json.loads(g.GOLDEN.read_text()) if g.GOLDEN.exists() else {}
        data[scenario] = got
        g.GOLDEN.write_text(json.dumps(data, indent=0, sort_keys=True) + "\n")
        pytest.skip("golden regenerated")
    gold = _golden()[scenario]
    problems = g.diff(gold, got)
    assert not problems, "process_iq_data drifted from golden:\n  " + "\n  ".join(problems[:40])


def test_golden_exercises_the_interesting_paths():
    gold = _golden()
    assert gold["wav_mono"]["launches"], "fixture should trigger legacy decode launches"
    assert gold["live_mono"]["launches"], "live replay should trigger legacy decode launches"
    assert not gold["live_blocks_gate"]["launches"], "block-primary gate must skip legacy launches"
    assert gold["live_ft8"]["ft8"], "FT8 mode should dispatch periods"
    assert not gold["live_ft8"]["launches"]
