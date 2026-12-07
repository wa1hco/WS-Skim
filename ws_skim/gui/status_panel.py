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
"""Main window: program status only, in the style of the WS Hub launcher.

One row per part of the program, each with a coloured dot (green working,
amber needs a look, red not working, grey off), a title and a one-line
value; hover any row for details.  Decodes are in View → Roster and the
band picture in View → Band Activity.

:func:`status_rows` is pure (no Qt) so it can be tested; the receiver,
centre-frequency, channel and UTC values are written by ``displays.py``
into labels this panel lays out.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from PyQt5 import QtCore, QtGui, QtWidgets

from .ws_style import (
    BODY_PT, DOT_PT, HINT_PT, LEVEL_COLORS, SECTION_PT,
    TAGLINE_PT, TITLE_PT, VERSION_PT,
    panel_stylesheet, scroll_stylesheet, ui_font,
)
import logging

log = logging.getLogger(__name__)

OK, WARN, ERR, OFF = "ok", "warn", "err", "off"
LEVEL_WORDS = {OK: "working", WARN: "check", ERR: "not working", OFF: "off"}

#: Order and titles of the rows.  (key, title, tooltip)
ROWS = (
    ("receiver", "Receiver", "The radio WS Skim is listening to (File menu), with "
                             "its data rate, loss and noise-blanker activity."),
    ("band", "Band / modes", "The band picked in the toolbar and the modes being "
                             "decoded (Mode menu)."),
    ("centre", "Centre frequency", "Where the receiver is tuned (the middle of its span)."),
    ("iq", "IQ data", "Radio samples arriving per second, against the rate expected. "
                      "Green when at least 95% arrive."),
    ("tuner2", "Tuner 2", "The RSPduo's second tuner (toolbar Tuner 2): its band, "
                          "modes, IQ rate and decodes per minute.  Its WSJT-X ids "
                          "are SKIM-RSP2-…, Tuner 1's SKIM-RSP1-…."),
    ("audio", "Audio to WSJT-X", "12 kHz audio streams WS Skim makes for WSJT-X "
                                 "(USRP B210 only)."),
    ("decodes", "Decodes", "Decodes per minute for each mode over the last minute "
                           "(MSK144: decodes in the last 10 minutes)."),
    ("averaging", "Q65 / JT65 / JT4", "Detections offered to the decoder, and messages "
                                      "decoded, for each ticked Q65, JT65 or JT4 mode.  "
                                      "The numbers are the last period (decoded / found); "
                                      "hover for the running totals."),
    ("filtered", "Filtered", "FT8/FT4 decodes set aside as false since start "
                             "(kept in rejected.jsonl in the output folder)."),
    ("udp", "WSJT-X UDP", "Decodes sent as WSJT-X UDP messages to WS Hub, GridTracker, "
                          "JTAlert and others (View → Reporting)."),
    ("psk", "PSKReporter", "Spots uploaded to pskreporter.info (View → Reporting)."),
    ("dx", "DX cluster", "Spots sent to a DX cluster node (View → Reporting)."),
    ("channels", "MSK144 channels", "IF channels the MSK144 detector watches, kHz from "
                                    "the centre."),
    ("error", "Last error", "The most recent reporting error, if any."),
    ("utc", "UTC", "The computer's clock, UTC.  FT8 and FT4 need it within about a second."),
)

_SOURCE_NAMES = {
    "radio": "Flex Radio", "usrp": "USRP B210", "airspy": "Airspy HF+",
    "rtlsdr": "RTL-SDR", "sdrangel": "SDRangel",
    "sdrconnect": "SDRplay (SDRconnect)", "wav": "WAV file", "idle": "none",
}

#: Average the IQ rate over at least this long.
IQ_WINDOW_S = 3.0


@dataclass
class Row:
    key: str
    value: str | None          # None: the label is written elsewhere (displays.py)
    level: str
    tip: str = ""


def _modes(eng) -> tuple[str, ...]:
    from ..decode import ft8_engine
    modes = ft8_engine.enabled_period_modes(eng)
    return modes or (str(getattr(eng, "mode", "MSK144")),)


def band_name(mhz) -> str:
    """The band a dial frequency is on, as ``6 m`` / ``2 m`` / ``70 cm``; '' if unknown."""
    from ..needed.bands import band_label_mhz
    try:
        label = band_label_mhz(float(mhz))
    except (TypeError, ValueError):
        return ""
    if label in ("", "?"):
        return ""
    for unit in ("cm", "m"):
        if label.endswith(unit) and label[:-len(unit)]:
            return f"{label[:-len(unit)]} {unit}"
    return label


def band_text(eng) -> str:
    """``6 m · FT8 + FT4`` - the band by name, not the dial frequency."""
    modes = " + ".join(_modes(eng))
    label = band_name(getattr(eng, "calling_freq_mhz", None))
    if not label:
        combo = getattr(eng, "_band_combo", None)
        if combo is not None:
            parts = combo.currentText().split()
            label = parts[0] if parts else ""
    return f"{label} · {modes}" if label else modes


def iq_health(eng, now: float | None = None) -> tuple[str, str]:
    """``(text, level)`` from how fast ``eng._iq_abs_sample`` grows."""
    src = getattr(eng, "source_mode", "idle") or "idle"
    if src == "idle":
        return "no source", OFF
    now = time.monotonic() if now is None else float(now)
    n = int(getattr(eng, "_iq_abs_sample", 0) or 0)
    hist = getattr(eng, "_status_iq_hist", None)
    if hist is None:
        hist = eng._status_iq_hist = []
    hist.append((now, n))
    while len(hist) > 2 and now - hist[1][0] >= IQ_WINDOW_S:
        hist.pop(0)
    fs = float(getattr(eng, "sample_rate", 0.0) or 0.0)
    (t0, n0), (t1, n1) = hist[0], hist[-1]
    if t1 - t0 < 1.0:
        return f"starting… ({fs / 1e3:g} kS/s expected)", WARN
    rate = (n1 - n0) / (t1 - t0)
    if fs <= 0:
        return f"{rate / 1e3:.1f} kS/s", OK
    pct = 100.0 * rate / fs
    text = f"{rate / 1e3:.1f} kS/s · {pct:.0f}% of {fs / 1e3:g} kS/s"
    if rate <= 0:
        return f"no data for {t1 - t0:.0f} s ({fs / 1e3:g} kS/s expected)", ERR
    if src == "wav":
        return text + " (replay)", OK
    return text, OK if pct >= 95.0 else WARN if pct >= 50.0 else ERR


def averaging_text(eng) -> tuple[str, str, str]:
    """Last-period decoded/found counts, or ``off`` when none are ticked."""
    from ..decode import average_dispatch as ad
    items = ad.counts(eng)
    if not items:
        return "off", OFF, ""
    if not any(c.periods for c in items):
        return "waiting for first period", WARN, (
            "A count appears after the first period of each ticked mode ends.")
    parts, tips = [], []
    for c in items:
        if c.last_found is None:
            parts.append(f"{c.mode} —")
        else:
            parts.append(f"{c.mode} {c.last_decoded}/{c.last_found}")
        unit = "period" if c.periods == 1 else "periods"
        tips.append(f"{c.mode}: {c.decoded} decoded of {c.found} found in {c.periods} {unit}")
    level = OK if any((c.last_decoded or 0) > 0 for c in items) else WARN
    return (" · ".join(parts), level,
            "Last period, decoded / found.  Since start: " + "; ".join(tips) + ".")


def decodes_text(eng) -> tuple[str, str]:
    from ..decode import ft8_engine
    rates = ft8_engine.decode_rates(eng)
    if rates:
        text = " · ".join(f"{m} {rates[m]:.0f}/min" for m in rates)
        return text, OK if any(rates.values()) else WARN
    table = getattr(eng, "decode_panel", None)
    n = table.recent_count(600.0, "MSK144") if hasattr(table, "recent_count") else 0
    return f"MSK144 {n} in 10 min", OK if n else WARN


def filtered_text(eng) -> tuple[str, str, str]:
    from ..decode import ft8_engine
    n = sum((getattr(eng, "_ft8_filtered", None) or {}).values())
    if not ft8_engine.enabled_period_modes(eng):
        return "FT8/FT4 only", OFF, ""
    return (f"{n:,} since start" if n else "none yet"), OK, (
        "By reason: " + ft8_engine.filter_detail(eng))


def reporting_rows(rpt) -> dict[str, Row]:
    """UDP / PSKReporter / DX cluster / last-error rows from the Reporter."""
    if rpt is None:
        return {k: Row(k, "not started", OFF) for k in ("udp", "psk", "dx")} | {
            "error": Row("error", "none", OK)}
    err = str(getattr(rpt, "stat_last_error", "") or "")
    out = {}
    if getattr(rpt, "wsjtx_enabled", False):
        dest = f"{rpt.wsjtx_host}:{rpt.wsjtx_port}"
        ids = []
        getter = getattr(rpt, "instance_ids", None)
        if callable(getter):
            try:
                ids = list(getter())
            except Exception:
                ids = []
        level = ERR if err.startswith("UDP") else OK
        out["udp"] = Row("udp", f"on → {dest} · {rpt.stat_udp_sent:,} sent", level,
                         "Instances: " + (", ".join(ids) if ids else "none yet"))
    else:
        out["udp"] = Row("udp", "off", OFF)
    if getattr(rpt, "pskreporter_enabled", False):
        last = rpt.stat_last_psk_time or "none yet"
        level = ERR if err.startswith("PSKReporter") else OK
        out["psk"] = Row("psk", f"on · {rpt.stat_psk_uploaded:,} uploaded · last {last}"
                         f"{' UTC' if rpt.stat_last_psk_time else ''}", level,
                         f"{rpt.stat_psk_queued} waiting for the next upload")
    else:
        out["psk"] = Row("psk", "off", OFF)
    if getattr(rpt, "dx_enabled", False):
        st = str(rpt.stat_dx_status or "")
        level = OK if st.startswith("connected") else ERR if st.startswith("error") else WARN
        out["dx"] = Row("dx", f"{st} · {rpt.stat_dx_sent:,} spots", level)
    else:
        out["dx"] = Row("dx", "off", OFF)
    out["error"] = Row("error", err or "none", ERR if err else OK)
    return out


def audio_text(eng) -> tuple[str, str, str]:
    exports = getattr(eng, "_wsjtx_exports", None) or {}
    if not exports:
        return "off", OFF, ""
    names = ", ".join(str(getattr(e, "label", k)) for k, e in sorted(exports.items()))
    dropped = sum(int(getattr(e, "_dropped", 0) or 0) for e in exports.values())
    return (f"{len(exports)} stream{'s' if len(exports) > 1 else ''} ({names})"
            + (f" · {dropped:,} dropped" if dropped else ""),
            WARN if dropped else OK, "")


def tuner2_row(eng, now: float | None = None) -> Row:
    """Receiver 2 (RSPduo tuner 2); OFF (and hidden) unless it is wanted."""
    from ..decode import ft8_engine
    from ..sources import receivers
    src = getattr(eng, "source_mode", "idle") or "idle"
    if src not in receivers.DUAL_SOURCES or not getattr(eng, "_rx2_enabled", False):
        return Row("tuner2", "off", OFF)
    err = str(getattr(eng, "_rx2_error", "") or "")
    rx = getattr(eng, "rx2", None)
    band = getattr(eng, "_rx2_band_mhz", None)
    combo = getattr(eng, "_rx2_combo", None)
    label = " ".join(combo.currentText().split()) if combo is not None else (
        f"{band:.3f} MHz" if band else "")
    if rx is None:
        return Row("tuner2", f"{label} · {err or 'starting…'}", ERR if err else WARN)
    r_eng = rx.engine
    modes = " + ".join(_modes(r_eng))
    iq_txt, iq_level = iq_health(r_eng, now)
    client = getattr(rx, "client", None)
    st = str(getattr(client, "status", "") or "")
    if st in ("single_mode", "out_of_span", "unreachable", "error"):
        return Row("tuner2", f"{label} · {client.status_text}", ERR)
    rates = ft8_engine.decode_rates(r_eng)
    dec = " · ".join(f"{m} {rates[m]:.0f}/min" for m in rates) if rates else ""
    parts = [p for p in (label, modes, iq_txt, dec) if p]
    tip = f"SDRconnect: {getattr(client, 'status_text', '')}"
    return Row("tuner2", " · ".join(parts), iq_level, tip)


def status_rows(eng, now: float | None = None) -> dict[str, Row]:
    """Every row's value and level (pure: reads ``eng`` only)."""
    rows: dict[str, Row] = {}
    src = getattr(eng, "source_mode", "idle") or "idle"
    iq_txt, iq_level = iq_health(eng, now)
    rows["receiver"] = Row("receiver", "none · pick one in the File menu" if src == "idle"
                           else None, OFF if src == "idle" else iq_level,
                           f"Source: {_SOURCE_NAMES.get(src, src)}")
    rows["band"] = Row("band", band_text(eng), OK)
    rows["centre"] = Row("centre", None, OFF if src == "idle" else OK)
    rows["iq"] = Row("iq", iq_txt, iq_level)
    rows["tuner2"] = tuner2_row(eng, now)
    a_txt, a_level, a_tip = audio_text(eng)
    rows["audio"] = Row("audio", a_txt, a_level, a_tip)
    d_txt, d_level = decodes_text(eng)
    rows["decodes"] = Row("decodes", d_txt, OFF if src == "idle" else d_level)
    av_txt, av_level, av_tip = averaging_text(eng)
    rows["averaging"] = Row("averaging", av_txt, av_level, av_tip)
    f_txt, f_level, f_tip = filtered_text(eng)
    rows["filtered"] = Row("filtered", f_txt, f_level, f_tip)
    rows.update(reporting_rows(getattr(eng, "reporter", None)))
    msk = "MSK144" in _modes(eng)
    rows["channels"] = Row("channels", None, OK if msk else OFF)
    rows["utc"] = Row("utc", None, OK)
    return rows


# ── Qt panel ───────────────────────────────────────────────────────────────

def _dot(level: str, percent: int | None = None) -> str:
    pt = _scaled_pt(_DOT_PT, percent)
    return (f'<span style="color:{LEVEL_COLORS[level]}; font-size:{pt}pt;">&#9679;</span>')


def version_text() -> tuple[str, str]:
    """``("v0.1.4-test.16", "0.1.4 (46ba0c9)")``: the version shown to the
    user, and the build string (package version plus hash)."""
    from .. import __version__
    try:
        from ..buildinfo import display_version, version_string
        ver = display_version()
        build = version_string()
    except Exception:
        ver = __version__
        build = __version__
    return f"v{ver}", build


def build_status_panel(self) -> QtWidgets.QWidget:
    """The main window's central widget.  Expects ``self._receiver_label``,
    ``tuned_freq_label``, ``_msk_monitor_label`` and ``utc_clock_label``."""
    w = QtWidgets.QWidget()
    w.setObjectName("statusPanel")
    w.setStyleSheet(panel_stylesheet())
    v = QtWidgets.QVBoxLayout(w)
    v.setContentsMargins(14, 12, 14, 12)
    v.setSpacing(6)

    ver, build = version_text()
    tip = ("Wideband FT8 / FT4 / MSK144 skimmer for one radio.\n"
           f"Build: {build}\n"
           "Decodes: View → Roster.  Band picture: View → Band Activity.")
    head_row = QtWidgets.QHBoxLayout()
    head_row.setSpacing(8)
    head_row.setContentsMargins(0, 0, 0, 0)
    head = QtWidgets.QLabel("WS Skim")
    head.setFont(ui_font(TITLE_PT, bold=True))
    head.setToolTip(tip)
    tag = QtWidgets.QLabel("Program status")
    tag.setProperty("role", "tagline")
    tag.setFont(ui_font(TAGLINE_PT))
    tag.setToolTip(tip)
    head_row.addWidget(head)
    head_row.addWidget(tag)
    head_row.addStretch(1)
    v.addLayout(head_row)
    version = QtWidgets.QLabel(ver)
    version.setProperty("role", "version")
    version.setFont(ui_font(VERSION_PT))
    version.setToolTip(tip)
    v.addWidget(version)
    self._status_ver = ver
    self._status_head = head
    self._status_sub = tag
    self._status_version = version
    self._status_layout = v

    group = QtWidgets.QGroupBox("Status")
    group.setObjectName("statusGroup")
    group.setFont(ui_font(SECTION_PT))
    group_layout = QtWidgets.QVBoxLayout(group)
    group_layout.setContentsMargins(6, 10, 6, 6)
    group_layout.setSpacing(4)

    grid = QtWidgets.QGridLayout()
    grid.setHorizontalSpacing(10)
    grid.setVerticalSpacing(7)
    grid.setColumnStretch(2, 1)
    external = {"receiver": self._receiver_label, "centre": self.tuned_freq_label,
                "channels": self._msk_monitor_label, "utc": self.utc_clock_label}
    font = ui_font(BODY_PT)
    self._status_widgets = {}
    for r, (key, title, tip) in enumerate(ROWS):
        dot = QtWidgets.QLabel(_dot(OFF))
        dot.setTextFormat(QtCore.Qt.RichText)
        name = QtWidgets.QLabel(title)
        name.setProperty("role", "title")
        name.setFont(font)
        value = external.get(key) or QtWidgets.QLabel("—")
        value.setStyleSheet("")
        value.setFont(font)
        value.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        # Wrap rather than force the window's minimum width to the longest line.
        value.setWordWrap(True)
        value.setSizePolicy(QtWidgets.QSizePolicy.Expanding,
                            QtWidgets.QSizePolicy.Preferred)
        value.setMinimumWidth(80)
        for x in (dot, name, value):
            x.setToolTip(tip)
        grid.addWidget(dot, r, 0, QtCore.Qt.AlignVCenter)
        grid.addWidget(name, r, 1, QtCore.Qt.AlignVCenter)
        grid.addWidget(value, r, 2, QtCore.Qt.AlignVCenter)
        self._status_widgets[key] = (dot, name, value, tip)
    group_layout.addLayout(grid)
    v.addWidget(group)
    hint = QtWidgets.QLabel("Decodes: View → Roster  ·  Band picture: View → Band Activity")
    hint.setProperty("role", "hint")
    hint.setFont(ui_font(HINT_PT))
    hint.setWordWrap(True)
    v.addWidget(hint)
    self._status_hint = hint
    self._status_grid = grid
    self._status_group = group
    self._status_panel = w
    return w


def update_status_panel(self, now: float | None = None) -> None:
    """Refresh the dots and values (about once a second)."""
    widgets = getattr(self, "_status_widgets", None)
    if not widgets:
        return
    try:
        rows = status_rows(self, now)
    except Exception as e:                          # never kill the display loop
        dot, _n, value, _t = widgets["error"]
        value.setText(f"status error: {e}")
        return
    for key, row in rows.items():
        if key not in widgets:
            continue
        dot, name, value, tip = widgets[key]
        dot.setText(_dot(row.level, getattr(self, "_status_zoom", ZOOM_DEFAULT)))
        if row.value is not None:
            value.setText(row.value)
        full = tip + (f"\n\n{row.tip}" if row.tip else "") + \
            f"\n\nStatus: {LEVEL_WORDS[row.level]}"
        for x in (dot, name, value):
            x.setToolTip(full)
        visible = not (key in ("channels", "tuner2", "averaging") and row.level == OFF)
        for x in (dot, name, value):
            x.setVisible(visible)


# Comfortable default for the central pane so the main window can stay at
# the 520x560 size setup_ui asks for (menu, toolbar and status bar add a
# little more).  The scroll area's own size hint would otherwise be the
# full status page, which is what pinned the window before.
_STATUS_MIN_SIZE = QtCore.QSize(360, 280)
_STATUS_PANE_HINT = QtCore.QSize(520, 470)
_STATUS_PANE_MIN = QtCore.QSize(360, 200)


class _StatusScroll(QtWidgets.QScrollArea):
    """Lets the main window shrink below the status page's size hint."""

    def sizeHint(self):
        return QtCore.QSize(_STATUS_PANE_HINT)

    def minimumSizeHint(self):
        return QtCore.QSize(_STATUS_PANE_MIN)


def attach_status_panel(self) -> QtWidgets.QWidget:
    """Build the status page, put it in a scroll area, and make it the
    main window's central widget.  Growing still stretches the value
    column and the space under the rows; shrinking wraps long lines and
    scrolls if the window is smaller than the page."""
    panel = build_status_panel(self)
    scroll = _StatusScroll()
    scroll.setObjectName("statusScroll")
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
    scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
    scroll.setStyleSheet(scroll_stylesheet())
    scroll.setWidget(panel)
    self.setCentralWidget(scroll)
    self.setMinimumSize(_STATUS_MIN_SIZE)
    return panel


# ── Zoom (Ctrl + / Ctrl − / Ctrl 0) ────────────────────────────────────────

#: Status-page zoom steps, percent of the usual size.
ZOOM_STEPS = (70, 80, 90, 100, 110, 125, 150, 175, 200, 225, 250)
ZOOM_DEFAULT = 100
ZOOM_KEY = "status_zoom_percent"

_HEAD_PT = TITLE_PT
_BODY_PT = BODY_PT
_SUB_PT = TAGLINE_PT
_DOT_PT = DOT_PT


def clamp_zoom(percent) -> int:
    """Nearest allowed zoom step; unknown values become 100%."""
    try:
        p = int(percent)
    except (TypeError, ValueError):
        return ZOOM_DEFAULT
    return min(ZOOM_STEPS, key=lambda s: abs(s - p))


def next_zoom(percent, direction: int) -> int:
    """Step ``direction`` (+1 or −1) along :data:`ZOOM_STEPS`, stopping at the ends."""
    steps = ZOOM_STEPS
    cur = clamp_zoom(percent)
    i = steps.index(cur)
    i = max(0, min(len(steps) - 1, i + int(direction)))
    return steps[i]


def _scaled_pt(base: int, percent) -> int:
    return max(1, int(base * clamp_zoom(percent) / 100.0 + 0.5))


def _scaled_px(base: int, percent) -> int:
    return max(1, int(base * clamp_zoom(percent) / 100.0 + 0.5))


def _settings():
    from .visualizer import _SETTINGS
    return _SETTINGS


def apply_status_zoom(self, percent, *, persist: bool = True) -> int:
    """Set the status page fonts to ``percent`` and optionally remember it."""
    zoom = clamp_zoom(percent)
    self._status_zoom = zoom
    head = getattr(self, "_status_head", None)
    if head is not None:
        head.setFont(ui_font(_scaled_pt(TITLE_PT, zoom), bold=True))
    body = ui_font(_scaled_pt(BODY_PT, zoom))
    sub_font = ui_font(_scaled_pt(TAGLINE_PT, zoom))
    ver_font = ui_font(_scaled_pt(VERSION_PT, zoom))
    sub = getattr(self, "_status_sub", None)
    if sub is not None:
        sub.setFont(sub_font)
    version = getattr(self, "_status_version", None)
    if version is not None:
        version.setFont(ver_font)
        version.setText(getattr(self, "_status_ver", version.text()))
    hint = getattr(self, "_status_hint", None)
    if hint is not None:
        hint.setFont(ui_font(_scaled_pt(HINT_PT, zoom)))
    group = getattr(self, "_status_group", None)
    if group is not None:
        group.setFont(ui_font(_scaled_pt(SECTION_PT, zoom)))
    widgets = getattr(self, "_status_widgets", None) or {}
    for _key, (dot, name, value, _tip) in widgets.items():
        # Keep the current colour; only the size changes.
        text = dot.text()
        level = next((lv for lv, color in LEVEL_COLORS.items()
                      if color in text), OFF)
        dot.setText(_dot(level, zoom))
        name.setFont(body)
        value.setFont(body)
    layout = getattr(self, "_status_layout", None)
    if layout is not None:
        layout.setContentsMargins(
            _scaled_px(14, zoom), _scaled_px(12, zoom),
            _scaled_px(14, zoom), _scaled_px(12, zoom))
        layout.setSpacing(_scaled_px(6, zoom))
    grid = getattr(self, "_status_grid", None)
    if grid is not None:
        grid.setHorizontalSpacing(_scaled_px(10, zoom))
        grid.setVerticalSpacing(_scaled_px(7, zoom))
    in_act = getattr(self, "_status_zoom_in_action", None)
    out_act = getattr(self, "_status_zoom_out_action", None)
    if in_act is not None:
        in_act.setEnabled(zoom < ZOOM_STEPS[-1])
    if out_act is not None:
        out_act.setEnabled(zoom > ZOOM_STEPS[0])
    if persist:
        try:
            _settings().setValue(ZOOM_KEY, zoom)
        except Exception:
            log.debug('%s: ignored error', 'apply_status_zoom', exc_info=True)
    return zoom


def zoom_in_status(self) -> int:
    return apply_status_zoom(self, next_zoom(getattr(self, "_status_zoom", ZOOM_DEFAULT), 1))


def zoom_out_status(self) -> int:
    return apply_status_zoom(self, next_zoom(getattr(self, "_status_zoom", ZOOM_DEFAULT), -1))


def zoom_reset_status(self) -> int:
    return apply_status_zoom(self, ZOOM_DEFAULT)


def _zoom_shortcuts(zoom_in, zoom_out, zoom_reset) -> None:
    """Ctrl +/= (and keypad plus), Ctrl −, Ctrl 0 — same idea as a browser."""
    zoom_in.setShortcuts([
        QtGui.QKeySequence(QtCore.Qt.CTRL | QtCore.Qt.Key_Equal),
        QtGui.QKeySequence(QtCore.Qt.CTRL | QtCore.Qt.Key_Plus),
        QtGui.QKeySequence(QtCore.Qt.CTRL | QtCore.Qt.KeypadModifier | QtCore.Qt.Key_Plus),
    ])
    zoom_out.setShortcuts([
        QtGui.QKeySequence(QtCore.Qt.CTRL | QtCore.Qt.Key_Minus),
        QtGui.QKeySequence(QtCore.Qt.CTRL | QtCore.Qt.KeypadModifier | QtCore.Qt.Key_Minus),
    ])
    zoom_reset.setShortcuts([
        QtGui.QKeySequence(QtCore.Qt.CTRL | QtCore.Qt.Key_0),
        QtGui.QKeySequence(QtCore.Qt.CTRL | QtCore.Qt.KeypadModifier | QtCore.Qt.Key_0),
    ])
    for act in (zoom_in, zoom_out, zoom_reset):
        act.setShortcutContext(QtCore.Qt.WindowShortcut)


def setup_status_zoom(self, view_menu) -> None:
    """Add View → Zoom In / Zoom Out / Reset Zoom and apply the saved zoom."""
    zoom_in = QtWidgets.QAction("Zoom In", self)
    zoom_out = QtWidgets.QAction("Zoom Out", self)
    zoom_reset = QtWidgets.QAction("Reset Zoom", self)
    zoom_in.setToolTip("Make the status page text larger (Ctrl +)")
    zoom_out.setToolTip("Make the status page text smaller (Ctrl −)")
    zoom_reset.setToolTip("Return the status page text to its usual size (Ctrl 0)")
    _zoom_shortcuts(zoom_in, zoom_out, zoom_reset)
    zoom_in.triggered.connect(lambda _checked=False: zoom_in_status(self))
    zoom_out.triggered.connect(lambda _checked=False: zoom_out_status(self))
    zoom_reset.triggered.connect(lambda _checked=False: zoom_reset_status(self))
    view_menu.addSeparator()
    view_menu.addAction(zoom_in)
    view_menu.addAction(zoom_out)
    view_menu.addAction(zoom_reset)
    self._status_zoom_in_action = zoom_in
    self._status_zoom_out_action = zoom_out
    self._status_zoom_reset_action = zoom_reset
    try:
        saved = _settings().value(ZOOM_KEY, ZOOM_DEFAULT)
    except Exception:
        saved = ZOOM_DEFAULT
    apply_status_zoom(self, saved, persist=False)
