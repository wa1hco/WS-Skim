# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""Status-only main window, the Roster window, and MSK144 band limits."""
from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ws_skim.gui import status_panel as sp  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
T0 = 1_700_000_010.0


class _Settings(dict):
    def value(self, key, default=None, type=None):
        v = self.get(key, default)
        if type is bool and isinstance(v, str):
            return v.lower() in ("1", "true", "yes")
        return v

    def setValue(self, key, value):
        self[key] = value


@pytest.fixture
def qapp():
    from PyQt5 import QtWidgets
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)


# ── Status rows (pure) ─────────────────────────────────────────────────────

def test_iq_health_levels():
    eng = SimpleNamespace(source_mode="idle", sample_rate=48000.0, _iq_abs_sample=0)
    assert sp.iq_health(eng, 0.0) == ("no source", sp.OFF)
    eng.source_mode = "radio"
    assert sp.iq_health(eng, 100.0)[1] == sp.WARN            # just started
    eng._iq_abs_sample = 48000 * 2
    text, level = sp.iq_health(eng, 102.0)
    assert level == sp.OK and "48.0 kS/s" in text and "100%" in text
    eng._iq_abs_sample += int(48000 * 0.7 * 3)                # 70% for 3 s
    assert sp.iq_health(eng, 105.0)[1] == sp.WARN
    eng._iq_abs_sample += 0                                   # stalled
    for t in (106.0, 107.0, 108.0, 109.0):
        text, level = sp.iq_health(eng, t)
    assert level == sp.ERR and "no data" in text


def test_reporting_rows():
    rpt = SimpleNamespace(
        wsjtx_enabled=True, wsjtx_host="224.0.0.73", wsjtx_port=2237, stat_udp_sent=1234,
        instance_ids=lambda: ["SKIM-FLEX-20m-FT8-74"], pskreporter_enabled=False,
        dx_enabled=True, stat_dx_status="connected: dxc.ve7cc.net:7373", stat_dx_sent=7,
        stat_psk_uploaded=0, stat_psk_queued=0, stat_last_psk_time="", stat_last_error="")
    rows = sp.reporting_rows(rpt)
    assert rows["udp"].value == "on ↔ 224.0.0.73:2237 · 1,234 sent"
    assert rows["udp"].level == sp.OK and "SKIM-FLEX-20m-FT8-74" in rows["udp"].tip
    assert rows["psk"].value == "off" and rows["psk"].level == sp.OFF
    assert rows["dx"].level == sp.OK and "7 spots" in rows["dx"].value
    assert rows["error"].value == "none"
    rpt.stat_last_error = "UDP send: network unreachable"
    rows = sp.reporting_rows(rpt)
    assert rows["udp"].level == sp.ERR and rows["error"].level == sp.ERR
    assert sp.reporting_rows(None)["udp"].level == sp.OFF


def test_band_row_names_the_band_not_the_dial_frequency():
    class Combo:
        def currentText(self):
            return "6m    50.313 MHz"
    eng = SimpleNamespace(mode="FT8", period_modes=("FT8",), calling_freq_mhz=50.313,
                          _band_combo=Combo())
    assert sp.band_text(eng) == "6 m · FT8"
    eng.calling_freq_mhz = 144.174
    assert sp.band_text(eng) == "2 m · FT8"
    eng.calling_freq_mhz = 432.174
    assert sp.band_text(eng) == "70 cm · FT8"
    eng.calling_freq_mhz = None                     # unknown: the toolbar's band word only
    assert sp.band_text(eng) == "6m · FT8"


def test_status_rows_modes_and_filtered(monkeypatch):
    from ws_skim.decode import ft8_engine
    eng = SimpleNamespace(source_mode="radio", sample_rate=48000.0, _iq_abs_sample=0,
                          mode="FT8", period_modes=("FT8", "FT4"),
                          _ft8_filtered={"ap": 3, "call": 1}, reporter=None)
    monkeypatch.setattr(ft8_engine, "decode_rates", lambda e: {"FT8": 312.0, "FT4": 48.0})
    rows = sp.status_rows(eng, now=1.0)
    assert rows["band"].value == "FT8 + FT4"
    assert rows["decodes"].value == "FT8 312/min · FT4 48/min"
    assert rows["filtered"].value == "4 since start" and "ap 3" in rows["filtered"].tip
    assert rows["channels"].level == sp.OFF                  # not MSK144
    assert set(rows) == {k for k, _t, _tip in sp.ROWS}
    eng.source_mode = "idle"
    assert sp.status_rows(eng)["receiver"].value.startswith("none")
    assert rows["averaging"].value == "off" and rows["averaging"].level == sp.OFF


def test_averaging_row_shows_last_period_and_running_totals(monkeypatch):
    from ws_skim.decode import average_dispatch as ad
    from ws_skim.decode import ft8_engine
    monkeypatch.setattr(ft8_engine, "decode_rates", lambda e: {"FT8": 10.0})
    eng = SimpleNamespace(source_mode="radio", sample_rate=48000.0, _iq_abs_sample=0,
                          mode="FT8", period_modes=("FT8",), average_modes=(),
                          reporter=None)
    # Off (and hidden) until a Q65 / JT65 / JT4 mode is ticked.
    assert sp.averaging_text(eng) == ("off", sp.OFF, "")
    assert sp.status_rows(eng)["averaging"].level == sp.OFF
    eng.average_modes = ("Q65-60A", "JT4F")
    text, level, tip = sp.averaging_text(eng)
    assert text == "waiting for first period" and level == sp.WARN and "first period" in tip
    ad._publish(eng, "Q65-60A", ["a"], ["c1", "c2", "c3", "c4"], 1_700_000_000, 0.2, 1.0)
    ad._publish(eng, "JT4F", [], ["c1", "c2"], 1_700_000_000, 0.2, 1.0)
    text, level, tip = sp.averaging_text(eng)
    assert text == "Q65-60A 1/4 · JT4F 0/2"
    assert level == sp.OK                          # a decode in the last period
    assert "Q65-60A: 1 decoded of 4 found in 1 period" in tip
    assert "JT4F: 0 decoded of 2 found in 1 period" in tip
    ad._publish(eng, "Q65-60A", [], ["c1"], 1_700_000_060, 0.2, 1.0)
    text, level, tip = sp.averaging_text(eng)
    assert text == "Q65-60A 0/1 · JT4F 0/2"
    assert level == sp.WARN                        # last period had no decode
    assert "Q65-60A: 1 decoded of 5 found in 2 periods" in tip
    row = sp.status_rows(eng)["averaging"]
    assert row.value == text and row.level == level and "Since start" in row.tip


def test_status_panel_widgets(qapp, monkeypatch):
    from PyQt5 import QtWidgets
    from ws_skim.decode import ft8_engine
    monkeypatch.setattr(ft8_engine, "decode_rates", lambda e: {})

    class Eng(QtWidgets.QMainWindow):
        source_mode = "idle"
        mode = "MSK144"
        sample_rate = 48000.0
        reporter = None

    eng = Eng()
    for name in ("_receiver_label", "tuned_freq_label", "_msk_monitor_label",
                 "utc_clock_label"):
        setattr(eng, name, QtWidgets.QLabel("—"))
    panel = sp.build_status_panel(eng)
    eng.setCentralWidget(panel)
    eng.show()
    sp.update_status_panel(eng)
    dot, name, value, _tip = eng._status_widgets["udp"]
    assert name.text() == "WSJT-X UDP" and value.text() == "not started"
    assert sp.LEVEL_COLORS[sp.OFF] in dot.text()
    assert "Status: off" in value.toolTip() and "WS Hub" in value.toolTip()
    assert eng._status_widgets["channels"][2].isVisible()       # MSK144: shown
    assert eng._status_widgets["receiver"][2] is eng._receiver_label
    eng.mode = "FT8"
    eng.period_modes = ("FT8",)
    sp.update_status_panel(eng)
    assert not eng._status_widgets["channels"][2].isVisible()
    assert not eng._status_widgets["averaging"][2].isVisible()
    eng.average_modes = ("JT4F",)
    sp.update_status_panel(eng)
    assert eng._status_widgets["averaging"][2].isVisible()
    assert eng._status_widgets["averaging"][2].text() == "waiting for first period"
    eng.hide()


def test_status_window_is_resizable(qapp, monkeypatch):
    """The status window can grow and shrink; saved geometry is restored."""
    from PyQt5 import QtWidgets
    from ws_skim.decode import ft8_engine
    monkeypatch.setattr(ft8_engine, "decode_rates", lambda e: {})

    class Eng(QtWidgets.QMainWindow):
        source_mode = "idle"
        mode = "MSK144"
        sample_rate = 48000.0
        reporter = None

    eng = Eng()
    for name in ("_receiver_label", "tuned_freq_label", "_msk_monitor_label",
                 "utc_clock_label"):
        setattr(eng, name, QtWidgets.QLabel("—"))
    sp.attach_status_panel(eng)
    eng.show()
    qapp.processEvents()
    eng.resize(900, 800)
    qapp.processEvents()
    assert [eng.width(), eng.height()] == [900, 800]
    geo = eng.saveGeometry()
    eng.resize(400, 320)
    qapp.processEvents()
    assert eng.width() == 400 and eng.height() == 320
    assert eng.width() >= sp._STATUS_MIN_SIZE.width()
    assert eng.height() >= sp._STATUS_MIN_SIZE.height()
    assert isinstance(eng.centralWidget(), QtWidgets.QScrollArea)
    eng.restoreGeometry(geo)
    qapp.processEvents()
    assert [eng.width(), eng.height()] == [900, 800]
    eng.hide()


def test_clamp_and_step_zoom():
    assert sp.clamp_zoom(None) == 100
    assert sp.clamp_zoom("125") == 125
    assert sp.clamp_zoom(73) == 70
    assert sp.clamp_zoom(999) == 250
    assert sp.clamp_zoom("nope") == 100
    assert sp.next_zoom(100, 1) == 110
    assert sp.next_zoom(250, 1) == 250
    assert sp.next_zoom(70, -1) == 70
    assert sp.next_zoom(110, -1) == 100


def _status_eng():
    from PyQt5 import QtWidgets

    class Eng(QtWidgets.QMainWindow):
        source_mode = "idle"
        mode = "MSK144"
        sample_rate = 48000.0
        reporter = None

    eng = Eng()
    for name in ("_receiver_label", "tuned_freq_label", "_msk_monitor_label",
                 "utc_clock_label"):
        setattr(eng, name, QtWidgets.QLabel("—"))
    return eng


def test_status_zoom_shortcuts_fonts_and_persist(qapp, monkeypatch):
    """Ctrl +/− / 0 zoom the status fonts; the size is saved and restored."""
    from PyQt5 import QtCore
    from PyQt5.QtTest import QTest
    from ws_skim.decode import ft8_engine
    import ws_skim.gui.visualizer as vis
    monkeypatch.setattr(ft8_engine, "decode_rates", lambda e: {})
    settings = _Settings()
    monkeypatch.setattr(vis, "_SETTINGS", settings)

    eng = _status_eng()
    view = eng.menuBar().addMenu("&View")
    sp.attach_status_panel(eng)
    sp.setup_status_zoom(eng, view)
    eng.show()
    qapp.processEvents()
    assert eng._status_zoom == 100
    assert eng._status_widgets["udp"][1].font().pointSize() == 11
    items = [a.text().replace("&", "") for a in view.actions()]
    assert items[-3:] == ["Zoom In", "Zoom Out", "Reset Zoom"]

    in_seqs = {s.toString() for s in eng._status_zoom_in_action.shortcuts()}
    out_seqs = {s.toString() for s in eng._status_zoom_out_action.shortcuts()}
    reset_seqs = {s.toString() for s in eng._status_zoom_reset_action.shortcuts()}
    assert any(s.replace(" ", "") in {"Ctrl+=", "Ctrl++"} or "+" in s for s in in_seqs)
    assert "Ctrl+=" in in_seqs or "Ctrl++" in in_seqs
    assert any(s.replace(" ", "") == "Ctrl+-" or s.endswith("+-") for s in out_seqs)
    assert any(s.replace(" ", "") == "Ctrl+0" or s.endswith("+0") for s in reset_seqs)

    from ws_skim.gui import ws_style
    body0 = eng._status_widgets["udp"][1].font().pointSize()
    assert eng._status_head.font().pointSize() == ws_style.TITLE_PT
    assert eng._status_head.font().bold()
    QTest.keyClick(eng, QtCore.Qt.Key_Equal, QtCore.Qt.ControlModifier)
    qapp.processEvents()
    assert eng._status_zoom == 110
    assert settings[sp.ZOOM_KEY] == 110
    assert eng._status_widgets["udp"][1].font().pointSize() > body0
    assert eng._status_head.font().pointSize() == sp._scaled_pt(ws_style.TITLE_PT, 110)
    # 16 * 1.10 = 17.6 -> 18

    eng._status_zoom_in_action.trigger()
    qapp.processEvents()
    assert eng._status_zoom == 125
    sp.zoom_in_status(eng)
    assert eng._status_zoom == 150
    # Still shrinkable at large zoom (scroll + wrap).
    eng.resize(400, 320)
    qapp.processEvents()
    assert [eng.width(), eng.height()] == [400, 320]

    QTest.keyClick(eng, QtCore.Qt.Key_0, QtCore.Qt.ControlModifier)
    qapp.processEvents()
    assert eng._status_zoom == 100
    assert eng._status_widgets["udp"][1].font().pointSize() == 11

    # Bounds: cannot go past 70% or 250%.
    apply = sp.apply_status_zoom
    apply(eng, 70)
    assert not eng._status_zoom_out_action.isEnabled()
    assert sp.zoom_out_status(eng) == 70
    apply(eng, 250)
    assert not eng._status_zoom_in_action.isEnabled()
    assert sp.zoom_in_status(eng) == 250
    assert eng._status_head.font().pointSize() == sp._scaled_pt(ws_style.TITLE_PT, 250)  # 16 × 250%
    eng.hide()

    # A new window restores the saved zoom (250).
    eng2 = _status_eng()
    view2 = eng2.menuBar().addMenu("&View")
    sp.attach_status_panel(eng2)
    sp.setup_status_zoom(eng2, view2)
    assert eng2._status_zoom == 250
    assert eng2._status_widgets["udp"][1].font().pointSize() == int(11 * 2.5 + 0.5)
    eng2.hide()


# ── Roster (in-memory list + View → Roster server) ─────────────────────────

def _list():
    from ws_skim.roster.model import DecodeList
    return DecodeList()


def _add(t, epoch, snr, msg="CQ K1ABC FN42", mode="FT8", khz=14075.0, df=1000):
    import time
    return t.add_decode(epoch=epoch, utc_time=time.strftime("%H:%M:%S", time.gmtime(epoch)),
                        mode=mode, radio_khz=khz, df_hz=df, message=msg, snr=snr,
                        now=T0 + 60)


def test_decode_list_counts_and_trim():
    from ws_skim.roster.model import DecodeList
    t = DecodeList(max_rows=3)
    _add(t, T0, 0)
    assert t.recent_count(40, now=T0 + 10) == 1
    assert t.recent_count(40, mode="MSK144", now=T0 + 10) == 0
    for k in range(1, 5):
        _add(t, T0 + 15 * k, 0)
    assert len(t) == 3
    assert min(r.epoch for r in t.records()) == T0 + 30
    assert t.recent_count(40, now=T0 + 60) == 3
    t.recolor(now=T0 + 600)   # no-op, must not raise
    t.clear()
    assert len(t) == 0 and t.recent_count(40, now=T0 + 60) == 0


def test_roster_queue_records():
    from ws_skim.roster.model import add_queue_record
    t = _list()
    add_queue_record(t, {"mode": "FT8", "message": "CQ K1ABC FN42", "radio_khz": 14075.5,
                            "audio_hz": 1500.0, "jt9_snr": -7, "utc_time": "22:13:30",
                            "timestamp": "2023-11-14_22:13:30"}, 14.074)
    add_queue_record(t, {"mode": "MSK144", "message": "W1AW K2AA R-03",
                            "radio_khz": 50260.4, "jt9_snr": 2, "utc_time": "22:13:30",
                            "t_sec": 4.0, "theta_deg": 45.0, "wav_path": "/x/y.wav"}, 50.260)
    by_mode = {r.mode: r for r in t.records()}
    assert by_mode["FT8"].df_hz == 1500 and by_mode["FT8"].snr == -7
    assert by_mode["MSK144"].df_hz == 400
    assert by_mode["MSK144"].theta_deg == 45.0
    assert by_mode["MSK144"].wav_path == "/x/y.wav" and by_mode["FT8"].wav_path is None
    assert by_mode["FT8"].call == "K1ABC" and by_mode["MSK144"].call == "K2AA"


def test_roster_window_visibility_setting(qapp, monkeypatch):
    from PyQt5 import QtWidgets
    import ws_skim.gui.visualizer as vis
    from ws_skim.gui import roster_window as rw
    for saved, shown in (({}, True), ({rw.VISIBLE_KEY: "false"}, False)):
        monkeypatch.setattr(vis, "_SETTINGS", _Settings(saved))
        eng = QtWidgets.QMainWindow()
        act = QtWidgets.QAction("Roster", eng, checkable=True)
        try:
            rw.setup_roster_window(eng, act)
            assert type(eng.decode_panel).__name__ == "DecodeList"
            assert eng.decode_panel is eng._roster_session.decodes
            assert eng._roster_win.isVisible() is shown and act.isChecked() is shown
            assert eng._roster_win.windowTitle() == "WS Skim — Roster"
            assert eng._roster_server.port not in (8787, 8790)
            assert eng._roster_server.url.startswith("http://127.0.0.1:")
        finally:
            timer = getattr(eng, "_roster_watch_timer", None)
            if timer is not None:
                timer.stop()
            if getattr(eng, "_roster_server", None) is not None:
                eng._roster_server.stop()
            eng.deleteLater()
            qapp.processEvents()


# ── MSK144 bands ───────────────────────────────────────────────────────────

def test_msk144_offered_on_6_2_and_1p25_m_only():
    from ws_skim.gui import bands as ui_bands
    assert [f for _l, f, _s in ui_bands.MSK144_BANDS] == [50.260, 144.150, 222.090]
    for f in (50.260, 50.313, 144.174, 222.090):
        assert ui_bands.msk144_allowed(f), f
    for f in (28.145, 28.074, 14.074, 70.230, 432.360, None, "x"):
        assert not ui_bands.msk144_allowed(f), f
    assert ui_bands.msk144_band_for(50.313) == 50.260
    assert ui_bands.msk144_band_for(144.174) == 144.150
    assert ui_bands.msk144_band_for(14.074) is None


def _mode_eng(qapp, mode="FT8", freq=14.074):
    from PyQt5 import QtWidgets

    class Eng(QtWidgets.QMainWindow):
        _ft8_result = None

        def set_mode(self, m):
            self.mode = m
            self.period_modes = (m,) if m != "MSK144" else ()

        def set_period_modes(self, ms):
            self.period_modes = tuple(ms)
            self.mode = ms[0]

        def set_blanker(self, b):
            pass

    eng = Eng()
    eng.mode = mode
    eng.period_modes = ()
    eng.calling_freq_mhz = freq
    eng.sample_rate = 48000.0
    return eng


def _cleanup(eng):
    for name in ("_band_activity_win", "_ft8_win"):
        w = getattr(eng, name, None)
        for t in ("_ba_timer", "_ft8_timer"):
            timer = getattr(w, t, None)
            if timer is not None:
                timer.stop()
        if w is not None:
            w._parent_win = None
            w.hide()
    eng._ft8_rate_timer.stop()


def test_msk144_menu_disabled_off_vhf_and_old_saved_msk144_starts_all_three(qapp, monkeypatch):
    import ws_skim.gui.visualizer as vis
    from ws_skim.gui import ft8_window
    settings = _Settings(mode="MSK144", calling_freq_mhz=432.360)
    monkeypatch.setattr(vis, "_SETTINGS", settings)
    eng = _mode_eng(qapp, mode="MSK144", freq=14.074)
    try:
        bar = eng.menuBar()
        view = bar.addMenu("&View")
        bar.addMenu("&Diagnostics")
        ft8_window.setup_ft8(eng, bar, view)
        assert eng.period_modes == ("FT8", "FT4")              # all three on
        act = eng._mode_actions["MSK144"]
        assert act.isChecked()                                # choice kept
        assert not act.isEnabled() and "6 m, 2 m and 1.25 m" in act.toolTip()
        # On 6 m (FT8 50.313) MSK144 is offered, still ticked, beside FT8/FT4.
        eng.calling_freq_mhz = 50.313
        ft8_window.update_msk144_action(eng)
        assert act.isEnabled() and act.isChecked() and eng._msk144_alongside
        # MSK144 on its own: untick FT8 and FT4.  It stays on 6 m.
        eng._mode_actions["FT8"].trigger()
        eng._mode_actions["FT4"].trigger()
        assert eng.mode == "MSK144" and settings["calling_freq_mhz"] == 50.260
        assert act.isEnabled() and act.isChecked()
    finally:
        _cleanup(eng)


def test_old_saved_msk144_on_2m_starts_all_three(qapp, monkeypatch):
    import ws_skim.gui.visualizer as vis
    from ws_skim.gui import ft8_window
    monkeypatch.setattr(vis, "_SETTINGS", _Settings(mode="MSK144", calling_freq_mhz=144.150))
    eng = _mode_eng(qapp, mode="MSK144", freq=144.150)
    try:
        bar = eng.menuBar()
        ft8_window.setup_ft8(eng, bar, bar.addMenu("&View"))
        assert eng.period_modes == ("FT8", "FT4") and eng._msk144_alongside
        assert eng._mode_actions["MSK144"].isChecked()
        assert all(eng._mode_actions[m].isChecked() for m in ("FT8", "FT4"))
    finally:
        _cleanup(eng)


# ── The real main window, in a separate process (own settings) ────────────

_SMOKE = textwrap.dedent('''
    import os, sys, time, json
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    sys.path.insert(0, sys.argv[1])
    from PyQt5 import QtWidgets, QtCore
    app = QtWidgets.QApplication(sys.argv)
    from ws_skim.gui.visualizer import _SETTINGS
    w0 = QtWidgets.QWidget(); w0.setGeometry(40, 60, 420, 800)
    _SETTINGS.setValue("window_geometry", w0.saveGeometry())     # old main window
    from ws_skim.gui.visualizer import WSSkimVisualizer
    w = WSSkimVisualizer()
    w.show()
    for _ in range(10):
        app.processEvents(); time.sleep(0.02)
    w.update_displays()
    menus = {a.text().replace("&", ""): [x.text() for x in a.menu().actions()]
             for a in w.menuBar().actions() if a.menu()}
    w.resize(900, 800)
    for _ in range(8):
        app.processEvents()
    bigger = [w.width(), w.height()]
    w.resize(400, 320)
    for _ in range(8):
        app.processEvents()
    smaller = [w.width(), w.height()]
    out = {
        "central": sorted(w._status_widgets),
        "view": menus["View"],
        "roster": type(w.decode_panel).__name__,
        "roster_port": w._roster_server.port,
        "roster_visible": w._roster_win.isVisible(),
        "size": [w.width(), w.height()],
        "band": w._band_combo.currentText(),
        "modes": {m: cb.isChecked() for m, cb in w._mode_checkboxes.items()},
        "menubar": [a.text().replace("&", "") for a in w.menuBar().actions() if a.menu()],
        "file": menus["File"],
        "help": menus["Help"],
        "bigger": bigger,
        "smaller": smaller,
        "minimum": [w.minimumWidth(), w.minimumHeight()],
        "scroll": isinstance(w.centralWidget(), QtWidgets.QScrollArea),
        "view_zoom": [x for x in menus["View"] if "Zoom" in x],
        "zoom": w._status_zoom,
    }
    print("RESULT " + json.dumps(out)); sys.stdout.flush()
    os._exit(0)
''')


def test_real_main_window_is_status_only(tmp_path):
    script = tmp_path / "smoke.py"
    script.write_text(_SMOKE)
    env = dict(os.environ, HOME=str(tmp_path), XDG_CONFIG_HOME=str(tmp_path / ".config"),
               QT_QPA_PLATFORM="offscreen")
    p = subprocess.run([sys.executable, str(script), str(REPO)], env=env, cwd=str(tmp_path),
                       capture_output=True, text=True, timeout=180)
    line = next((x for x in p.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line is not None, p.stdout[-2000:] + p.stderr[-2000:]
    import json
    r = json.loads(line[7:])
    assert r["central"] == sorted(k for k, _t, _tip in sp.ROWS if k not in ("band", "utc"))
    assert r["view"][:2] == ["Band Activity", "Roster"]
    assert "Waterfall" not in r["view"]
    assert r["roster"] == "DecodeList" and r["roster_visible"]
    assert r["roster_port"] not in (8787, 8790)
    assert r["size"][1] < 800                          # old tall geometry: position only
    assert r["band"]
    assert r["modes"] == {"FT8": True, "FT4": True, "MSK144": True}
    assert r["menubar"] == ["File", "Mode", "View", "Diagnostics", "Help"]
    assert not any("Flex Radio" in x or "USRP" in x for x in r["file"])
    assert not any("Update" in x for x in r["help"])
    assert r["bigger"] == [900, 800]
    assert r["smaller"] == [400, 320]
    assert r["minimum"][0] <= 400 and r["minimum"][1] <= 320
    assert r["scroll"]
    assert r["view_zoom"] == ["Zoom In", "Zoom Out", "Reset Zoom"]
    assert r["zoom"] == 100
