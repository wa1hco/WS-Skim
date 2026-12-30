# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit tests for the WS Hub-matched modular main window and Updates section."""
from __future__ import annotations

import os
import sys
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ws_skim import update_check as uc  # noqa: E402
from ws_skim.gui import status_panel as sp  # noqa: E402
from ws_skim.gui import update_ui  # noqa: E402
from ws_skim.gui.menus import build_menus  # noqa: E402
from ws_skim.gui.toolbar import build_band_toolbar  # noqa: E402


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


def _rel(tag: str, pub: str = "2026-12-17T18:00:00Z", notes: str = "Fix stuff") -> uc.Release:
    return uc.Release(
        tag=tag, name=tag, prerelease="-" in tag, html_url=uc.RELEASES_PAGE,
        notes=notes, installer_name=uc.LINUX_ASSET,
        installer_url=f"https://example.invalid/{tag}",
        installer_size=1024, sums_url="https://example.invalid/sums",
        published_at=pub,
    )


def _make_win(qapp, monkeypatch):
    from PyQt5 import QtWidgets
    import ws_skim.gui.visualizer as vis
    from ws_skim.decode import ft8_engine
    monkeypatch.setattr(vis, "_SETTINGS", _Settings())
    monkeypatch.setattr(ft8_engine, "decode_rates", lambda e: {"FT8": 12.0, "FT4": 3.0})
    monkeypatch.setattr(update_ui, "_auto_check_enabled", lambda: False)

    class Win(QtWidgets.QMainWindow):
        source_mode = "idle"
        mode = "FT8"
        period_modes = ("FT8", "FT4")
        calling_freq_mhz = 50.313
        center_freq_mhz = 50.294
        sample_rate = 96000.0
        _iq_abs_sample = 0
        _ft8_result = None
        reporter = None
        use_blocks = False

        def set_mode(self, m):
            self.mode = m
            self.period_modes = (m,) if m != "MSK144" else ()

        def set_period_modes(self, ms):
            self.period_modes = tuple(ms)
            self.mode = ms[0]

        def set_blanker(self, _b): pass
        def _on_open_capture(self): pass
        def _on_browse_captures(self): pass
        def _on_show_raw_power_toggled(self, _on): pass
        def set_block_pipeline_enabled(self, _on): pass
        def _on_about(self): pass
        def on_band_changed(self, _idx): pass

    w = Win()
    for name in ("_receiver_label", "tuned_freq_label", "_msk_monitor_label", "utc_clock_label"):
        setattr(w, name, QtWidgets.QLabel("—"))
    menus = build_menus(w)
    build_band_toolbar(w)
    sp.attach_status_panel(w)
    return w, menus


def test_menu_bar_order_and_contents(qapp, monkeypatch):
    from PyQt5 import QtWidgets
    w, menus = _make_win(qapp, monkeypatch)
    mode_menu = QtWidgets.QMenu("&Mode", w)
    menus["menu_bar"].insertMenu(menus["view_menu"].menuAction(), mode_menu)
    titles = [a.text().replace("&", "") for a in w.menuBar().actions() if a.menu()]
    assert titles == ["File", "Mode", "View", "Diagnostics", "Help"]
    assert titles[-1] == "Help"

    file_items = [a.text() for a in w.menuBar().actions()[0].menu().actions() if a.text()]
    for rx in ("Flex Radio", "USRP B210", "Airspy HF+", "KiwiSDR", "WAV File"):
        assert rx not in file_items
    assert "Captures" in file_items and "Screenshots" in file_items and "Quit" in file_items

    help_items = [a.text() for a in w.menuBar().actions()[-1].menu().actions() if a.text()]
    assert help_items == ["About WS Skim"]
    w.deleteLater()


def test_modular_sections_and_tooltips(qapp, monkeypatch):
    w, _menus = _make_win(qapp, monkeypatch)
    titles = [g.title() for g in w._section_groups]
    assert titles == ["Receiver", "Bands && Modes", "Decoding", "Spots and reporting", "Updates"]
    for g in w._section_groups:
        assert g.toolTip(), g.title()
    for ctrl in (w._source_combo, w._source_configure_btn, w._band_combo,
                 w._updates_list, w._updates_check_btn, w._updates_install_btn, w._updates_back_btn):
        assert ctrl.toolTip()
    assert set(w._mode_checkboxes) == {"FT8", "FT4", "MSK144"}
    assert not w._source_configure_btn.isEnabled()      # idle
    sp.sync_source_controls(w, "sdrmanager")
    assert w._source_configure_btn.isEnabled()
    assert "SDR Manager" in w._source_configure_btn.toolTip()
    w.deleteLater()


def test_mode_checkbox_bidirectional_sync(qapp, monkeypatch):
    from ws_skim.gui import ft8_window
    w, menus = _make_win(qapp, monkeypatch)
    ft8_window.setup_ft8(w, menus["menu_bar"], menus["view_menu"])
    ft8_window.sync_mode_checkboxes(w)
    try:
        assert all(w._mode_checkboxes[m].isChecked() for m in ("FT8", "FT4", "MSK144"))
        # Menu -> checkbox
        w._mode_actions["FT4"].trigger()
        assert not w._mode_checkboxes["FT4"].isChecked()
        # Checkbox -> menu
        w._mode_checkboxes["FT4"].click()
        assert w._mode_actions["FT4"].isChecked()
        assert w._mode_checkboxes["FT4"].isChecked()
        # Off VHF: MSK144 checkbox disabled like menu action
        w.calling_freq_mhz = 14.074
        ft8_window.update_msk144_action(w)
        assert not w._mode_checkboxes["MSK144"].isEnabled()
        assert not w._mode_actions["MSK144"].isEnabled()
    finally:
        for name in ("_band_activity_win", "_ft8_win"):
            sub = getattr(w, name, None)
            for t in ("_ba_timer", "_ft8_timer"):
                timer = getattr(sub, t, None)
                if timer is not None:
                    timer.stop()
            if sub is not None:
                sub._parent_win = None
                sub.hide()
        if hasattr(w, "_ft8_rate_timer"):
            w._ft8_rate_timer.stop()
        w.deleteLater()


def test_banner_states():
    eng = SimpleNamespace(source_mode="idle", calling_freq_mhz=50.313, _available_update_tag="")
    txt, lvl, _tip = sp.banner_state(eng)
    assert lvl == "default" and "Choose a receiver" in txt

    eng._available_update_tag = "v0.1.4-test.58"
    txt, lvl, _tip = sp.banner_state(eng)
    assert lvl == "warn" and "v0.1.4-test.58" in txt

    eng.source_mode = "sdrmanager"
    txt, lvl, _tip = sp.banner_state(eng, iq_txt="no data for 4 s", iq_level=sp.ERR)
    assert lvl == "err" and "no IQ data" in txt

    txt, lvl, _tip = sp.banner_state(eng, iq_txt="starting… (96 kS/s expected)", iq_level=sp.WARN)
    assert lvl == "busy" and "Starting SDR Manager" in txt

    txt, lvl, _tip = sp.banner_state(eng, iq_txt="50.0 kS/s · 52% of 96 kS/s", iq_level=sp.WARN)
    assert lvl == "warn" and "degraded" in txt

    txt, lvl, _tip = sp.banner_state(eng, iq_txt="96.0 kS/s · 100% of 96 kS/s", iq_level=sp.OK)
    assert lvl == "warn" and "v0.1.4-test.58" in txt

    eng._available_update_tag = ""
    txt, lvl, _tip = sp.banner_state(eng, iq_txt="96.0 kS/s · 100% of 96 kS/s", iq_level=sp.OK)
    assert lvl == "ok" and "SDR Manager is connected" in txt and "6 m" in txt


def test_udp_row_is_outbound_to_ws_hub():
    rpt = SimpleNamespace(
        wsjtx_enabled=True, wsjtx_host="224.0.0.73", wsjtx_port=2237, stat_udp_sent=42,
        instance_ids=lambda: ["SKIM-FLEX-6m-FT8"], stat_last_error="",
    )
    rows = sp.reporting_rows(rpt)
    assert rows["udp"].value == "on → 224.0.0.73:2237 · 42 sent"
    assert "↔" not in rows["udp"].value and "click-to-work" not in rows["udp"].value
    assert set(rows) == {"udp", "error"}
    assert "psk" not in {k for k, _t, _tip in sp.ROWS} and "dx" not in {k for k, _t, _tip in sp.ROWS}
    assert "audio" not in {k for k, _t, _tip in sp.ROWS}


def test_build_release_rows_and_updates_section_interactions(qapp, monkeypatch):
    r58 = _rel("v0.1.4-test.58", "2026-12-17T20:00:00Z", "New UI and Flex recovery.")
    r57 = _rel("v0.1.4-test.57", "2026-12-17T15:00:00Z", "Mode checkboxes.")
    r56 = _rel("v0.1.4-test.56", "2026-12-14T18:00:00Z", "One-click roster.")
    rows = uc.build_release_rows("v0.1.4-test.57", [r56, r58, r57])
    assert [(r.tag, r.relation) for r in rows] == [
        ("v0.1.4-test.58", "available"),
        ("v0.1.4-test.57", "this copy"),
        ("v0.1.4-test.56", "older"),
    ]
    assert "New UI and Flex recovery." in rows[0].notes_tooltip()

    w, _menus = _make_win(qapp, monkeypatch)
    w.show()
    update_ui.apply_release_rows(w, rows, r58)
    qapp.processEvents()

    assert w._updates_list.currentRow() == 0
    assert w._updates_install_btn.isVisible() and w._updates_install_btn.isEnabled()
    assert w._updates_back_btn.isEnabled()
    assert w._update_mark_label.isVisible()
    assert "newer" in w._updates_summary_label.text()
    assert "New UI and Flex recovery." in w._updates_list.item(0).toolTip()

    w._updates_list.setCurrentRow(1)
    qapp.processEvents()
    assert not w._updates_install_btn.isVisible()
    assert "already on this PC" in w._updates_summary_label.text()
    assert w._updates_back_btn.isEnabled() and "v0.1.4-test.56" in w._updates_back_btn.toolTip()

    w._updates_list.setCurrentRow(2)
    qapp.processEvents()
    assert not w._updates_install_btn.isVisible()
    assert "older copy" in w._updates_summary_label.text()

    picked = []
    monkeypatch.setattr(update_ui, "_begin_install", lambda win, rel: picked.append(rel.tag))
    update_ui.install_rollback(w)
    w._updates_list.setCurrentRow(0)
    update_ui.install_selected_update(w)
    assert picked == ["v0.1.4-test.56", "v0.1.4-test.58"]

    rows_up = uc.build_release_rows("v0.1.4-test.57", [r57, r56])
    update_ui.apply_release_rows(w, rows_up, None)
    qapp.processEvents()
    assert not w._update_mark_label.isVisible()
    assert not w._updates_install_btn.isVisible()
    assert "Up to date" in w._updates_status_label.text()

    update_ui.apply_release_rows(w, rows_up, None, error="HTTP 403 rate limit")
    assert "HTTP 403 rate limit" in w._updates_status_label.text()
    w.hide()
    w.deleteLater()

def test_band_is_read_only_for_sdr_manager_and_editable_for_wav(qapp, monkeypatch):
    w, _menus = _make_win(qapp, monkeypatch)
    for source, freq, label in (("sdrmanager", 7.074, "40 m"),
                                ("sdrmanager", 144.174, "2 m")):
        w.calling_freq_mhz = freq
        sp.sync_source_controls(w, source)
        assert w._band_combo.isHidden()
        assert not w._band_combo.isEnabled()
        assert not w._band_readonly.isHidden()
        assert w._band_readonly.text() == label

    sp.sync_source_controls(w, "wav")
    assert not w._band_combo.isHidden()
    assert w._band_combo.isEnabled()
    assert w._band_readonly.isHidden()

    sp.sync_source_controls(w, "sdrmanager")
    assert w._band_combo.isHidden()
    assert not w._band_readonly.isHidden()
    w.deleteLater()
