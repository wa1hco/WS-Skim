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
"""Main window: modular WS Hub-style launcher layout for WS Skim.

Sections: Receiver, Bands & Modes, Decoding, Spots and reporting, and Updates.
Every section and control carries a plain-English tooltip, and status banners
always pair colour with clear text (never colour alone).

status_rows() and banner_state() are pure (no Qt) so they can be unit-tested.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass

from PyQt5 import QtCore, QtGui, QtWidgets

from .ws_style import (
    BANNER_BUSY_BG, BANNER_BUSY_FG,
    BANNER_DEFAULT_BG, BANNER_DEFAULT_FG,
    BANNER_ERR_BG, BANNER_ERR_FG,
    BANNER_OK_BG, BANNER_OK_FG,
    BANNER_PT,
    BANNER_WARN_BG, BANNER_WARN_FG,
    BODY_PT, DOT_PT, HINT_PT, LEVEL_COLORS, SECTION_PT,
    TAGLINE_PT, TITLE_PT, VERSION_PT,
    panel_stylesheet, scroll_stylesheet, ui_font,
)

log = logging.getLogger(__name__)

OK, WARN, ERR, OFF = "ok", "warn", "err", "off"
LEVEL_WORDS = {OK: "working", WARN: "check", ERR: "not working", OFF: "off"}

BANNER_COLORS = {
    "ok": (BANNER_OK_BG, BANNER_OK_FG),
    "warn": (BANNER_WARN_BG, BANNER_WARN_FG),
    "err": (BANNER_ERR_BG, BANNER_ERR_FG),
    "busy": (BANNER_BUSY_BG, BANNER_BUSY_FG),
    "default": (BANNER_DEFAULT_BG, BANNER_DEFAULT_FG),
}

#: Source picker entries: (source_mode key, display label, handler method name).
SOURCE_OPTIONS = (
    ("idle", "None (choose receiver)", None),
    ("radio", "Flex Radio", "on_select_source_radio"),
    ("usrp", "USRP B210", "on_select_source_usrp"),
    ("airspy", "Airspy HF+", "on_select_source_airspy"),
    ("rtlsdr", "NESDR Smart (RTL-SDR)", "on_select_source_rtlsdr"),
    ("sdrangel", "SDRangel", "on_select_source_sdrangel"),
    ("sdrconnect", "SDRplay (SDRconnect)", "on_select_source_sdrconnect"),
    ("kiwi", "KiwiSDR", "on_select_source_kiwi"),
    ("wav", "WAV File", "on_select_source_wav"),
)

_SOURCE_NAMES = {
    "radio": "Flex Radio",
    "usrp": "USRP B210",
    "airspy": "Airspy HF+",
    "rtlsdr": "NESDR Smart (RTL-SDR)",
    "sdrangel": "SDRangel",
    "sdrconnect": "SDRplay (SDRconnect)",
    "kiwi": "KiwiSDR",
    "wav": "WAV File",
    "idle": "none",
}

#: Order and titles of the status rows.  (key, title, tooltip)
ROWS = (
    ("receiver", "Connection", "The radio WS Skim is listening to (Source picker above), with "
                               "its data rate, loss and noise-blanker activity."),
    ("band", "Band / modes", "The band picked in Bands & Modes and the modes being decoded."),
    ("centre", "Centre frequency", "Where the receiver is tuned (the middle of its span)."),
    ("iq", "IQ data", "Radio samples arriving per second, against the rate expected. "
                      "Green when at least 95% arrive."),
    ("tuner2", "Tuner 2", "The RSPduo's second tuner (Tuner 2 in Bands & Modes): its band, "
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
    ("udp", "WSJT-X UDP", "Bidirectional WSJT-X UDP: sends decodes to WS Hub, GridTracker, "
                          "JTAlert and others, and listens for click-to-work from WSJT-X "
                          "(View → Reporting)."),
    ("psk", "PSKReporter", "Spots uploaded to pskreporter.info (View → Reporting)."),
    ("dx", "DX cluster", "Spots sent to a DX cluster node (View → Reporting)."),
    ("channels", "MSK144 channels", "IF channels the MSK144 detector watches, kHz from "
                                    "the centre."),
    ("error", "Last error", "The most recent reporting error, if any."),
    ("utc", "UTC", "The computer's clock, UTC.  FT8 and FT4 need it within about a second."),
)

_ROW_META = {key: (title, tip) for key, title, tip in ROWS}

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
    """The band a dial frequency is on, as 6 m / 2 m / 70 cm; '' if unknown."""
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
    """6 m · FT8 + FT4 - the band by name, not the dial frequency."""
    modes = " + ".join(_modes(eng))
    label = band_name(getattr(eng, "calling_freq_mhz", None))
    if not label:
        combo = getattr(eng, "_band_combo", None)
        if combo is not None:
            parts = combo.currentText().split()
            label = parts[0] if parts else ""
    return f"{label} · {modes}" if label else modes


def iq_health(eng, now: float | None = None) -> tuple[str, str]:
    """(text, level) from how fast eng._iq_abs_sample grows."""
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
    """Last-period decoded/found counts, or off when none are ticked."""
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


def reporting_rows(rpt, eng=None) -> dict[str, Row]:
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
        base = f"on ↔ {dest} · {rpt.stat_udp_sent:,} sent"
        if eng is not None and getattr(eng, "_skim_link", None) is not None:
            base += " · listening for WSJT-X - Skim (click-to-work)"
        tip = "Instances: " + (", ".join(ids) if ids else "none yet")
        out["udp"] = Row("udp", base, level, tip)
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
    """Every row's value and level (pure: reads eng only)."""
    rows: dict[str, Row] = {}
    src = getattr(eng, "source_mode", "idle") or "idle"
    iq_txt, iq_level = iq_health(eng, now)
    rows["receiver"] = Row("receiver", "none · pick a source above" if src == "idle"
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
    rows.update(reporting_rows(getattr(eng, "reporter", None), eng=eng))
    msk = "MSK144" in _modes(eng)
    rows["channels"] = Row("channels", None, OK if msk else OFF)
    rows["utc"] = Row("utc", None, OK)
    return rows


def banner_state(
    eng,
    update_tag: str | None = None,
    *,
    iq_txt: str | None = None,
    iq_level: str | None = None,
) -> tuple[str, str, str]:
    """Return (text, level, tooltip) for the Hub-style status banner.

    Levels: ok, warn, err, busy, default.  Always pairs colour with
    plain-English text (never colour alone).
    """
    src = getattr(eng, "source_mode", "idle") or "idle"
    src_name = _SOURCE_NAMES.get(src, src)
    upd = (update_tag if update_tag is not None
           else getattr(eng, "_available_update_tag", "") or "")

    if src == "idle":
        if upd:
            return (
                f"WS Skim {upd} is available",
                "warn",
                "A newer release is waiting in Updates below. Nothing is installed until you choose it.",
            )
        return (
            "Choose a receiver to start decoding",
            "default",
            "Pick a radio in the Receiver section below.",
        )

    if iq_txt is None or iq_level is None:
        iq_txt, iq_level = iq_health(eng)

    if iq_level == ERR:
        return (
            f"{src_name} — no IQ data",
            "err",
            f"{iq_txt}. Check the receiver connection or click Configure…",
        )

    if iq_txt.startswith("starting"):
        return (
            f"Starting {src_name}…",
            "busy",
            f"Waiting for IQ data from {src_name}.",
        )

    if iq_level == WARN:
        return (
            f"{src_name} — IQ data degraded",
            "warn",
            f"{iq_txt}. Samples are arriving below the expected rate.",
        )

    if upd:
        return (
            f"WS Skim {upd} is available",
            "warn",
            "A newer release is waiting in Updates below. Nothing is installed until you choose it.",
        )

    band = band_name(getattr(eng, "calling_freq_mhz", None))
    if band:
        text = f"{src_name} is connected · decoding {band}"
    else:
        text = f"{src_name} is connected"
    return (
        text,
        "ok",
        "Receiver is streaming normally and WS Skim is decoding.",
    )


# ── Qt panel ───────────────────────────────────────────────────────────────

def _dot(level: str, percent: int | None = None) -> str:
    pt = _scaled_pt(_DOT_PT, percent)
    return f'<span style="color:{LEVEL_COLORS[level]}; font-size:{pt}pt;">&#9679;</span>'


def version_text() -> tuple[str, str]:
    """("v0.1.4-test.16", "0.1.4 (46ba0c9)"): the version shown to the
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


def _add_status_row(
    grid: QtWidgets.QGridLayout,
    row_idx: int,
    key: str,
    external: dict[str, QtWidgets.QLabel],
    widgets_out: dict,
    font: QtGui.QFont,
) -> None:
    title, tip = _ROW_META[key]
    dot = QtWidgets.QLabel(_dot(OFF))
    dot.setTextFormat(QtCore.Qt.RichText)
    name = QtWidgets.QLabel(title)
    name.setProperty("role", "title")
    name.setFont(font)
    value = external.get(key) or QtWidgets.QLabel("—")
    value.setStyleSheet("")
    value.setFont(font)
    value.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
    value.setWordWrap(True)
    value.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Preferred)
    value.setMinimumWidth(80)
    for x in (dot, name, value):
        x.setToolTip(tip)
    grid.addWidget(dot, row_idx, 0, QtCore.Qt.AlignVCenter)
    grid.addWidget(name, row_idx, 1, QtCore.Qt.AlignVCenter)
    grid.addWidget(value, row_idx, 2, QtCore.Qt.AlignVCenter)
    widgets_out[key] = (dot, name, value, tip)


def _make_section(title: str, tip: str, object_name: str) -> tuple[QtWidgets.QGroupBox, QtWidgets.QVBoxLayout]:
    group = QtWidgets.QGroupBox(title)
    group.setObjectName(object_name)
    group.setFont(ui_font(SECTION_PT))
    group.setToolTip(tip)
    lay = QtWidgets.QVBoxLayout(group)
    lay.setContentsMargins(10, 12, 10, 8)
    lay.setSpacing(6)
    return group, lay


def _make_row_grid() -> QtWidgets.QGridLayout:
    grid = QtWidgets.QGridLayout()
    grid.setHorizontalSpacing(10)
    grid.setVerticalSpacing(6)
    grid.setColumnStretch(2, 1)
    return grid


def _on_source_combo_changed(win, idx: int) -> None:
    combo = getattr(win, "_source_combo", None)
    if combo is None or idx < 0:
        return
    src = combo.itemData(idx)
    if not src or src == "idle":
        return
    if src == getattr(win, "source_mode", "idle") and src != "wav":
        return
    handler_name = next((h for k, _lbl, h in SOURCE_OPTIONS if k == src), None)
    if handler_name and hasattr(win, handler_name):
        getattr(win, handler_name)()


def _on_configure_source(win) -> None:
    src = getattr(win, "source_mode", "idle") or "idle"
    if src in ("idle", "wav"):
        return
    from .source_windows import show_source_window
    show_source_window(win, src)
    win_map = {
        "radio": "_flex_win",
        "usrp": "_usrp_win",
        "airspy": "_airspy_win",
        "rtlsdr": "_rtlsdr_win",
        "sdrangel": "_sdrangel_win",
        "sdrconnect": "_sdrconnect_win",
        "kiwi": "_kiwi_win",
    }
    attr = win_map.get(src)
    w = getattr(win, attr, None) if attr else None
    if w is not None:
        w.raise_()
        w.activateWindow()


def sync_source_controls(win, source: str | None = None) -> None:
    """Sync the Receiver Source combobox and Configure… button to source."""
    src = source or getattr(win, "source_mode", "idle") or "idle"
    combo = getattr(win, "_source_combo", None)
    if combo is not None:
        combo.blockSignals(True)
        for i in range(combo.count()):
            if combo.itemData(i) == src:
                combo.setCurrentIndex(i)
                break
        combo.blockSignals(False)
    btn = getattr(win, "_source_configure_btn", None)
    if btn is not None:
        has_win = src not in ("idle", "wav")
        btn.setEnabled(has_win)
        if has_win:
            name = _SOURCE_NAMES.get(src, src)
            btn.setToolTip(f"Open the {name} configuration and status window.")
        else:
            btn.setToolTip("Select a radio source to open its configuration window.")


def update_banner(
    win,
    *,
    iq_txt: str | None = None,
    iq_level: str | None = None,
) -> None:
    """Refresh the Hub-style status banner colour and plain-English text."""
    banner = getattr(win, "_status_banner", None)
    if banner is None:
        return
    text, level, tip = banner_state(win, iq_txt=iq_txt, iq_level=iq_level)
    bg, fg = BANNER_COLORS.get(level, BANNER_COLORS["default"])
    banner.setText(text)
    banner.setToolTip(tip)
    banner.setProperty("bannerLevel", level)
    banner.setStyleSheet(
        f"background: {bg}; color: {fg}; padding: 8px 12px; border-radius: 3px;"
    )


def build_status_panel(self) -> QtWidgets.QWidget:
    """The main window's central widget in the WS Hub modular launcher style."""
    from .update_ui import build_updates_section

    w = QtWidgets.QWidget()
    w.setObjectName("statusPanel")
    w.setStyleSheet(panel_stylesheet())
    v = QtWidgets.QVBoxLayout(w)
    v.setContentsMargins(14, 10, 14, 10)
    v.setSpacing(8)

    ver, build = version_text()
    tip = ("Wideband FT8 / FT4 / MSK144 skimmer for one radio.\n"
           f"Build: {build}\n"
           "Decodes: View → Roster.  Band picture: View → Band Activity.")

    # ── Header ────────────────────────────────────────────────────────────────
    head_row = QtWidgets.QHBoxLayout()
    head_row.setSpacing(8)
    head_row.setContentsMargins(0, 0, 0, 0)
    head = QtWidgets.QLabel("WS Skim")
    head.setFont(ui_font(TITLE_PT, bold=True))
    head.setToolTip(tip)
    tag = QtWidgets.QLabel("Wideband decoder for one radio")
    tag.setProperty("role", "tagline")
    tag.setFont(ui_font(TAGLINE_PT))
    tag.setToolTip(tip)
    mark = QtWidgets.QLabel("update")
    mark.setProperty("role", "mark")
    mark.setFont(ui_font(10))
    mark.setToolTip("An update is available. Nothing is installed until you choose it.")
    mark.setVisible(False)
    head_row.addWidget(head)
    head_row.addWidget(tag, 0, QtCore.Qt.AlignBottom)
    head_row.addStretch(1)
    head_row.addWidget(mark, 0, QtCore.Qt.AlignVCenter)
    v.addLayout(head_row)

    # ── Version + UTC row ─────────────────────────────────────────────────────
    ver_row = QtWidgets.QHBoxLayout()
    ver_row.setSpacing(4)
    ver_row.setContentsMargins(0, 0, 0, 0)
    version = QtWidgets.QLabel(f"Version: {ver}")
    version.setProperty("role", "version")
    version.setFont(ui_font(VERSION_PT))
    version.setToolTip(tip)
    utc_prefix = QtWidgets.QLabel("UTC")
    utc_prefix.setProperty("role", "version")
    utc_prefix.setFont(ui_font(VERSION_PT))
    utc_tip = _ROW_META["utc"][1]
    utc_prefix.setToolTip(utc_tip)
    utc_val = self.utc_clock_label
    utc_val.setProperty("role", "version")
    utc_val.setStyleSheet("")
    utc_val.setFont(ui_font(VERSION_PT))
    utc_val.setToolTip(utc_tip)
    ver_row.addWidget(version)
    ver_row.addStretch(1)
    ver_row.addWidget(utc_prefix)
    ver_row.addWidget(utc_val)
    v.addLayout(ver_row)

    # ── Status banner ─────────────────────────────────────────────────────────
    banner = QtWidgets.QLabel("")
    banner.setObjectName("statusBanner")
    banner.setFont(ui_font(BANNER_PT, bold=True))
    banner.setWordWrap(True)
    v.addWidget(banner)

    self._status_ver = ver
    self._status_head = head
    self._status_sub = tag
    self._status_version = version
    self._status_utc_prefix = utc_prefix
    self._update_mark_label = mark
    self._status_banner = banner
    self._status_layout = v

    font = ui_font(BODY_PT)
    external = {
        "receiver": self._receiver_label,
        "centre": self.tuned_freq_label,
        "channels": self._msk_monitor_label,
        "utc": self.utc_clock_label,
    }
    self._status_widgets = {}
    self._section_groups = []
    self._section_grids = []

    # ── 1. Receiver ───────────────────────────────────────────────────────────
    rx_group, rx_lay = _make_section(
        "Receiver",
        "Choose the radio WS Skim listens to and open its configuration window.",
        "receiverGroup",
    )
    rx_ctrl = QtWidgets.QHBoxLayout()
    rx_ctrl.setSpacing(8)
    src_lbl = QtWidgets.QLabel("Source")
    src_lbl.setProperty("role", "title")
    src_lbl.setFont(font)
    src_lbl.setToolTip("Pick the radio or WAV file WS Skim listens to.")
    src_combo = QtWidgets.QComboBox()
    src_combo.setFont(font)
    src_combo.setMinimumWidth(200)
    src_combo.setToolTip("Pick the radio or WAV file WS Skim listens to.")
    for key, label, _handler in SOURCE_OPTIONS:
        src_combo.addItem(label, key)
    src_combo.currentIndexChanged.connect(lambda idx: _on_source_combo_changed(self, idx))
    cfg_btn = QtWidgets.QPushButton("Configure…")
    cfg_btn.setFont(font)
    cfg_btn.setToolTip("Open the active receiver's configuration and status window.")
    cfg_btn.clicked.connect(lambda _checked=False: _on_configure_source(self))
    rx_ctrl.addWidget(src_lbl)
    rx_ctrl.addWidget(src_combo, 1)
    rx_ctrl.addWidget(cfg_btn)
    rx_lay.addLayout(rx_ctrl)

    rx_grid = _make_row_grid()
    for i, key in enumerate(("receiver", "iq", "tuner2", "audio")):
        _add_status_row(rx_grid, i, key, external, self._status_widgets, font)
    rx_lay.addLayout(rx_grid)
    v.addWidget(rx_group)

    self._receiver_group = rx_group
    self._status_group = rx_group
    self._source_label = src_lbl
    self._source_combo = src_combo
    self._source_configure_btn = cfg_btn
    self._section_groups.append(rx_group)
    self._section_grids.append(rx_grid)

    # ── 2. Bands & Modes ──────────────────────────────────────────────────────
    bm_group, bm_lay = _make_section(
        "Bands && Modes",
        "Band to listen on and which digital modes to decode (synced with the Mode menu).",
        "bandsGroup",
    )
    bm_ctrl = QtWidgets.QHBoxLayout()
    bm_ctrl.setSpacing(8)
    band_lbl = getattr(self, "_band_label", None) or QtWidgets.QLabel("Band")
    band_lbl.setText("Band")
    band_lbl.setProperty("role", "title")
    band_lbl.setFont(font)
    band_lbl.setToolTip("Band to listen on.")
    band_combo = getattr(self, "_band_combo", None)
    if band_combo is None:
        band_combo = QtWidgets.QComboBox()
        self._band_combo = band_combo
    band_combo.setFont(font)
    band_combo.setMinimumWidth(160)
    band_combo.setToolTip("Choose the band for the active receiver.")
    modes_lbl = QtWidgets.QLabel("Modes")
    modes_lbl.setProperty("role", "title")
    modes_lbl.setFont(font)
    modes_lbl.setToolTip("Tick any combination of FT8, FT4 and MSK144 (synced with the Mode menu).")
    bm_ctrl.addWidget(band_lbl)
    bm_ctrl.addWidget(band_combo)
    bm_ctrl.addSpacing(10)
    bm_ctrl.addWidget(modes_lbl)

    from . import ft8_window as _ft8w
    self._mode_checkboxes = {}
    for mode in ("FT8", "FT4", "MSK144"):
        cb = QtWidgets.QCheckBox(mode)
        cb.setFont(font)
        cb.setChecked(True)
        cb.setToolTip(f"Decode {mode} (synced with Mode → {mode}).")
        cb.clicked.connect(lambda _c, m=mode: _ft8w.on_mode_checkbox(self, m))
        bm_ctrl.addWidget(cb)
        self._mode_checkboxes[mode] = cb
    bm_ctrl.addStretch(1)
    bm_lay.addLayout(bm_ctrl)

    rx2_row = getattr(self, "_rx2_row", None)
    if rx2_row is not None:
        bm_lay.addWidget(rx2_row)
        from . import rx2_controls as _rx2c
        _rx2c.update_visibility(self)

    bm_grid = _make_row_grid()
    for i, key in enumerate(("centre", "channels")):
        _add_status_row(bm_grid, i, key, external, self._status_widgets, font)
    bm_lay.addLayout(bm_grid)
    v.addWidget(bm_group)

    self._bands_group = bm_group
    self._band_label = band_lbl
    self._modes_label = modes_lbl
    self._section_groups.append(bm_group)
    self._section_grids.append(bm_grid)

    # ── 3. Decoding ───────────────────────────────────────────────────────────
    dec_group, dec_lay = _make_section(
        "Decoding",
        "Live decode rates and false-decode filtering.",
        "decodingGroup",
    )
    dec_grid = _make_row_grid()
    for i, key in enumerate(("decodes", "averaging", "filtered")):
        _add_status_row(dec_grid, i, key, external, self._status_widgets, font)
    dec_lay.addLayout(dec_grid)
    v.addWidget(dec_group)

    self._decoding_group = dec_group
    self._section_groups.append(dec_group)
    self._section_grids.append(dec_grid)

    # ── 4. Spots and reporting ────────────────────────────────────────────────
    rpt_group, rpt_lay = _make_section(
        "Spots and reporting",
        "Where WS Skim sends spots and listens for WSJT-X click-to-work (View → Reporting).",
        "reportingGroup",
    )
    rpt_grid = _make_row_grid()
    for i, key in enumerate(("udp", "psk", "dx", "error")):
        _add_status_row(rpt_grid, i, key, external, self._status_widgets, font)
    rpt_lay.addLayout(rpt_grid)
    v.addWidget(rpt_group)

    self._reporting_group = rpt_group
    self._section_groups.append(rpt_group)
    self._section_grids.append(rpt_grid)

    # ── 5. Updates ────────────────────────────────────────────────────────────
    upd_group = build_updates_section(self)
    upd_group.setFont(ui_font(SECTION_PT))
    v.addWidget(upd_group)
    self._section_groups.append(upd_group)

    # ── Footer hint ───────────────────────────────────────────────────────────
    hint = QtWidgets.QLabel("Decodes: View → Roster  ·  Band picture: View → Band Activity")
    hint.setProperty("role", "hint")
    hint.setFont(ui_font(HINT_PT))
    hint.setWordWrap(True)
    v.addWidget(hint)
    v.addStretch(1)

    self._status_hint = hint
    self._status_grid = rx_grid
    self._status_panel = w

    sync_source_controls(self)
    _ft8w.sync_mode_checkboxes(self)
    update_banner(self)
    return w


def update_status_panel(self, now: float | None = None) -> None:
    """Refresh the dots, values, banner and controls (about once a second)."""
    widgets = getattr(self, "_status_widgets", None)
    if not widgets:
        return
    try:
        rows = status_rows(self, now)
    except Exception as e:                          # never kill the display loop
        if "error" in widgets:
            _dot_w, _n, value, _t = widgets["error"]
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
        visible = not (key in ("channels", "tuner2", "averaging", "audio") and row.level == OFF)
        for x in (dot, name, value):
            x.setVisible(visible)

    iq_row = rows.get("iq")
    update_banner(
        self,
        iq_txt=iq_row.value if iq_row else None,
        iq_level=iq_row.level if iq_row else None,
    )
    sync_source_controls(self)


_STATUS_MIN_SIZE = QtCore.QSize(360, 280)
_STATUS_PANE_HINT = QtCore.QSize(600, 760)
_STATUS_PANE_MIN = QtCore.QSize(360, 200)


class _StatusScroll(QtWidgets.QScrollArea):
    """Lets the main window shrink below the status page's size hint."""

    def sizeHint(self):
        return QtCore.QSize(_STATUS_PANE_HINT)

    def minimumSizeHint(self):
        return QtCore.QSize(_STATUS_PANE_MIN)


def attach_status_panel(self) -> QtWidgets.QWidget:
    """Build the modular main page, put it in a scroll area, and make it the
    main window's central widget."""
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
    """Step direction (+1 or −1) along ZOOM_STEPS, stopping at the ends."""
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
    """Set the main page fonts to percent and optionally remember it."""
    zoom = clamp_zoom(percent)
    self._status_zoom = zoom
    head = getattr(self, "_status_head", None)
    if head is not None:
        head.setFont(ui_font(_scaled_pt(TITLE_PT, zoom), bold=True))
    body = ui_font(_scaled_pt(BODY_PT, zoom))
    sub_font = ui_font(_scaled_pt(TAGLINE_PT, zoom))
    ver_font = ui_font(_scaled_pt(VERSION_PT, zoom))
    sec_font = ui_font(_scaled_pt(SECTION_PT, zoom))

    sub = getattr(self, "_status_sub", None)
    if sub is not None:
        sub.setFont(sub_font)
    version = getattr(self, "_status_version", None)
    if version is not None:
        version.setFont(ver_font)
        ver = getattr(self, "_status_ver", "")
        if ver:
            version.setText(f"Version: {ver}")
    for attr in ("_status_utc_prefix", "utc_clock_label"):
        lbl = getattr(self, attr, None)
        if lbl is not None:
            lbl.setFont(ver_font)
    mark = getattr(self, "_update_mark_label", None)
    if mark is not None:
        mark.setFont(ui_font(_scaled_pt(10, zoom)))
    banner = getattr(self, "_status_banner", None)
    if banner is not None:
        banner.setFont(ui_font(_scaled_pt(BANNER_PT, zoom), bold=True))

    for group in getattr(self, "_section_groups", None) or ():
        group.setFont(sec_font)
    for grid in getattr(self, "_section_grids", None) or ():
        grid.setHorizontalSpacing(_scaled_px(10, zoom))
        grid.setVerticalSpacing(_scaled_px(6, zoom))

    for attr in (
        "_source_label", "_source_combo", "_source_configure_btn",
        "_band_label", "_band_combo", "_modes_label",
        "_updates_status_label", "_updates_list", "_updates_summary_label",
        "_updates_check_btn", "_updates_install_btn", "_updates_back_btn",
    ):
        w = getattr(self, attr, None)
        if w is not None:
            w.setFont(body)
    for cb in (getattr(self, "_mode_checkboxes", None) or {}).values():
        cb.setFont(body)

    lst = getattr(self, "_updates_list", None)
    if lst is not None:
        from .update_ui import _list_height_for
        lst.setFixedHeight(_list_height_for(lst, max(1, lst.count())))

    hint = getattr(self, "_status_hint", None)
    if hint is not None:
        hint.setFont(ui_font(_scaled_pt(HINT_PT, zoom)))

    widgets = getattr(self, "_status_widgets", None) or {}
    for dot, name, value, _tip in widgets.values():
        name.setFont(body)
        value.setFont(body)
        color = LEVEL_COLORS[OFF]
        txt = dot.text()
        for col in LEVEL_COLORS.values():
            if col in txt:
                color = col
                break
        level = next((k for k, v in LEVEL_COLORS.items() if v == color), OFF)
        dot.setText(_dot(level, zoom))

    layout = getattr(self, "_status_layout", None)
    if layout is not None:
        m = _scaled_px(14, zoom)
        layout.setContentsMargins(m, _scaled_px(10, zoom), m, _scaled_px(10, zoom))
        layout.setSpacing(_scaled_px(8, zoom))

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
            log.debug("%s: ignored error", "apply_status_zoom", exc_info=True)
    return zoom


def zoom_in_status(self) -> int:
    return apply_status_zoom(self, next_zoom(getattr(self, "_status_zoom", ZOOM_DEFAULT), +1))


def zoom_out_status(self) -> int:
    return apply_status_zoom(self, next_zoom(getattr(self, "_status_zoom", ZOOM_DEFAULT), -1))


def zoom_reset_status(self) -> int:
    return apply_status_zoom(self, ZOOM_DEFAULT)


def _zoom_shortcuts(zoom_in, zoom_out, zoom_reset) -> None:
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
