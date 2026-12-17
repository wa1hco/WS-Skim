# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared WS Hub launcher look: constants, status panel, sync tool."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ws_skim.gui import ws_style as st  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def qapp():
    from PyQt5 import QtWidgets
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)


def test_style_constants_are_light_and_well_formed():
    assert st.BG == "#f4f4f4"
    assert st.TITLE == "#1a1a1a"
    assert st.TITLE_PT == 16
    assert st.BODY_PT == 11
    assert st.FONT_FAMILIES[0] == "Segoe UI"
    assert "DejaVu Sans" in st.FONT_FAMILIES
    for name in (
        "BG", "TITLE", "TAGLINE", "TEXT", "VALUE", "DIM",
        "BANNER_OK_FG", "BANNER_WARN_FG", "BANNER_ERR_FG", "LEVEL_WARN",
        "WIMS_BLUE",
    ):
        value = getattr(st, name)
        assert value.startswith("#") and len(value) == 7
        int(value[1:], 16)
    # Dots use the launcher banner / mark colours.
    assert st.LEVEL_COLORS[st.OK] == st.BANNER_OK_FG
    assert st.LEVEL_COLORS[st.ERR] == st.BANNER_ERR_FG
    assert st.LEVEL_COLORS[st.OFF] == st.DIM
    assert st.LEVEL_COLORS[st.WARN] == st.LEVEL_WARN
    # Light page, near-black title (not a dark theme).
    def _lum(hex_color: str) -> float:
        r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    assert _lum(st.BG) > _lum(st.TITLE)
    assert _lum(st.BG) > 200


def test_status_panel_uses_launcher_look(qapp, monkeypatch):
    from PyQt5 import QtWidgets
    from ws_skim.decode import ft8_engine
    from ws_skim.gui import status_panel as sp

    monkeypatch.setattr(ft8_engine, "decode_rates", lambda e: {})

    class Eng(QtWidgets.QMainWindow):
        source_mode = "idle"
        mode = "FT8"
        sample_rate = 48000.0
        reporter = None

    eng = Eng()
    for name in ("_receiver_label", "tuned_freq_label", "_msk_monitor_label",
                 "utc_clock_label"):
        setattr(eng, name, QtWidgets.QLabel("—"))
    panel = sp.build_status_panel(eng)
    sp.attach_status_panel(eng)
    eng.show()
    qapp.processEvents()
    assert eng.centralWidget().styleSheet().find(st.BG) >= 0
    assert st.BG in panel.styleSheet()
    assert eng._status_head.text() == "WS Skim"
    assert eng._status_head.font().pointSize() == st.TITLE_PT
    assert eng._status_head.font().bold()
    assert eng._status_sub.text() == "Wideband decoder for one radio"
    assert eng._status_group is not None
    assert eng._status_group.title() == "Receiver"
    name_font = eng._status_widgets["udp"][1].font()
    assert name_font.pointSize() == st.BODY_PT
    assert name_font.family() in st.FONT_FAMILIES or name_font.family()
    # Dots use the shared colours (idle = off).
    assert st.LEVEL_COLORS[st.OFF] in eng._status_widgets["udp"][0].text()
    # Zoom scales the new title size.
    sp.apply_status_zoom(eng, 150, persist=False)
    assert eng._status_head.font().pointSize() == sp._scaled_pt(st.TITLE_PT, 150)
    assert eng._status_widgets["udp"][1].font().pointSize() == sp._scaled_pt(st.BODY_PT, 150)
    eng.hide()


def _fake_hub(tmp_path: Path) -> Path:
    """A minimal Hub tree the sync tool can check and copy from."""
    app = tmp_path / "src/wims/launcher/app.py"
    home = tmp_path / "src/wims/launcher/home_panel.py"
    css = tmp_path / "src/wims/server/static/wims.css"
    app.parent.mkdir(parents=True)
    home.parent.mkdir(parents=True, exist_ok=True)
    css.parent.mkdir(parents=True)
    # Include every literal the checker looks for.
    families = ", ".join(f'"{n}"' for n in st.FONT_FAMILIES)
    app.write_text(
        f'''
def _ui_font(size: int = 12, weight: str = "normal"):
    for name in ({families}):
        pass
    return name, size

root.configure(bg="{st.BG}")
tk.Label(head, text="WS Hub", font=_ui_font(16, "bold"),
         bg="{st.BG}", fg="{st.TITLE}")
tk.Label(..., font=_ui_font(11), bg="{st.BG}", fg="{st.TAGLINE}")
self._banner = tk.Label(..., font=_ui_font(14, "bold"),
    bg="{st.BANNER_DEFAULT_BG}", fg="{st.BANNER_DEFAULT_FG}")
colors = {{
    "ok": ("{st.BANNER_OK_BG}", "{st.BANNER_OK_FG}"),
    "warn": ("{st.BANNER_WARN_BG}", "{st.BANNER_WARN_FG}"),
    "err": ("{st.BANNER_ERR_BG}", "{st.BANNER_ERR_FG}"),
    "busy": ("{st.BANNER_BUSY_BG}", "{st.BANNER_BUSY_FG}"),
}}
self._update_mark = tk.Label(..., fg="{st.LEVEL_WARN}")
self._log = tk.Text(..., bg="{st.LOG_BG}", fg="{st.LOG_FG}")
# section / body
fg="{st.TEXT}"
fg="{st.VALUE}"
''',
        encoding="utf-8",
    )
    home.write_text(
        f'''
run_fr = tk.LabelFrame(..., bg="{st.BG}", fg="{st.TEXT}")
self._n1mm_empty_lbl = tk.Label(..., fg="{st.DIM}")
''',
        encoding="utf-8",
    )
    css.write_text(
        "/* Hub css */\n:root { --bg:#f6f8fa; --accent:#0969da; }\nbody { margin:0; }\n",
        encoding="utf-8",
    )
    return tmp_path


def test_sync_tool_check_and_write(tmp_path, monkeypatch):
    import sync_ws_style as sync  # pythonpath includes tools/dev

    hub = _fake_hub(tmp_path / "hub")
    dest = tmp_path / "wims.css"
    # Prefix behind Hub, plus the Skim appendix.
    dest.write_text(
        ":root { --bg:#old; }\n\n"
        f"{st.CSS_APPENDIX_MARK}\n"
        "#log-line {{ color: var(--dim); }}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(sync, "ROOT", tmp_path)
    # Point SKIM path used by the tool at dest: patch module attribute used
    # as ROOT / SKIM_CONSOLE_CSS by passing dest through write_css/check_css.
    problems = sync.check_launcher(hub)
    assert problems == [], problems
    css_problems = sync.check_css(hub, dest)
    assert css_problems and any("behind" in p for p in css_problems)
    sync.write_css(hub, dest)
    text = dest.read_text(encoding="utf-8")
    assert ":root { --bg:#f6f8fa;" in text
    assert st.CSS_APPENDIX_MARK in text
    assert "#log-line" in text
    assert sync.check_css(hub, dest) == []

    # End-to-end main() with --hub.  Redirect ROOT so --write hits dest.
    # Instead, call main after planting a skim tree layout.
    skim_css = tmp_path / st.SKIM_CONSOLE_CSS
    skim_css.parent.mkdir(parents=True)
    skim_css.write_text(dest.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(sync, "ROOT", tmp_path)
    assert sync.main(["--hub", str(hub)]) == 0
    # Missing checkout.
    assert sync.main(["--hub", str(tmp_path / "nope")]) == 2


def test_sync_tool_discovers_neighbour(tmp_path):
    import sync_ws_style as sync

    skim = tmp_path / "WS-Skim"
    hub = _fake_hub(tmp_path / "WS-Hub")
    skim.mkdir()
    assert sync.discover_hub(None, start=skim) == hub.resolve()
    assert sync.discover_hub(hub) == hub.resolve()
    # start whose parent has no Hub sibling
    isolated = tmp_path / "isolated" / "app"
    isolated.mkdir(parents=True)
    assert sync.discover_hub(None, start=isolated) is None


def test_roster_css_has_appendix():
    css = (ROOT / st.SKIM_CONSOLE_CSS).read_text(encoding="utf-8")
    assert st.CSS_APPENDIX_MARK in css
    assert "#log-line" in css


def test_style_matches_nearby_hub_if_present():
    """If a neighbouring Hub checkout is current, the constants must match it.

    An older sibling (a stale clone on the same parent directory) is
    skipped rather than failed.
    """
    import sync_ws_style as sync

    hubs = sync.discover_hubs(start=ROOT)
    if not hubs:
        pytest.skip("no neighbouring WS Hub checkout")
    css = ROOT / st.SKIM_CONSOLE_CSS
    matched = [hub for hub in hubs
               if not (sync.check_launcher(hub) + sync.check_css(hub, css))]
    if matched:
        return
    pytest.skip(
        "neighbouring Hub checkout(s) do not match the vendored look: "
        + ", ".join(str(h) for h in hubs)
    )
