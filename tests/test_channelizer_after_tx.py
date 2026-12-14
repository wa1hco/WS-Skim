"""After a transmission the channelizer must come back on the same channel grid.

At 23:44 WSJT-X for WS Skim transmitted.  When the radio thread resumed, it
rebuilt the channelizer without the (calling - centre) + 1500 Hz channel offset
the engine uses, so every channel sat 1.5 kHz off: the detector kept firing and
jt9 kept being launched, but not one more ping decoded (Geminids, 4 am).
"""
from __future__ import annotations

import pathlib
import re

import numpy as np

from ws_skim.dsp.channelizer import N_CHANNELS, make_channelizer_state
from ws_skim.engine import Engine


def _engine(calling=50.260, centre=50.2807, rate=96000):
    return Engine(center_freq_mhz=centre, calling_freq_mhz=calling, sample_rate=rate)


def test_reset_gives_the_same_channel_grid_as_a_fresh_engine():
    for calling, centre in ((50.260, 50.2807), (50.260, 50.260), (144.150, 144.150)):
        eng = _engine(calling, centre)
        fresh = eng._ch_state._mix_step.copy()
        eng._ch_state = make_channelizer_state(N_CHANNELS, eng._ch_taps, eng.sample_rate)
        assert not np.allclose(eng._ch_state._mix_step, fresh)   # the by-hand state is off-grid
        eng.reset_channelizer_state()
        np.testing.assert_allclose(eng._ch_state._mix_step, fresh)
        np.testing.assert_allclose(eng._ch_state_v._mix_step, fresh)
        assert eng._ch_buf_end == 0


def test_reset_clears_filter_memory_and_phase():
    eng = _engine()
    eng._ch_state.zi_c[:] = 1 + 1j
    eng._ch_state._mix_phase[:] = 1j
    eng.reset_channelizer_state()
    assert not eng._ch_state.zi_c.any()
    assert np.allclose(eng._ch_state._mix_phase, 1)


def test_reset_follows_a_changed_centre():
    eng = _engine(centre=50.2807)
    eng.center_freq_mhz = 50.260
    eng.reset_channelizer_state()
    expect = _engine(centre=50.260)._ch_state._mix_step
    np.testing.assert_allclose(eng._ch_state._mix_step, expect)


def test_runtime_never_builds_a_channelizer_state_by_hand():
    """The radio thread must go through Engine.reset_channelizer_state()."""
    src = pathlib.Path(__file__).resolve().parents[1].joinpath("ws_skim", "runtime.py").read_text()
    assert not re.search(r"make_channelizer_state\(", src)
    assert "reset_channelizer_state()" in src
