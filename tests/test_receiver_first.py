"""Receiver-first selection: SDR Manager's menu text says what it covers, the
Band pulldown lists what it reaches, and picking it returns to the band it
last used.  A receiver saved by an older WS Skim starts SDR Manager."""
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
    assert rc.RECEIVERS == ("sdrmanager",)
    assert rc.coverage_text(ui_bands.FT8_BANDS, "sdrmanager") == "all bands"
    assert rc.coverage_text(ui_bands.MSK144_BANDS, "sdrmanager") == "all bands"


def test_menu_text_names_the_coverage():
    assert rc.menu_text("sdrmanager", "FT8", ui_bands.FT8_BANDS) == "SDR Manager (all bands)"
    assert rc.menu_text("sdrmanager", "MSK144", ui_bands.MSK144_BANDS) == "SDR Manager (all bands)"


def test_every_receiver_in_the_tables_is_known():
    used = set()
    for table in ui_bands.BANDS_BY_MODE.values():
        for _l, _f, srcs in table:
            used |= set(srcs)
    assert used <= set(rc.RECEIVERS)


def test_reachable_bands_filters_receivers_only():
    assert rc.reachable_bands(ui_bands.FT8_BANDS, "sdrmanager") == list(ui_bands.FT8_BANDS)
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
    s = _Settings({rc.band_key("sdrmanager", "FT8"): 14.074})
    monkeypatch.setattr(visualizer, "_SETTINGS", s)
    bands = rc.reachable_bands(ui_bands.FT8_BANDS, "sdrmanager")
    i = rc.pick_index(bands, "sdrmanager", "FT8", 7.074, 3.573, True)
    assert bands[i][1] == 14.074                           # its own memory wins
    ft4 = rc.reachable_bands(ui_bands.FT4_BANDS, "sdrmanager")
    i = rc.pick_index(ft4, "sdrmanager", "FT4", 7.074, 99.0, True)   # 40 m in FT8 -> 40 m in FT4
    assert ft4[i][1] == 7.0475
    i = rc.pick_index(bands, "wav", "FT8", 144.174, 999.0, False)
    assert i == 0                                          # nothing known: first band


def test_save_ignores_non_receivers(monkeypatch):
    from ws_skim.gui import visualizer
    s = _Settings()
    monkeypatch.setattr(visualizer, "_SETTINGS", s)
    rc.save_band("wav", "FT8", 7.074)
    rc.save_band("idle", "FT8", 7.074)
    assert not s
    rc.save_band("sdrmanager", "FT8", 144.174)
    assert rc.saved_band("sdrmanager", "FT8") == 144.174
    assert rc.saved_band("sdrmanager", "FT4") is None


# ── the real window, in its own process with its own settings ─────────────

_GUI = textwrap.dedent('''
    import os, sys, time, json
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    sys.path.insert(0, sys.argv[1])
    from PyQt5 import QtWidgets
    app = QtWidgets.QApplication(sys.argv)
    from ws_skim.gui.visualizer import WSSkimVisualizer, _SETTINGS
    from ws_skim.gui import ft8_window
    from ws_skim.sources import receiver_context as rc
    for k, v in {"mode": "FT8", "period_modes": "FT8", "dial_freq_mhz_FT8": 14.074,
                 "source_mode": sys.argv[2]}.items():
        _SETTINGS.setValue(k, v)
    w = WSSkimVisualizer()
    w.show()
    def spin(n=8):
        for _ in range(n):
            app.processEvents(); time.sleep(0.03)
    spin(15)
    combo = w._source_combo
    def bands():
        return [w._band_combo.itemText(i).split()[0] for i in range(w._band_combo.count())]
    out = {"source_mode": w.source_mode,
           "options": [combo.itemData(i) for i in range(combo.count())],
           "label": combo.itemText(0),
           "bands": bands(),
           "calling": w.calling_freq_mhz,
           "combo_hidden": w._band_combo.isHidden(),
           "readonly": w._band_readonly.text()}
    w._band_combo.setCurrentIndex(bands().index("2m"))
    out["saved_2m"] = float(_SETTINGS.value(rc.band_key("sdrmanager", "FT8")))
    ft8_window.apply_mode(w, "MSK144")
    out["msk"] = [w.calling_freq_mhz, bands()]
    ft8_window.apply_mode(w, "FT8")
    out["ft8_back"] = [w.calling_freq_mhz, w._band_combo.currentText().split()[0]]
    print("RESULT " + json.dumps(out)); sys.stdout.flush()
    os._exit(0)
''')


def _run_gui(tmp_path, saved_source):
    script = tmp_path / "gui.py"
    script.write_text(_GUI)
    env = dict(os.environ, HOME=str(tmp_path), XDG_CONFIG_HOME=str(tmp_path / ".config"),
               QT_QPA_PLATFORM="offscreen", APPDATA=str(tmp_path / "AppData"))
    p = subprocess.run([sys.executable, str(script), str(REPO), saved_source], env=env,
                       cwd=str(tmp_path), capture_output=True, text=True, timeout=180)
    line = next((x for x in p.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line is not None, p.stdout[-2000:] + p.stderr[-2000:]
    return json.loads(line[7:])


def test_main_window_starts_sdr_manager_for_a_legacy_saved_receiver(tmp_path):
    r = _run_gui(tmp_path, "radio")
    assert r["source_mode"] == "sdrmanager"
    assert r["options"] == ["sdrmanager", "wav"]
    assert r["label"].startswith("SDR Manager")
    assert r["bands"][0] == "160m" and "2m" in r["bands"]
    assert r["calling"] == 14.074
    assert r["saved_2m"] == 144.174
    # MSK144 is offered on 6 m, 2 m and 1.25 m; SDR Manager stays on 2 m.
    assert r["msk"][0] == 144.150 and r["msk"][1] == ["6m", "2m", "1¼m"]
    # Back in FT8 it returns to the 2 m it left.
    assert r["ft8_back"] == [144.174, "2m"]


def test_main_window_defaults_to_sdr_manager(tmp_path):
    r = _run_gui(tmp_path, "sdrmanager")
    assert r["source_mode"] == "sdrmanager"

def test_live_receiver_shows_read_only_band(tmp_path):
    r = _run_gui(tmp_path, "sdrmanager")
    assert r["combo_hidden"]
    assert r["readonly"] == "20 m"
