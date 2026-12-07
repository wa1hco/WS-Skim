"""The shared mode table and the constants derived from it."""
import pytest

from ws_skim.dsp import costas_search as cs
from ws_skim.decode import ft8_decode, ft8_engine, modes
from ws_skim.wsjtx import wsjtx_udp


def test_table_covers_the_v4_mode_list():
    names = set(modes.MODES)
    assert {"FT8", "FT4", "MSK144"} <= names
    for p in (15, 30, 60):
        for s in "ABCDE":
            assert f"Q65-{p}{s}" in names
    assert {f"JT65{s}" for s in "ABC"} <= names
    assert {f"JT4{s}" for s in "ABCDEFG"} <= names
    assert len(names) == 3 + 15 + 3 + 7


@pytest.mark.parametrize("name,period,spacing,bw,flag", [
    ("FT8", 15, 6.25, 50.0, "-8"),
    ("FT4", 7.5, 20.833, 83.33, "-5"),
    ("Q65-60A", 60, 1.667, 108.3, "-3"),
    ("Q65-30B", 30, 6.667, 433.3, "-3"),
    ("Q65-15C", 15, 26.667, 1733.3, "-3"),
    ("Q65-60E", 60, 26.667, 1733.3, "-3"),
    ("JT65A", 60, 2.692, 177.6, "-6"),
    ("JT65C", 60, 10.767, 710.6, "-6"),
    ("JT4A", 60, 4.375, 17.5, "-4"),
    ("JT4G", 60, 315.0, 1260.0, "-4"),
])
def test_numbers(name, period, spacing, bw, flag):
    m = modes.get(name)
    assert m.period_s == period
    assert m.tone_spacing_hz == pytest.approx(spacing, abs=1e-3)
    assert m.bandwidth_hz == pytest.approx(bw, abs=0.1)
    assert m.jt9_flag == flag


def test_averaging_and_start():
    assert not any(modes.get(n).can_average for n in ("FT8", "FT4", "MSK144"))
    assert all(modes.get(n).can_average for n in ("Q65-30A", "JT65B", "JT4F"))
    assert modes.get("Q65-30A").nominal_start_s == 0.5
    assert modes.get("Q65-60A").nominal_start_s == 1.0
    assert modes.get("JT65A").nominal_start_s == 1.0


def test_parity_and_args():
    m = modes.get("Q65-30A")
    assert m.parity(1_699_999_980) == 0               # 56666666 periods: even
    assert m.parity(1_700_000_010) == 1
    assert modes.get("JT4D").jt9_mode_args() == ["-4", "-p", "60", "-b", "D"]
    assert modes.get("FT8").jt9_mode_args() == ["-8", "-p", "15"]
    assert modes.get("q65-60a").name == "Q65-60A"
    with pytest.raises(KeyError):
        modes.get("JT9")


def test_existing_constants_unchanged():
    assert ft8_engine.MODES == ("MSK144", "FT8", "FT4")
    assert ft8_engine.DEFAULT_MODE == "MSK144"
    assert ft8_engine.PERIOD_MODES == ("FT8", "FT4")
    assert ft8_decode.JT9_MODE_FLAG == {"FT8": "-8", "FT4": "-5"}
    assert (cs.FT8.period_s, cs.FT8.symbol_s, cs.FT8.n_tones, cs.FT8.n_symbols) == (15.0, 0.16, 8, 79)
    assert (cs.FT4.period_s, cs.FT4.symbol_s, cs.FT4.n_tones, cs.FT4.n_symbols) == (7.5, 0.048, 4, 103)
    assert cs.FT8.nominal_start_s == cs.FT4.nominal_start_s == 0.5
    assert {k: v.char for k, v in wsjtx_udp.MODES.items()} == {
        "FT8": "~", "FT4": "+", "MSK144": "&", "Q65": ":", "JT65": "#",
        "JT9": "@", "JT4": "$", "FST4": "`", "FST4W": "`"}
