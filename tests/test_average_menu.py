"""Mode menu's averaging entries: names, band submodes, engine wiring."""
from __future__ import annotations

import pytest

from ws_skim.decode import average_dispatch as ad
from ws_skim.gui import average_menu as am
from ws_skim.dsp import history_ring as hr


def test_menu_has_q65_periods_jt65_and_jt4():
    assert am.MENU_MODES == ("Q65-15", "Q65-30", "Q65-60", "JT65", "JT4")
    assert set(am.TIPS) == set(am.MENU_MODES)
    assert am.family_of("JT4") == "JT4" and am.family_of("Q65-30") == "Q65"


@pytest.mark.parametrize("raw, want", [
    (None, ()),
    ("", ()),
    ("JT65,Q65-60", ("Q65-60", "JT65")),            # menu order, not saved order
    ("Q65-30, Q65-30 ,bogus,FT8", ("Q65-30",)),
    (["Q65-15", "JT65"], ("Q65-15", "JT65")),
    ("JT4A,JT4", ("JT4",)),                        # JT4 is a menu entry, JT4A is not
    ("jt4,JT65", ("JT65",)),                       # names are exact
    ("JT4,JT65,Q65-15", ("Q65-15", "JT65", "JT4")),
])
def test_normalize(raw, want):
    assert am.normalize(raw) == want


def test_setting_round_trip():
    assert am.to_setting(("JT4", "JT65", "Q65-15")) == "Q65-15,JT65,JT4"
    assert am.normalize(am.to_setting(("Q65-60", "JT65", "JT4"))) == ("Q65-60", "JT65", "JT4")


@pytest.mark.parametrize("mhz, q65, jt65, jt4", [
    (7.076, "A", "A", "A"), (50.276, "A", "A", "A"), (144.1, "A", "B", "A"),
    (432.05, "B", "B", "A"), (1296.1, "C", "C", "A"), (2320.0, "D", "C", "C"),
    (3400.0, "D", "C", "D"), (5760.1, "D", "C", "F"), (10368.1, "E", "C", "F"),
    (24048.1, "E", "C", "G"), (None, "A", "A", "A"),
])
def test_submode_follows_the_band(mhz, q65, jt65, jt4):
    assert am.submode_for("Q65", mhz) == q65
    assert am.submode_for("JT65", mhz) == jt65
    assert am.submode_for("JT4", mhz) == jt4
    assert am.table_name("Q65-60", mhz) == "Q65-60" + q65
    assert am.table_name("JT65", mhz) == "JT65" + jt65
    assert am.table_name("JT4", mhz) == "JT4" + jt4


def test_resolve_gives_table_names_the_detector_supports():
    assert am.resolve(("Q65-60", "Q65-30", "JT65"), 144.1) == ("Q65-30A", "Q65-60A", "JT65B")
    assert am.resolve(("JT4", "JT65"), 10368.1) == ("JT65C", "JT4F")
    assert am.resolve((), 144.1) == ()


def test_chosen_submode_overrides_the_band_default():
    sub = {"Q65": "C", "JT65": "A"}
    assert am.chosen_submode("Q65", 144.1, sub) == "C"
    assert am.chosen_submode("JT65", 1296.1, sub) == "A"      # would be C by band
    assert am.table_name("Q65-60", 144.1, sub) == "Q65-60C"
    assert am.table_name("JT65", 50.2, sub) == "JT65A"
    assert am.resolve(("Q65-60", "JT65"), 144.1, sub) == ("Q65-60C", "JT65A")
    # A family left out of the dict still follows the band.
    assert am.resolve(("Q65-30", "JT65"), 144.1, {"Q65": "E"}) == ("Q65-30E", "JT65B")
    # JT4 too: a chosen letter beats the 10 GHz default (F).
    assert am.chosen_submode("JT4", 10368.1, {"JT4": "B"}) == "B"
    assert am.resolve(("JT4",), 10368.1, {"JT4": "G"}) == ("JT4G",)


@pytest.mark.parametrize("raw, want", [
    (None, {}),
    ({}, {}),
    ({"Q65": "c", "JT65": "B"}, {"Q65": "C", "JT65": "B"}),
    ({"JT4": "g"}, {"JT4": "G"}),
    ({"JT4": "H", "JT65": "D"}, {}),                # G is the last JT4 letter, C the last JT65
    ({"Q65": "Z", "JT65": "A", "FT8": "A"}, {"JT65": "A"}),
    ({"q65": "D"}, {"Q65": "D"}),
])
def test_normalize_submodes(raw, want):
    assert am.normalize_submodes(raw) == want


def test_saved_submodes_ignores_missing_and_junk():
    class S(dict):
        def value(self, key, default=None, type=None):
            return self.get(key, default)
    assert am.saved_submodes(S()) == {}
    assert am.saved_submodes(S(q65_submode="C", jt65_submode="")) == {"Q65": "C"}
    assert am.saved_submodes(S(q65_submode="Z", jt65_submode="B")) == {"JT65": "B"}
    assert am.saved_submodes(S(jt4_submode="F")) == {"JT4": "F"}
    assert am.saved_submodes(S(jt4_submode="H")) == {}
    assert am.SUBMODE_KEYS == {"Q65": "q65_submode", "JT65": "jt65_submode",
                               "JT4": "jt4_submode"}
    assert am.SUBMODES["Q65"] == ("A", "B", "C", "D", "E")
    assert am.SUBMODES["JT65"] == ("A", "B", "C")
    assert am.SUBMODES["JT4"] == tuple("ABCDEFG")
    assert set(am.SUBMODE_TIPS["JT4"]) == set(am.SUBMODES["JT4"])


def test_entry_label_and_tip_include_the_letter():
    assert am.entry_label("Q65-15", "C") == "Q65-15C"
    assert am.entry_label("JT65", "B") == "JT65B"
    assert am.entry_label("JT4", "F") == "JT4F"
    tip4 = am.entry_tip("JT4", "F")
    assert "60 s" in tip4 and "submode F" in tip4 and "5.7 and 10 GHz" in tip4
    tip = am.entry_tip("Q65-60", "E")
    assert "60 s" in tip and "submode E" in tip and "widest" in tip.lower()


def test_menu_name_inverts_table_name():
    for m in am.MENU_MODES:
        assert am.menu_name(am.table_name(m, 1296.1)) == m
        assert am.menu_name(am.table_name(m, 1296.1, {"Q65": "E", "JT65": "A", "JT4": "G"})) == m
        assert am.menu_name(m) == m


def _engine(**kw):
    from ws_skim.engine import Engine
    e = Engine(center_freq_mhz=144.174, calling_freq_mhz=144.174,
               sample_rate=48_000, fft_size=2048, **kw)
    e.use_blocks = False
    return e


def test_engine_defaults_are_off():
    e = _engine()
    assert e.average_menu == () and e.average_modes == () and e.average_submodes == {}
    assert ad.enabled_average_modes(e) == ()
    assert e._history is None


def test_set_average_modes_enables_hook_and_allocates_buffer_only_then():
    e = _engine()
    assert e.set_average_modes(("JT65", "Q65-60")) == ("Q65-60", "JT65")
    assert e.average_modes == ("Q65-60A", "JT65B")
    assert ad.enabled_average_modes(e) == ("Q65-60A", "JT65B")
    ad.maybe_dispatch_averaging(e)
    assert e._history is not None and e._history.nbytes == hr.memory_bytes(48_000)
    e.set_average_modes(())
    assert e.average_modes == () and e._history is None
    assert ad.enabled_average_modes(e) == ()


def test_set_average_modes_ignores_unknown_and_is_idempotent():
    e = _engine()
    assert e.set_average_modes(("FT8", "Q65-30")) == ("Q65-30",)
    h = e.set_average_modes(("Q65-30",))
    assert h == ("Q65-30",)
    ad.maybe_dispatch_averaging(e)
    ring = e._history
    e.set_average_modes(("Q65-30",))
    ad.maybe_dispatch_averaging(e)
    assert e._history is ring


def test_submode_follows_a_band_change_only_when_unset():
    e = _engine()
    e.set_average_modes(("Q65-60",))
    assert e.average_submodes == {}
    assert ad.enabled_average_modes(e) == ("Q65-60A",)
    e.calling_freq_mhz = 1296.1
    assert ad.enabled_average_modes(e) == ("Q65-60C",)   # still the band default


def test_chosen_submode_sticks_across_a_band_change():
    e = _engine()
    e.set_average_modes(("Q65-60", "JT65"), {"Q65": "C", "JT65": "A"})
    assert e.average_modes == ("Q65-60C", "JT65A")
    assert ad.enabled_average_modes(e) == ("Q65-60C", "JT65A")
    e.calling_freq_mhz = 1296.1
    assert ad.enabled_average_modes(e) == ("Q65-60C", "JT65A")
    # A later set without submodes keeps the stored letters.
    e.set_average_modes(("Q65-60", "JT65"))
    assert e.average_modes == ("Q65-60C", "JT65A")


def test_changing_submode_updates_names_without_restart_and_clears_state():
    e = _engine()
    e.set_average_modes(("Q65-60", "JT65"), {"Q65": "A", "JT65": "B"})
    ad.maybe_dispatch_averaging(e)
    ring = e._history
    e._average_results = {"Q65-60A": {"mode": "Q65-60A"}, "JT65B": {"mode": "JT65B"}}
    e._average_result = {"mode": "Q65-60A"}
    assert e.set_average_submodes({"Q65": "C", "JT65": "B"}) == {"Q65": "C", "JT65": "B"}
    assert e.average_modes == ("Q65-60C", "JT65B")
    assert ad.enabled_average_modes(e) == ("Q65-60C", "JT65B")
    assert e._history is ring                                 # buffer stays
    assert "Q65-60A" not in e._average_results                # old Q65 result gone
    assert "JT65B" in e._average_results
    assert e._average_result is None


def test_average_modes_do_not_touch_the_period_modes():
    e = _engine()
    e.set_period_modes(("FT8", "FT4"))
    e.set_average_modes(("Q65-60",))
    assert e.period_modes == ("FT8", "FT4") and e.mode == "FT8"
    e.set_mode("MSK144")
    assert e.average_menu == ("Q65-60",)


def test_jt4_hook_and_buffer_follow_the_menu():
    e = _engine()
    assert e.set_average_modes(("JT4",), {"JT4": "C"}) == ("JT4",)
    assert e.average_modes == ("JT4C",) and ad.enabled_average_modes(e) == ("JT4C",)
    ad.maybe_dispatch_averaging(e)
    assert e._history is not None and e._history.nbytes == hr.memory_bytes(48_000)
    # The letter takes effect without a restart and keeps the buffer.
    ring = e._history
    assert e.set_average_submodes({"JT4": "G"}) == {"JT4": "G"}
    assert ad.enabled_average_modes(e) == ("JT4G",) and e._history is ring
    e.set_average_modes(())
    assert e._history is None and ad.enabled_average_modes(e) == ()


def test_jt4_default_letter_follows_the_band_until_one_is_picked():
    e = _engine()
    e.calling_freq_mhz = 10368.1
    e.set_average_modes(("JT4",))
    assert e.average_modes == ("JT4F",) and e.average_submodes == {}
    e.calling_freq_mhz = 24048.1
    assert ad.enabled_average_modes(e) == ("JT4G",)


def test_jt4_runs_next_to_q65_and_jt65_in_separate_detectors():
    e = _engine()
    e.set_average_modes(("Q65-60", "JT65", "JT4"))
    names = ad.enabled_average_modes(e)
    assert names == ("Q65-60A", "JT65B", "JT4A")
    groups = ad._groups(names)
    assert [g[0].family for g in groups] == ["Q65", "JT65", "JT4"]
    assert [g[0].name for g in groups] == ["Q65-60", "JT65-60", "JT4-60"]
