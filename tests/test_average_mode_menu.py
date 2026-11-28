"""Mode menu: Q65-15 / Q65-30 / Q65-60 / JT65 wiring to the engine, and the
saved choice."""
from __future__ import annotations

import os
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ws_skim import average_dispatch as ad  # noqa: E402
from ws_skim import average_menu  # noqa: E402
from ws_skim import ft8_window  # noqa: E402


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
        average_modes = ()
        _history = None
        _history_modes = ()
        _ft8_result = None
        set_average_modes = Engine.set_average_modes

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
    import ws_skim.visualizer as vis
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


def test_menu_lists_q65_and_jt65_below_ft8_ft4_and_no_jt4(qapp, monkeypatch):
    eng = _build(monkeypatch, _Settings(mode="FT8"))
    try:
        texts = _menu_texts(eng)
        assert texts == ["MSK144", "-", "FT8", "FT4", "-", "Q65-15", "Q65-30", "Q65-60", "JT65"]
        assert not any("JT4" in t for t in texts)
        for act in eng._average_actions.values():
            assert act.isCheckable() and not act.isChecked() and act.isEnabled()
            assert "11 minutes" in act.toolTip()
        assert eng._average_actions["Q65-60"].toolTip().startswith("Q65 with 60 s periods")
    finally:
        _teardown(eng)


def test_off_by_default_no_engine_change_no_buffer(qapp, monkeypatch):
    settings = _Settings(mode="FT8")
    eng = _build(monkeypatch, settings)
    try:
        assert eng.average_menu == () and ad.enabled_average_modes(eng) == ()
        assert settings["average_modes"] == ""
        assert _checked(eng._mode_actions) == ("FT8", "FT4")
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
        eng._mode_actions["MSK144"].trigger()
        assert eng.mode == "MSK144" and eng.average_menu == ("Q65-30",)
        assert _checked(eng._average_actions) == ("Q65-30",)
        assert settings["period_modes"] == "FT4" and settings["mode"] == "MSK144"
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
        assert _checked(eng._mode_actions) == ("FT8", "FT4")
    finally:
        _teardown(eng)


def test_saved_average_modes_ignores_junk():
    assert ft8_window.saved_average_modes(_Settings()) == ()
    assert ft8_window.saved_average_modes(_Settings(average_modes="")) == ()
    assert ft8_window.saved_average_modes(_Settings(average_modes="JT4A,FT8,Q65-60")) == ("Q65-60",)
    assert ft8_window.saved_average_modes(_Settings(average_modes=["JT65", "Q65-30"])) \
        == ("Q65-30", "JT65")
    assert average_menu.SETTINGS_KEY == "average_modes"


def test_existing_mode_settings_unchanged_by_average_choice(qapp, monkeypatch):
    settings = _Settings(mode="FT8", period_modes="FT8")
    eng = _build(monkeypatch, settings)
    try:
        before = (settings["mode"], settings["period_modes"])
        eng._average_actions["JT65"].trigger()
        eng._average_actions["JT65"].trigger()
        assert (settings["mode"], settings["period_modes"]) == before == ("FT8", "FT8")
        assert ft8_window.saved_modes(settings) == ("FT8",)
    finally:
        _teardown(eng)
