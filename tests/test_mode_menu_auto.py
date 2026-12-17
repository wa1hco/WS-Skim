"""Mode menu: FT8, FT4 and MSK144 as three independent check marks, all on by
default; settings migration; band changes; MSK144 on its own."""
from __future__ import annotations

import os
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ws_skim.decode import msk_alongside  # noqa: E402
from ws_skim.gui import ft8_window  # noqa: E402
from ws_skim.sources import rates  # noqa: E402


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
        calling_freq_mhz = 50.313
        sample_rate = 96_000
        source_mode = "sdrconnect"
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


def _build(monkeypatch, settings, freq=50.313):
    import ws_skim.gui.visualizer as vis
    monkeypatch.setattr(vis, "_SETTINGS", settings)
    eng = _window_class()()
    eng.calling_freq_mhz = freq
    bar = eng.menuBar()
    view = bar.addMenu("&View")
    bar.addMenu("&Diagnostics")
    ft8_window.setup_ft8(eng, bar, view)
    return eng


def _checked(eng):
    return tuple(m for m in ("FT8", "FT4", "MSK144") if eng._mode_actions[m].isChecked())


def _standalone(eng):
    return eng.mode == "MSK144" and not eng.period_modes


def _band(eng, freq):
    """The band changed (Band pulldown or a receiver that follows the radio)."""
    eng.calling_freq_mhz = freq
    ft8_window.update_msk144_action(eng)


# ── menu and default ─────────────────────────────────────────────────────

def test_menu_has_three_independent_check_marks_all_on_by_default(qapp, monkeypatch):
    eng = _build(monkeypatch, _Settings())
    try:
        menu = next(a.menu() for a in eng.menuBar().actions()
                    if a.menu() is not None and a.text().replace("&", "") == "Mode")
        texts = [("-" if a.isSeparator() else a.text()) for a in menu.actions()]
        assert texts[:4] == ["FT8", "FT4", "MSK144", "-"]
        assert "MSK144 alongside FT8/FT4" not in texts
        assert _checked(eng) == ("FT8", "FT4", "MSK144")
        assert eng.period_modes == ("FT8", "FT4")
        assert eng._msk144_alongside and msk_alongside.plan(eng).active
    finally:
        _teardown(eng)


@pytest.mark.parametrize("old", [
    {},
    {"mode": "MSK144"},                                   # the old trap
    {"mode": "MSK144", "calling_freq_mhz": 50.260},
    {"mode": "FT8", "period_modes": "FT8,FT4", "msk144_alongside": False},
    {"mode": "FT8", "period_modes": "FT8"},
    {"mode": "FT4", "period_modes": "FT4", "msk144_alongside": True},
])
def test_upgrade_from_older_settings_starts_with_all_three(qapp, monkeypatch, old):
    settings = _Settings(**old)
    eng = _build(monkeypatch, settings)
    try:
        assert _checked(eng) == ("FT8", "FT4", "MSK144")
        assert eng.period_modes == ("FT8", "FT4") and eng._msk144_alongside
        assert settings["decode_modes"] == "FT8,FT4,MSK144"
    finally:
        _teardown(eng)


def test_choices_made_after_the_upgrade_are_remembered(qapp, monkeypatch):
    settings = _Settings(mode="MSK144")
    eng = _build(monkeypatch, settings)
    try:
        eng._mode_actions["MSK144"].trigger()             # operator unticks MSK144
        assert settings["decode_modes"] == "FT8,FT4"
    finally:
        _teardown(eng)
    eng = _build(monkeypatch, settings)                   # next start
    try:
        assert _checked(eng) == ("FT8", "FT4")
        assert eng.period_modes == ("FT8", "FT4") and not eng._msk144_alongside
    finally:
        _teardown(eng)


def test_saved_msk144_alone_comes_back_alone(qapp, monkeypatch):
    eng = _build(monkeypatch, _Settings(decode_modes="MSK144"), freq=144.150)
    try:
        assert _checked(eng) == ("MSK144",) and _standalone(eng)
    finally:
        _teardown(eng)


# ── independent toggles ──────────────────────────────────────────────────

def test_ft8_ft4_toggles_never_untick_msk144_and_vice_versa(qapp, monkeypatch):
    eng = _build(monkeypatch, _Settings())
    try:
        acts = eng._mode_actions
        acts["FT8"].trigger()
        assert _checked(eng) == ("FT4", "MSK144") and eng._msk144_alongside
        acts["FT4"].trigger()                             # MSK144 alone now
        assert _checked(eng) == ("MSK144",) and _standalone(eng)
        acts["FT8"].trigger()
        assert _checked(eng) == ("FT8", "MSK144")
        assert eng.period_modes == ("FT8",) and eng._msk144_alongside
        acts["MSK144"].trigger()
        assert _checked(eng) == ("FT8",) and not eng._msk144_alongside
        acts["FT4"].trigger()
        assert _checked(eng) == ("FT8", "FT4") and not eng._msk144_alongside
        acts["MSK144"].trigger()
        assert _checked(eng) == ("FT8", "FT4", "MSK144") and eng._msk144_alongside
        assert eng.period_modes == ("FT8", "FT4")
    finally:
        _teardown(eng)


def test_unticking_ft8_and_ft4_runs_msk144_alone_on_each_msk_band(qapp, monkeypatch):
    for freq, calling in ((50.313, 50.260), (144.174, 144.150), (222.1, 222.090)):
        settings = _Settings()
        eng = _build(monkeypatch, settings, freq=freq)
        try:
            eng._mode_actions["FT8"].trigger()
            eng._mode_actions["FT4"].trigger()
            assert _standalone(eng), freq
            assert settings["calling_freq_mhz"] == calling
            assert settings["decode_modes"] == "MSK144"
            assert rates.needs_base_rate(eng)              # 48 kHz receiver is fine
            # Ticking FT8 again goes back to FT8 with MSK144 beside it.
            eng._mode_actions["FT8"].trigger()
            assert eng.period_modes == ("FT8",) and eng._msk144_alongside
        finally:
            _teardown(eng)


def test_last_mode_cannot_be_unticked(qapp, monkeypatch):
    eng = _build(monkeypatch, _Settings(decode_modes="FT4"))
    try:
        eng._mode_actions["FT4"].trigger()
        assert _checked(eng) == ("FT4",) and eng.period_modes == ("FT4",)
        eng._mode_actions["MSK144"].trigger()
        eng._mode_actions["FT4"].trigger()                # FT4 off, MSK144 alone
        assert _standalone(eng)
        eng._mode_actions["MSK144"].trigger()
        assert _checked(eng) == ("MSK144",) and _standalone(eng)
    finally:
        _teardown(eng)


# ── bands ────────────────────────────────────────────────────────────────

def test_band_change_6m_20m_6m_keeps_msk144(qapp, monkeypatch):
    settings = _Settings()
    eng = _build(monkeypatch, settings)
    try:
        eng._mode_actions["FT4"].trigger()                # FT8 + MSK144
        assert _checked(eng) == ("FT8", "MSK144")
        _band(eng, 14.074)                                # 20 m
        act = eng._mode_actions["MSK144"]
        assert _checked(eng) == ("FT8", "MSK144") and not act.isEnabled()
        assert "6 m, 2 m and 1.25 m" in act.toolTip()
        assert eng.period_modes == ("FT8",) and not msk_alongside.plan(eng).active
        assert settings["decode_modes"] == "FT8,MSK144"
        _band(eng, 50.313)                                # back to 6 m
        assert _checked(eng) == ("FT8", "MSK144") and act.isEnabled()
        assert eng._msk144_alongside and msk_alongside.plan(eng).active
    finally:
        _teardown(eng)


def test_msk144_alone_off_its_bands_runs_ft8_ft4_and_returns_alone(qapp, monkeypatch):
    settings = _Settings(decode_modes="MSK144")
    eng = _build(monkeypatch, settings)
    try:
        assert _standalone(eng)
        _band(eng, 14.074)
        assert eng.period_modes == ("FT8", "FT4")
        assert _checked(eng) == ("FT8", "FT4", "MSK144")   # FT8/FT4 shown in its place
        assert settings["decode_modes"] == "MSK144"       # the choice is kept
        # FT8 cannot be unticked here while FT4 is the only other one... both are on.
        _band(eng, 144.174)
        assert _standalone(eng) and _checked(eng) == ("MSK144",)
    finally:
        _teardown(eng)


def test_on_a_band_without_msk144_ft8_and_ft4_cannot_both_be_unticked(qapp, monkeypatch):
    eng = _build(monkeypatch, _Settings(decode_modes="FT8,MSK144"), freq=14.074)
    try:
        assert not eng._mode_actions["MSK144"].isEnabled()
        eng._mode_actions["FT8"].trigger()
        assert _checked(eng) == ("FT8", "MSK144") and eng.period_modes == ("FT8",)
    finally:
        _teardown(eng)


def test_choice_on_20m_after_msk144_alone_is_taken_from_what_is_shown(qapp, monkeypatch):
    eng = _build(monkeypatch, _Settings(decode_modes="MSK144"), freq=14.074)
    try:
        assert eng.period_modes == ("FT8", "FT4")
        eng._mode_actions["FT8"].trigger()                # FT8 off: FT4 stays
        assert eng.period_modes == ("FT4",) and _checked(eng) == ("FT4", "MSK144")
    finally:
        _teardown(eng)


# ── 48 kHz receiver ──────────────────────────────────────────────────────

def test_48khz_receiver_note_says_how_to_get_msk144(qapp, monkeypatch):
    eng = _build(monkeypatch, _Settings())
    try:
        eng.sample_rate = 48_000
        p = msk_alongside.plan(eng)
        assert not p.active
        assert "96 kHz" in p.note and "uncheck FT8 and FT4" in p.note
        assert "alongside" not in p.note
        eng._mode_actions["FT8"].trigger()
        eng._mode_actions["FT4"].trigger()
        assert _standalone(eng) and rates.needs_base_rate(eng)
    finally:
        _teardown(eng)


def test_msk144_tooltip_is_plain_operator_english(qapp, monkeypatch):
    eng = _build(monkeypatch, _Settings())
    try:
        tip = eng._mode_actions["MSK144"].toolTip()
        assert "uncheck FT8 and FT4" in tip and "96 kHz" in tip
        for bad in ("python -m", "--", "alongside FT8/FT4"):
            assert bad not in tip
    finally:
        _teardown(eng)
