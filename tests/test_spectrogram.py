"""Shared multi-resolution spectrogram: levels, grid, and FT8/FT4 parity."""
import numpy as np
import pytest

from ws_skim.dsp import costas_search as cs
from ws_skim.decode import modes
from ws_skim.dsp import spectrogram as spg


def test_level_names_match_the_v4_table():
    assert spg.level_name("FT4") == "L0"
    assert spg.level_name("FT8") == spg.level_name("Q65-15A") == "L1"
    assert {spg.level_name(n) for n in ("Q65-30A", "JT65A", "JT4A")} == {"L2"}
    assert spg.level_name("Q65-60E") == "L3"


@pytest.mark.parametrize("mode,fs", [("FT8", 48_000), ("FT4", 48_000),
                                     ("FT8", 12_000), ("FT4", 12_000),
                                     ("Q65-60A", 48_000), ("Q65-30A", 12_000)])
def test_symbol_length_is_a_multiple_of_the_hop(mode, fs):
    lv = spg.level_for(mode, fs)
    assert lv.nsym % spg.TIME_OSR == 0 and lv.hop == lv.nsym // spg.TIME_OSR
    assert lv.nfft == spg.FREQ_OSR * lv.nsym
    assert lv.symbol_s == pytest.approx(1.0 / modes.get(mode).baud, rel=2e-4)


def test_ft8_and_q65_15_share_a_level_name_but_not_always_a_grid():
    a, b = spg.level_for("FT8", 48_000), spg.level_for("Q65-15A", 48_000)
    assert a.name == b.name == "L1" and a.nsym != b.nsym
    # At a rate where both symbol lengths are the same integer, they would share;
    # 48 kHz is the usual radio rate, and they do not.
    pyr = spg.SpectrogramPyramid(48_000, ["FT8", "Q65-15A", "Q65-15B"])
    assert len(pyr.levels) == 2
    assert pyr.keys_for("Q65-15A") == pyr.keys_for("Q65-15B")


def test_pyramid_computes_each_unique_level_once():
    fs, n = 12_000, int(15 * 12_000)
    x = (np.random.default_rng(0).standard_normal(n)
         + 1j * np.random.default_rng(1).standard_normal(n)).astype(np.complex64)
    pyr = spg.SpectrogramPyramid(fs, ["Q65-15A", "FT8"])
    out = pyr.compute(x, t0_s=-1.0)
    assert out["Q65-15A"] is out[pyr.keys_for("Q65-15A")]
    assert out["FT8"].power.shape != out["Q65-15A"].power.shape
    assert out["FT8"].t0_s == -1.0


@pytest.mark.parametrize("mode,fs", [("FT8", 48_000), ("FT4", 48_000),
                                     ("FT8", 12_000), ("FT4", 12_000)])
def test_pyramid_level_matches_costas_search(mode, fs):
    assert spg.matches_costas(mode, fs)
    rng = np.random.default_rng(2)
    n = int((modes.get(mode).period_s + 3) * fs)
    x = (rng.standard_normal(n) + 1j * rng.standard_normal(n)).astype(np.complex64)
    a = cs.spectrogram(x, fs, cs.MODES[mode], t0_s=-2.0)
    b = spg.compute(x, spg.level_for(mode, fs), t0_s=-2.0)
    assert a.power.shape == b.power.shape
    assert a.bin_hz == pytest.approx(b.bin_hz)
    assert a.hop_s == pytest.approx(b.hop_s)
    np.testing.assert_allclose(a.freqs_hz, b.freqs_hz, atol=1e-9)
    np.testing.assert_allclose(a.power, b.power, rtol=1e-5, atol=1e-6 * float(np.mean(a.power)))


def test_complex_tone_lands_at_the_right_frequency():
    fs, f0 = 12_000, 1_234.0
    t = np.arange(int(4 * fs)) / fs
    x = np.exp(2j * np.pi * f0 * t).astype(np.complex64)
    sg = spg.compute(x, spg.level_for("Q65-15A", fs))
    frame = sg.power[sg.power.shape[0] // 2]
    peak = float(sg.freqs_hz[int(np.argmax(frame))])
    assert abs(peak - f0) <= sg.bin_hz


def test_real_audio_uses_a_one_sided_spectrogram():
    fs = 12_000
    x = np.random.default_rng(3).standard_normal(int(2 * fs)).astype(np.float32)
    sg = spg.compute(x, spg.level_for("FT8", fs))
    assert sg.freqs_hz[0] == pytest.approx(0.0) and sg.freqs_hz[-1] == pytest.approx(fs / 2)
