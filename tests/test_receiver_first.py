"""Receiver-first selection: every receiver stays selectable, its menu text
says what it covers, the Band pulldown lists what it reaches, and picking it
returns to the band it last used."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

from ws_skim.sources import receiver_context as rc
from ws_skim.gui import bands as ui_bands

REPO = Path(__file__).resolve().parent.parent


# ── coverage text, derived from the band tables ───────────────────────────

def test_coverage_text_per_mode():
    ft8, msk = ui_bands.FT8_BANDS, ui_bands.MSK144_BANDS
    assert rc.coverage_text(ft8, "radio") == "HF, 6 m"
    assert rc.coverage_text(ft8, "kiwi") == "HF"
    assert rc.coverage_text(ft8, "airspy") == "HF"
    assert rc.coverage_text(ft8, "usrp") == "6 m and up"
    assert rc.coverage_text(ft8, "rtlsdr") == "6 m and up"
    assert rc.coverage_text(ft8, "sdrconnect") == "all bands"
    assert rc.coverage_text(msk, "radio") == "6 m"
    assert rc.coverage_text(msk, "usrp") == "all bands"        # all three MSK144 bands
    assert rc.coverage_text(msk, "kiwi") == ""


def test_menu_text_names_the_coverage_and_the_empty_case():
    assert rc.menu_text("radio", "FT8", ui_bands.FT8_BANDS) == "Flex Radio (HF, 6 m)"
    assert rc.menu_text("kiwi", "FT4", ui_bands.FT4_BANDS) == "KiwiSDR (HF)"
    assert rc.menu_text("kiwi", "MSK144", ui_bands.MSK144_BANDS) == "KiwiSDR (no MSK144 bands)"
    assert rc.menu_text("rtlsdr", "FT8", ui_bands.FT8_BANDS) == "NESDR Smart (RTL-SDR, 6 m and up)"


def test_every_receiver_in_the_tables_is_known():
    used = set()
    for table in ui_bands.BANDS_BY_MODE.values():
        for _l, _f, srcs in table:
            used |= set(srcs)
    assert used <= set(rc.RECEIVERS)


def test_reachable_bands_filters_receivers_only():
    flex = rc.reachable_bands(ui_bands.FT8_BANDS, "radio")
    assert flex and all("radio" in b[2] for b in flex)
    assert not any(b[1] > 60 for b in flex)
    assert rc.reachable_bands(ui_bands.FT8_BANDS, "wav") == list(ui_bands.FT8_BANDS)
    assert rc.reachable_bands(ui_bands.FT8_BANDS, "idle") == list(ui_bands.FT8_BANDS)


# ── remembered band per receiver (fake settings, fake window) ─────────────

class _Settings(dict):
    def value(self, key, default=None):
        return self.get(key, default)

    def setValue(self, key, value):
        self[key] = value


def test_pick_index_prefers_remembered_then_current_band_then_mode_band(monkeypatch):
    from ws_skim.gui import visualizer
    s = _Settings({rc.band_key("radio", "FT8"): 14.074})
    monkeypatch.setattr(visualizer, "_SETTINGS", s)
    bands = rc.reachable_bands(ui_bands.FT8_BANDS, "radio")
    i = rc.pick_index(bands, "radio", "FT8", 7.074, 3.573, True)
    assert bands[i][1] == 14.074                           # its own memory wins
    i = rc.pick_index(bands, "kiwi", "FT8", 7.074, 3.573, True)
    assert bands[i][1] == 7.074                            # none saved: stay on 40 m
    i = rc.pick_index(bands, "kiwi", "FT4", 144.170, 3.573, True)
    assert bands[i][1] == 3.573                            # 2 m unreachable: the Mode's band
    i = rc.pick_index(bands, "kiwi", "FT8", 144.174, 999.0, True)
    assert i == 0                                          # nothing known: first reachable


def test_pick_index_stays_on_the_band_when_the_dial_differs_by_mode(monkeypatch):
    from ws_skim.gui import visualizer
    monkeypatch.setattr(visualizer, "_SETTINGS", _Settings())
    ft4 = rc.reachable_bands(ui_bands.FT4_BANDS, "radio")
    i = rc.pick_index(ft4, "radio", "FT4", 7.074, 99.0, True)   # 40 m in FT8 → 40 m in FT4
    assert ft4[i][1] == 7.0475


def test_save_ignores_non_receivers(monkeypatch):
    from ws_skim.gui import visualizer
    s = _Settings()
    monkeypatch.setattr(visualizer, "_SETTINGS", s)
    rc.save_band("wav", "FT8", 7.074)
    rc.save_band("idle", "FT8", 7.074)
    assert not s
    rc.save_band("usrp", "FT8", 144.174)
    assert rc.saved_band("usrp", "FT8") == 144.174 and rc.saved_band("usrp", "FT4") is None


# ── the real window, in its own process with its own settings ─────────────

_GUI = textwrap.dedent('''
    import os, sys, time, json
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    sys.path.insert(0, sys.argv[1])
    from PyQt5 import QtWidgets
    app = QtWidgets.QApplication(sys.argv)
    from ws_skim.gui.visualizer import WSSkimVisualizer, _SETTINGS
    from ws_skim import runtime
    from ws_skim.sources.control import kiwi as kiwi_ctl
    from ws_skim.sources.control import usrp as usrp_ctl
    from ws_skim.gui import ft8_window
    from ws_skim.sources import receiver_context as rc
    for k, v in {"mode": "FT8", "period_modes": "FT8", "dial_freq_mhz_FT8": 14.074}.items():
        _SETTINGS.setValue(k, v)
    w = WSSkimVisualizer()
    w.show()
    def spin(n=5):
        for _ in range(n):
            app.processEvents(); time.sleep(0.02)
    spin()
    # No hardware: the connect steps do nothing, the picking code is real.
    setattr(usrp_ctl, "_connect_usrp_client", lambda self: None)
    # The Kiwi's own loading of its slot plan stays real; only the network
    # steps are replaced.
    setattr(kiwi_ctl, "_refresh_kiwi_users_max", lambda self, plan: None)
    setattr(kiwi_ctl, "_reconcile_kiwi_slots", lambda self: None)
    w._connect_radio_client = lambda: None
    from PyQt5 import QtCore
    combo = w._source_combo
    def _idx(s):
        return next(i for i in range(combo.count()) if combo.itemData(i) == s)
    def label(s):
        return combo.itemText(_idx(s))
    def tip(s):
        return combo.itemData(_idx(s), QtCore.Qt.ToolTipRole)
    def acts():
        m = combo.model()
        return {rc.action_name(s): bool(m.item(_idx(s)).isEnabled()) for s in rc.RECEIVERS}
    def bands():
        return [w._band_combo.itemText(i).split()[0] for i in range(w._band_combo.count())]
    def msg():
        return w.statusBar().currentMessage()
    out = {"labels": {s: label(s) for s in rc.RECEIVERS},
           "tips": {s: tip(s) for s in rc.RECEIVERS},
           "idle_bands": bands()}

    # Flex: HF and 6 m only; every menu item stays enabled on every band.
    w.on_select_source_radio()
    out["flex_bands"] = bands()
    out["flex_start"] = [w.calling_freq_mhz, w.source_mode]
    enabled = []
    for i in range(w._band_combo.count()):
        w._band_combo.setCurrentIndex(i)
        enabled.append(all(acts().values()))
    out["enabled_all_bands"] = all(enabled)
    # Flex on 6 m; then USRP on 2 m; then back to Flex.
    j = bands().index("6m"); w._band_combo.setCurrentIndex(j)
    out["flex_6m_saved"] = float(_SETTINGS.value(rc.band_key("radio", "FT8")))
    w.on_select_source_usrp()
    out["usrp_bands"] = bands()
    out["usrp_start"] = w.calling_freq_mhz          # none saved: stays on 6 m
    w._band_combo.setCurrentIndex(bands().index("2m"))
    out["usrp_2m"] = w.calling_freq_mhz
    w.on_select_source_radio()
    out["flex_back"] = [w.calling_freq_mhz, w._band_combo.currentText().split()[0]]
    out["flex_back_msg"] = msg()
    w.on_select_source_usrp()
    out["usrp_back"] = [w.calling_freq_mhz, w._band_combo.currentText().split()[0]]
    out["actions_enabled_on_2m"] = all(acts().values())

    # Mode change on Flex while on 20 m: MSK144 has no 20 m → 6 m, with a message.
    w.on_select_source_radio()
    w._band_combo.setCurrentIndex(bands().index("20m"))
    ft8_window.apply_mode(w, "MSK144")
    out["msk_labels"] = {s: label(s) for s in rc.RECEIVERS}
    out["msk_flex"] = [w.calling_freq_mhz, bands(), msg()]
    out["msk_actions_enabled"] = all(acts().values())
    # Kiwi reaches no MSK144 band: it says so, and still is not greyed out.
    w.on_select_source_kiwi()
    out["msk_kiwi"] = [bands(), msg(), acts()[rc.action_name("kiwi")]]
    # Back to FT8: Flex returns to the 20 m it left.
    ft8_window.apply_mode(w, "FT8")
    w.on_select_source_radio()
    out["ft8_flex"] = [w.calling_freq_mhz, w._band_combo.currentText().split()[0]]
    out["ft8_labels"] = {s: label(s) for s in rc.RECEIVERS}
    # "back on" note: Flex on 20 m → Kiwi (stays on 20 m) → Kiwi to 40 m → Flex.
    w.on_select_source_radio()
    w._band_combo.setCurrentIndex(bands().index("20m"))
    w.on_select_source_kiwi()
    out["kiwi_start"] = w.calling_freq_mhz
    w._band_combo.setCurrentIndex(bands().index("40m"))
    # Kiwi slot 0 on 30 m, then away and back: the slot frequency is still there.
    plan = kiwi_ctl._load_kiwi_plan(w)
    plan.set_enabled(0, True)
    plan.set_freq_mhz(0, 10.136)
    kiwi_ctl._save_kiwi_plan(w, plan)
    raw_before = str(_SETTINGS.value("kiwi_slot_plan"))
    w.on_select_source_radio()
    out["flex_back_20m"] = [w.calling_freq_mhz, msg()]
    w.on_select_source_usrp()
    w._kiwi_plan = None                      # as after a restart
    w.on_select_source_kiwi()
    out["kiwi_back"] = [w.calling_freq_mhz, w._band_combo.currentText().split()[0]]
    p2 = kiwi_ctl._load_kiwi_plan(w)
    out["kiwi_slot0"] = [p2.slots[0].enabled, p2.slots[0].freq_mhz]
    out["kiwi_plan_unchanged"] = str(_SETTINGS.value("kiwi_slot_plan")) == raw_before
    print("RESULT " + json.dumps(out)); sys.stdout.flush()
    os._exit(0)
''')


def _run_gui(tmp_path):
    script = tmp_path / "gui.py"
    script.write_text(_GUI)
    env = dict(os.environ, HOME=str(tmp_path), XDG_CONFIG_HOME=str(tmp_path / ".config"),
               QT_QPA_PLATFORM="offscreen", APPDATA=str(tmp_path / "AppData"))
    p = subprocess.run([sys.executable, str(script), str(REPO)], env=env, cwd=str(tmp_path),
                       capture_output=True, text=True, timeout=180)
    line = next((x for x in p.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line is not None, p.stdout[-2000:] + p.stderr[-2000:]
    return json.loads(line[7:])


def test_main_window_receiver_first(tmp_path):
    r = _run_gui(tmp_path)

    # Menu text says what each receiver covers, with a tooltip.
    assert r["labels"]["radio"] == "Flex Radio (HF, 6 m)"
    assert r["labels"]["kiwi"] == "KiwiSDR (HF)"
    assert r["labels"]["usrp"] == "USRP B210 (6 m and up)"
    assert r["labels"]["sdrconnect"] == "SDRplay (SDRconnect, all bands)"
    for s, tip in r["tips"].items():
        assert "Covers" in tip and "last used" in tip, s

    # Before any receiver is picked the pulldown lists every FT8 band.
    assert r["idle_bands"][0] == "160m" and "2m" in r["idle_bands"]
    # Flex: HF and 6 m only; it starts on the band you were on (20 m).
    assert "2m" not in r["flex_bands"] and "70cm" not in r["flex_bands"]
    assert r["flex_bands"][0] == "160m" and r["flex_bands"][-1] == "6m"
    assert r["flex_start"] == [14.074, "radio"]
    assert r["enabled_all_bands"]

    # USRP: 6 m and up; it stays on 6 m (Flex left it there) until moved.
    assert r["flex_6m_saved"] == 50.313
    assert r["usrp_bands"] == ["6m", "2m", "70cm"]
    assert r["usrp_start"] == 50.313 and r["usrp_2m"] == 144.174

    # Switching back returns to each receiver's own band, with a note.
    assert r["flex_back"] == [50.313, "6m"]
    assert r["flex_back_msg"] == "Flex Radio cannot receive 2m; moved to 6m 50.313 MHz."
    assert r["usrp_back"] == [144.174, "2m"]
    assert r["actions_enabled_on_2m"]

    # Mode change: MSK144 has no 20 m, so Flex moves to 6 m and says why.
    f, bands, msg = r["msk_flex"]
    assert f == 50.260 and bands == ["6m"]
    assert "20m is not available in MSK144" in msg and "moved to 6m 50.260 MHz" in msg
    assert r["msk_labels"]["radio"] == "Flex Radio (6 m)"
    assert r["msk_labels"]["kiwi"] == "KiwiSDR (no MSK144 bands)"
    assert r["msk_actions_enabled"]
    kbands, kmsg, kenabled = r["msk_kiwi"]
    assert kenabled and "cannot receive any MSK144 band" in kmsg and kbands

    # Back in FT8 Flex returns to the 20 m it left.
    assert r["ft8_flex"] == [14.074, "20m"]
    assert r["ft8_labels"]["radio"] == "Flex Radio (HF, 6 m)"

    # Back-and-forth between receivers; the Kiwi's slot plan survives it.
    assert r["kiwi_start"] == 14.074
    assert r["flex_back_20m"][0] == 14.074
    assert r["flex_back_20m"][1] == "Flex Radio: back on 20m 14.074 MHz, where you last used it."
    assert r["kiwi_back"] == [7.074, "40m"]
    assert r["kiwi_slot0"] == [True, 10.136] and r["kiwi_plan_unchanged"]
