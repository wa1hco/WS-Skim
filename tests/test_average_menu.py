"""Mode menu's averaging entries: names, band submodes, engine wiring."""
from __future__ import annotations

import pytest

from ws_skim import average_dispatch as ad
from ws_skim import average_menu as am
from ws_skim import history_ring as hr


def test_menu_has_q65_periods_and_jt65_but_not_jt4():
    assert am.MENU_MODES == ("Q65-15", "Q65-30", "Q65-60", "JT65")
    assert not any("JT4" in m for m in am.MENU_MODES)
    assert set(am.TIPS) == set(am.MENU_MODES)


@pytest.mark.parametrize("raw, want", [
    (None, ()),
    ("", ()),
    ("JT65,Q65-60", ("Q65-60", "JT65")),            # menu order, not saved order
    ("Q65-30, Q65-30 ,bogus,FT8", ("Q65-30",)),
    (["Q65-15", "JT65"], ("Q65-15", "JT65")),
    ("JT4A,JT4", ()),
])
def test_normalize(raw, want):
    assert am.normalize(raw) == want


def test_setting_round_trip():
    assert am.to_setting(("JT65", "Q65-15")) == "Q65-15,JT65"
    assert am.normalize(am.to_setting(("Q65-60", "JT65"))) == ("Q65-60", "JT65")


@pytest.mark.parametrize("mhz, q65, jt65", [
    (7.076, "A", "A"), (50.276, "A", "A"), (144.1, "A", "B"),
    (432.05, "B", "B"), (1296.1, "C", "C"), (2320.0, "D", "C"),
    (10368.1, "E", "C"), (None, "A", "A"),
])
def test_submode_follows_the_band(mhz, q65, jt65):
    assert am.submode_for("Q65", mhz) == q65
    assert am.submode_for("JT65", mhz) == jt65
    assert am.table_name("Q65-60", mhz) == "Q65-60" + q65
    assert am.table_name("JT65", mhz) == "JT65" + jt65


def test_resolve_gives_table_names_the_detector_supports():
    assert am.resolve(("Q65-60", "Q65-30", "JT65"), 144.1) == ("Q65-30A", "Q65-60A", "JT65B")
    assert am.resolve((), 144.1) == ()


def test_menu_name_inverts_table_name():
    for m in am.MENU_MODES:
        assert am.menu_name(am.table_name(m, 1296.1)) == m
        assert am.menu_name(m) == m


def _engine(**kw):
    from ws_skim.engine import Engine
    e = Engine(center_freq_mhz=144.174, calling_freq_mhz=144.174,
               sample_rate=48_000, fft_size=2048, **kw)
    e.use_blocks = False
    return e


def test_engine_defaults_are_off():
    e = _engine()
    assert e.average_menu == () and e.average_modes == ()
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


def test_submode_follows_a_band_change_while_running():
    e = _engine()
    e.set_average_modes(("Q65-60",))
    assert ad.enabled_average_modes(e) == ("Q65-60A",)
    e.calling_freq_mhz = 1296.1
    assert ad.enabled_average_modes(e) == ("Q65-60C",)


def test_average_modes_do_not_touch_the_period_modes():
    e = _engine()
    e.set_period_modes(("FT8", "FT4"))
    e.set_average_modes(("Q65-60",))
    assert e.period_modes == ("FT8", "FT4") and e.mode == "FT8"
    e.set_mode("MSK144")
    assert e.average_menu == ("Q65-60",)
