# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
"""Shared look for WS-series windows.

The main status window follows the WS Hub *launcher* (the Tk window
that opens when you start WS Hub).  Values below are taken from:

* ``src/wims/launcher/app.py`` — ``_ui_font``, ``LauncherApp._build``,
  ``_set_banner``
* ``src/wims/launcher/home_panel.py`` — section frames and body labels

The roster page follows the WS Hub *console* stylesheet
(``src/wims/server/static/wims.css``), copied into
``ws_skim/roster/static/wims.css``.  ``tools/dev/sync_ws_style.py``
checks these constants against a Hub checkout and can refresh that
copy.

Icon branding (not used as the launcher background) is the WIMS blue
rounded square, RGB 11, 92, 173.
"""
from __future__ import annotations
import logging

log = logging.getLogger(__name__)

# Families tried in order, same as Hub's ``_ui_font``.
FONT_FAMILIES = ("Segoe UI", "Ubuntu", "DejaVu Sans", "Helvetica")

# Point sizes from the Hub launcher (``_ui_font(16, "bold")`` etc.).
TITLE_PT = 16
TAGLINE_PT = 11
VERSION_PT = 11
BANNER_PT = 14
BODY_PT = 11
SECTION_PT = 11
HINT_PT = 11
# Status-dot size, chosen to sit with 11 pt body rows (Skim only).
DOT_PT = 15

# Launcher colours (``bg="#f4f4f4"`` and the matching fg= values).
BG = "#f4f4f4"
TITLE = "#1a1a1a"
TAGLINE = "#555555"
TEXT = "#333333"
VALUE = "#444444"
DIM = "#666666"
RULE = "#c8c8c8"
LOG_BG = "#ffffff"
LOG_FG = "#222222"

# ``LauncherApp._set_banner`` levels.
BANNER_DEFAULT_BG = "#eaeaea"
BANNER_DEFAULT_FG = "#333333"
BANNER_OK_BG = "#d8f3dc"
BANNER_OK_FG = "#0a7a2f"
BANNER_WARN_BG = "#fff3cd"
BANNER_WARN_FG = "#7a5b00"
BANNER_ERR_BG = "#f8d7da"
BANNER_ERR_FG = "#a4000f"
BANNER_BUSY_BG = "#e7f1ff"
BANNER_BUSY_FG = "#0b5cab"

# Status dots, mapped from the launcher banner / mark colours.
LEVEL_OK = BANNER_OK_FG          # #0a7a2f
LEVEL_WARN = "#9a6700"           # launcher update mark; also CSS --stale
LEVEL_ERR = BANNER_ERR_FG        # #a4000f
LEVEL_OFF = DIM                  # #666666

# Icon / brand blue, RGB 11, 92, 173 (the busy banner fg is #0b5cab).
WIMS_BLUE = "#0b5cad"

OK, WARN, ERR, OFF = "ok", "warn", "err", "off"
LEVEL_COLORS = {OK: LEVEL_OK, WARN: LEVEL_WARN, ERR: LEVEL_ERR, OFF: LEVEL_OFF}

# Roster CSS: everything after this comment is WS Skim's own appendix.
# ``tools/dev/sync_ws_style.py`` keeps the Hub prefix in sync and leaves
# this block in place.
CSS_APPENDIX_MARK = "/* WS Skim roster page extras */"

# Hub files that define the launcher look (paths inside a Hub checkout).
HUB_LAUNCHER_APP = "src/wims/launcher/app.py"
HUB_LAUNCHER_HOME = "src/wims/launcher/home_panel.py"
HUB_CONSOLE_CSS = "src/wims/server/static/wims.css"
SKIM_CONSOLE_CSS = "ws_skim/roster/static/wims.css"


def resolved_family() -> str:
    """First family from :data:`FONT_FAMILIES` that Qt has, else the last."""
    try:
        from PyQt5.QtGui import QFontDatabase
        names = set(QFontDatabase().families())
        for family in FONT_FAMILIES:
            if family in names:
                return family
    except Exception:
        log.debug('%s: ignored error', 'resolved_family', exc_info=True)
    return FONT_FAMILIES[-1]


def ui_font(point_size: int, *, bold: bool = False):
    """A Qt font in the Hub launcher family and size."""
    from PyQt5.QtGui import QFont
    font = QFont()
    font.setFamily(resolved_family())
    font.setPointSize(max(1, int(point_size)))
    font.setBold(bool(bold))
    return font


def panel_stylesheet() -> str:
    """Qt style for the main window page (light-mode WS Hub launcher look)."""
    return (
        f"QWidget#statusPanel {{ background: {BG}; }}"
        f"QLabel {{ color: {TITLE}; background: transparent; }}"
        f"QLabel[role='title'] {{ color: {TEXT}; }}"
        f"QLabel[role='tagline'] {{ color: {TAGLINE}; }}"
        f"QLabel[role='version'] {{ color: {TAGLINE}; }}"
        f"QLabel[role='hint'] {{ color: {VALUE}; }}"
        f"QLabel[role='mark'] {{ color: {LEVEL_WARN}; }}"
        f"QLabel[role='summary'] {{ color: {VALUE}; }}"
        f"QGroupBox {{"
        f" background: {BG}; color: {TEXT};"
        f" border: 1px solid {RULE}; margin-top: 0.75em;"
        f" padding: 8px 8px 6px 8px; }}"
        f"QGroupBox::title {{"
        f" subcontrol-origin: margin; subcontrol-position: top left;"
        f" left: 8px; padding: 0 4px; color: {TEXT}; }}"
        f"QComboBox {{"
        f" background: {LOG_BG}; color: {TITLE}; border: 1px solid #a0a0a0;"
        f" padding: 2px 6px; min-height: 22px; }}"
        f"QComboBox:disabled {{ background: #ebebeb; color: {DIM}; }}"
        f"QComboBox QAbstractItemView {{ background: {LOG_BG}; color: {TITLE}; }}"
        f"QPushButton {{"
        f" background: #e9e9e9; color: {TITLE}; border: 1px solid #a0a0a0;"
        f" padding: 4px 12px; }}"
        f"QPushButton:hover {{ background: #dfdfdf; }}"
        f"QPushButton:disabled {{ background: #efefef; color: #888888; border-color: #c8c8c8; }}"
        f"QCheckBox {{ color: {TITLE}; background: transparent; spacing: 6px; }}"
        f"QCheckBox:disabled {{ color: #888888; }}"
        f"QListWidget {{"
        f" background: {LOG_BG}; color: {TITLE}; border: 1px solid #a0a0a0; }}"
        f"QListWidget::item {{ padding: 2px 6px; }}"
        f"QListWidget::item:selected {{ background: #b4b4b4; color: {TITLE}; }}"
    )


def scroll_stylesheet() -> str:
    """Qt style for the status scroll area, matching the page background."""
    return (
        f"QScrollArea#statusScroll {{ background: {BG}; border: none; }}"
        f"QScrollArea#statusScroll > QWidget > QWidget {{ background: {BG}; }}"
    )
