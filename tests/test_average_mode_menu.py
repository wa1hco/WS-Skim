"""Mode menu: Q65-15 / Q65-30 / Q65-60 / JT65 wiring to the engine, and the
saved choice."""
from __future__ import annotations

import os
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ws_skim.decode import average_dispatch as ad  # noqa: E402
from ws_skim.gui import average_menu  # noqa: E402
from ws_skim.gui import ft8_window  # noqa: E402


class _Settings(dict):
    def value(self, key, default=None, type=None):
        return self.get(key, default)

    def setValue(self, key, value):
        self[key] = value


@pytest.fixture
def qapp():
    from PyQt5 import QtWidgets
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)


def _window_class():
    from PyQt5 import QtWidgets
    from ws_skim.engine import Engine

    class Win(QtWidgets.QMainWindow):
        mode = "MSK144"
        period_modes = ()
        calling_freq_mhz = 144.174
        sample_rate = 48_000
        average_menu = ()
        average_submodes = {}
        average_modes = ()
        _history = None
        _history_modes = ()
        _ft8_result = None
        set_average_modes = Engine.set_average_modes
        set_average_submodes = Engine.set_average_submodes
        _clear_average_state = Engine._clear_average_state

        def set_mode(self, m):
            self.mode = m
            self.period_modes = (m,) if m != "MSK144" else ()

        def set_period_modes(self, ms):
            self.period_modes = tuple(ms)
            self.mode = ms[0]

        def set_blanker(self, b):
            pass
    return Win


def _teardown(eng):
    for name in ("_band_activity_win", "_ft8_win"):
        win = getattr(eng, name, None)
        for t in ("_ba_timer", "_ft8_timer"):
            timer = getattr(win, t, None)
            if timer is not None:
                timer.stop()
        if win is not None:
            win._parent_win = None
            win.hide()
    eng._ft8_rate_timer.stop()


def _build(monkeypatch, settings):
    import ws_skim.gui.visualizer as vis
    monkeypatch.setattr(vis, "_SETTINGS", settings)
    eng = _window_class()()
    bar = eng.menuBar()
    view = bar.addMenu("&View")
    bar.addMenu("&Diagnostics")
    ft8_window.setup_ft8(eng, bar, view)
    return eng


def _menu_texts(eng):
    menu = next(a.menu() for a in eng.menuBar().actions()
                if a.menu() is not None and a.text().replace("&", "") == "Mode")
    return [("-" if a.isSeparator() else a.text()) for a in menu.actions()]


def _checked(acts):
    return tuple(m for m, a in acts.items() if a.isChecked())


def test_menu_lists_q65_jt65_and_jt4_below_ft8_ft4(qapp, monkeypatch):
    # 2 m, no saved letters: Q65 defaults to A, JT65 to B, JT4 to A.
    settings = _Settings(mode="FT8")
    eng = _build(monkeypatch, settings)
    try:
        texts = _menu_texts(eng)
        assert texts == ["FT8", "FT4", "MSK144", "-",
                         "Q65-15A", "Q65-30A", "Q65-60A", "Q65 submode  A",
                         "JT65B", "JT65 submode  B",
                         "JT4A", "JT4 submode  A"]
        for act in eng._average_actions.values():
            assert act.isCheckable() and not act.isChecked() and act.isEnabled()
            assert "11 minutes" in act.toolTip()
        tip = eng._average_actions["Q65-60"].toolTip()
        assert tip.startswith("Q65 with 60 s periods") and "submode A" in tip
        q_acts = eng._submode_actions["Q65"]
        assert list(q_acts) == list("ABCDE")
        assert q_acts["A"].isChecked() and not q_acts["C"].isChecked()
        assert q_acts["A"].actionGroup() is q_acts["E"].actionGroup()
        assert q_acts["A"].actionGroup().isExclusive()
        j_acts = eng._submode_actions["JT65"]
        assert list(j_acts) == list("ABC") and j_acts["B"].isChecked()
        t_acts = eng._submode_actions["JT4"]
        assert list(t_acts) == list("ABCDEFG") and t_acts["A"].isChecked()
        assert t_acts["A"].actionGroup().isExclusive()
        assert "JT4" in eng._average_actions["JT4"].toolTip() \
            and "11 minutes" in eng._average_actions["JT4"].toolTip()
        # The band default is shown, but not written until the operator picks it.
        assert "q65_submode" not in settings and "jt65_submode" not in settings
        assert "jt4_submode" not in settings
        assert eng.average_submodes == {}
    finally:
        _teardown(eng)


def test_off_by_default_no_engine_change_no_buffer(qapp, monkeypatch):
    settings = _Settings(mode="FT8")
    eng = _build(monkeypatch, settings)
    try:
        assert eng.average_menu == () and ad.enabled_average_modes(eng) == ()
        assert settings["average_modes"] == ""
        assert _checked(eng._mode_actions) == ("FT8", "FT4", "MSK144")
        ad.maybe_dispatch_averaging(eng)
        assert eng._history is None
    finally:
        _teardown(eng)


def test_ticking_entries_sets_engine_modes_and_saves_them(qapp, monkeypatch):
    settings = _Settings(mode="FT8")
    eng = _build(monkeypatch, settings)
    try:
        acts = eng._average_actions
        acts["Q65-60"].trigger()
        assert eng.average_menu == ("Q65-60",) and eng.average_modes == ("Q65-60A",)
        assert settings["average_modes"] == "Q65-60"
        ad.maybe_dispatch_averaging(eng)                     # hook allocates the buffer
        assert eng._history is not None
        acts["JT65"].trigger()
        assert eng.average_modes == ("Q65-60A", "JT65B")      # 2 m: JT65B
        assert settings["average_modes"] == "Q65-60,JT65"
        assert _checked(acts) == ("Q65-60", "JT65")
        acts["Q65-60"].trigger()
        acts["JT65"].trigger()
        assert eng.average_menu == () and eng.average_modes == ()
        assert settings["average_modes"] == "" and eng._history is None
    finally:
        _teardown(eng)


def test_average_choice_is_independent_of_ft8_ft4_msk144(qapp, monkeypatch):
    settings = _Settings(mode="FT8")
    eng = _build(monkeypatch, settings)
    try:
        eng._average_actions["Q65-30"].trigger()
        eng._mode_actions["FT8"].trigger()                    # FT8 off
        assert eng.period_modes == ("FT4",) and eng.average_menu == ("Q65-30",)
        eng._mode_actions["FT4"].trigger()                    # FT4 off: MSK144 alone
        assert eng.mode == "MSK144" and eng.average_menu == ("Q65-30",)
        assert _checked(eng._average_actions) == ("Q65-30",)
        assert settings["decode_modes"] == "MSK144" and settings["mode"] == "MSK144"
        assert settings["average_modes"] == "Q65-30"
    finally:
        _teardown(eng)


def test_saved_choice_comes_back_on_the_next_start(qapp, monkeypatch):
    settings = _Settings(mode="FT8", average_modes="JT65,Q65-15")
    eng = _build(monkeypatch, settings)
    try:
        assert _checked(eng._average_actions) == ("Q65-15", "JT65")
        assert eng.average_menu == ("Q65-15", "JT65")
        assert eng.average_modes == ("Q65-15A", "JT65B")
        assert _checked(eng._mode_actions) == ("FT8", "FT4", "MSK144")
    finally:
        _teardown(eng)


def test_saved_average_modes_ignores_junk():
    assert ft8_window.saved_average_modes(_Settings()) == ()
    assert ft8_window.saved_average_modes(_Settings(average_modes="")) == ()
    assert ft8_window.saved_average_modes(_Settings(average_modes="JT4A,FT8,Q65-60")) == ("Q65-60",)
    assert ft8_window.saved_average_modes(_Settings(average_modes="JT4,Q65-60")) == ("Q65-60", "JT4")
    assert ft8_window.saved_average_modes(_Settings(average_modes=["JT65", "Q65-30"])) \
        == ("Q65-30", "JT65")
    assert average_menu.SETTINGS_KEY == "average_modes"


def test_existing_mode_settings_unchanged_by_average_choice(qapp, monkeypatch):
    settings = _Settings(mode="FT8", period_modes="FT8")
    eng = _build(monkeypatch, settings)
    try:
        # The old FT8-only setting is not carried over: all three start on.
        before = (settings["mode"], settings["period_modes"], settings["decode_modes"])
        assert before == ("FT8", "FT8,FT4", "FT8,FT4,MSK144")
        eng._average_actions["JT65"].trigger()
        eng._average_actions["JT65"].trigger()
        assert (settings["mode"], settings["period_modes"], settings["decode_modes"]) == before
        assert ft8_window.saved_modes(settings) == ("FT8", "FT4")
    finally:
        _teardown(eng)



def test_picking_a_submode_saves_it_and_updates_the_engine(qapp, monkeypatch):
    settings = _Settings(mode="FT8")
    eng = _build(monkeypatch, settings)
    try:
        eng._average_actions["Q65-60"].trigger()
        eng._average_actions["JT65"].trigger()
        assert eng.average_modes == ("Q65-60A", "JT65B")     # 2 m defaults
        eng._submode_actions["Q65"]["C"].trigger()
        assert settings["q65_submode"] == "C"
        assert "jt65_submode" not in settings                 # JT65 still default
        assert eng.average_submodes == {"Q65": "C"}
        assert eng.average_modes == ("Q65-60C", "JT65B")
        assert _menu_texts(eng)[4:8] == ["Q65-15C", "Q65-30C", "Q65-60C", "Q65 submode  C"]
        assert eng._average_actions["Q65-60"].isChecked()
        eng._submode_actions["JT65"]["A"].trigger()
        assert settings["jt65_submode"] == "A"
        assert eng.average_modes == ("Q65-60C", "JT65A")
        assert eng._average_actions["JT65"].text() == "JT65A"
        assert "submode C" in eng._average_actions["Q65-15"].toolTip()
    finally:
        _teardown(eng)


def test_saved_submode_comes_back_and_ignores_the_band(qapp, monkeypatch):
    settings = _Settings(mode="FT8", average_modes="Q65-60,JT65,JT4",
                         q65_submode="E", jt65_submode="A", jt4_submode="F")
    eng = _build(monkeypatch, settings)
    try:
        # 2 m would default to Q65 A / JT65 B / JT4 A; the saved letters win.
        assert eng.average_modes == ("Q65-60E", "JT65A", "JT4F")
        assert eng.average_submodes == {"Q65": "E", "JT65": "A", "JT4": "F"}
        assert _menu_texts(eng)[4:] == [
            "Q65-15E", "Q65-30E", "Q65-60E", "Q65 submode  E",
            "JT65A", "JT65 submode  A",
            "JT4F", "JT4 submode  F",
        ]
        assert eng._average_actions["Q65-60"].isChecked()
        assert eng._submode_actions["Q65"]["E"].isChecked()
        assert eng._submode_actions["JT65"]["A"].isChecked()
        assert eng._submode_actions["JT4"]["F"].isChecked()
        # A band change does not move a saved letter.
        eng.calling_freq_mhz = 1296.1
        ft8_window.update_average_labels(eng)
        assert eng.average_modes == ("Q65-60E", "JT65A", "JT4F")
        assert eng._average_actions["Q65-60"].text() == "Q65-60E"
        assert settings["q65_submode"] == "E" and settings["jt65_submode"] == "A"
        assert settings["jt4_submode"] == "F"
    finally:
        _teardown(eng)


def test_band_default_moves_only_when_no_letter_is_saved(qapp, monkeypatch):
    settings = _Settings(mode="FT8")
    eng = _build(monkeypatch, settings)
    try:
        assert eng._average_actions["Q65-15"].text() == "Q65-15A"
        assert eng._average_actions["JT65"].text() == "JT65B"
        eng.calling_freq_mhz = 1296.1
        ft8_window.update_average_labels(eng)
        assert eng._average_actions["Q65-15"].text() == "Q65-15C"
        assert eng._average_actions["JT65"].text() == "JT65C"
        assert "q65_submode" not in settings
        # Picking the (current) default still saves it, so a later QSY sticks.
        # trigger() on an already-checked radio may not fire, so apply directly.
        ft8_window.apply_average_submode(eng, "Q65", "C")
        assert settings["q65_submode"] == "C"
        eng.calling_freq_mhz = 50.276
        ft8_window.update_average_labels(eng)
        assert eng._average_actions["Q65-15"].text() == "Q65-15C"
        assert eng._average_actions["JT65"].text() == "JT65A"   # JT65 still unset
    finally:
        _teardown(eng)


def test_saved_average_submodes_helper():
    assert ft8_window.saved_average_submodes(_Settings()) == {}
    assert ft8_window.saved_average_submodes(_Settings(q65_submode="C")) == {"Q65": "C"}
    assert ft8_window.saved_average_submodes(
        _Settings(q65_submode="Z", jt65_submode="b")) == {"JT65": "B"}


def test_ticking_jt4_turns_on_detection_and_the_buffer(qapp, monkeypatch):
    settings = _Settings(mode="FT8")
    eng = _build(monkeypatch, settings)
    try:
        eng._average_actions["JT4"].trigger()
        assert eng.average_menu == ("JT4",) and eng.average_modes == ("JT4A",)
        assert ad.enabled_average_modes(eng) == ("JT4A",)
        assert settings["average_modes"] == "JT4"
        ad.maybe_dispatch_averaging(eng)
        assert eng._history is not None                      # the 11-minute buffer
        eng._average_actions["JT4"].trigger()
        assert eng.average_modes == () and eng._history is None
        assert settings["average_modes"] == ""
    finally:
        _teardown(eng)


def test_picking_a_jt4_submode_saves_it_and_follows_no_band(qapp, monkeypatch):
    settings = _Settings(mode="FT8")
    eng = _build(monkeypatch, settings)
    try:
        eng._average_actions["JT4"].trigger()
        assert eng._average_actions["JT4"].text() == "JT4A"         # 2 m default
        eng._submode_actions["JT4"]["F"].trigger()
        assert settings["jt4_submode"] == "F"
        assert "q65_submode" not in settings and "jt65_submode" not in settings
        assert eng.average_modes == ("JT4F",)
        assert eng._average_actions["JT4"].text() == "JT4F"
        assert "submode F" in eng._average_actions["JT4"].toolTip()
        assert eng._submode_menus["JT4"].title() == "JT4 submode  F"
        eng.calling_freq_mhz = 24048.1                              # band change
        ft8_window.update_average_labels(eng)
        assert eng.average_modes == ("JT4F",)                       # chosen letter sticks
    finally:
        _teardown(eng)


def test_jt4_band_default_applies_only_until_a_letter_is_saved(qapp, monkeypatch):
    settings = _Settings(mode="FT8")
    eng = _build(monkeypatch, settings)
    try:
        eng.calling_freq_mhz = 10368.1
        ft8_window.update_average_labels(eng)
        assert eng._average_actions["JT4"].text() == "JT4F"
        assert eng._submode_actions["JT4"]["F"].isChecked()
        assert "jt4_submode" not in settings                        # shown, not saved
        eng.calling_freq_mhz = 24048.1
        ft8_window.update_average_labels(eng)
        assert eng._average_actions["JT4"].text() == "JT4G"
    finally:
        _teardown(eng)


def test_saved_jt4_choice_comes_back_on_the_next_start(qapp, monkeypatch):
    settings = _Settings(mode="FT8", average_modes="JT4", jt4_submode="B")
    eng = _build(monkeypatch, settings)
    try:
        assert _checked(eng._average_actions) == ("JT4",)
        assert eng.average_modes == ("JT4B",)
        assert eng._submode_actions["JT4"]["B"].isChecked()
    finally:
        _teardown(eng)
