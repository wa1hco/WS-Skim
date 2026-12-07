# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# Licensed under GPL-3.0-or-later.
"""WSJT-X for WS Skim's frequency list (Settings > Frequencies, "Pref" column)
read from its ini, and the home dial taken from it."""
from __future__ import annotations

import os
import struct
from types import SimpleNamespace

import pytest

from ws_skim.sources import flex_pan
from ws_skim.wsjtx import wsjtx_freqlist as fl
from ws_skim.wsjtx.wsjtx_udp import band_label


# ── a WSJT-X ini writer (what Settings > Frequencies leaves in the file) ─────

def _cstr(s: str) -> bytes:
    b = s.encode("ascii") + b"\x00"
    return struct.pack(">I", len(b)) + b


def _qstr(s: str) -> bytes:
    if not s:
        return struct.pack(">I", 0xFFFFFFFF)
    b = s.encode("utf-16-be")
    return struct.pack(">I", len(b)) + b


def _qdt(date_bytes: int) -> bytes:
    date = (struct.pack(">q", 0) if date_bytes == 8 else struct.pack(">i", 0))
    return date + struct.pack(">I", 0) + b"\x01"


def variant_bytes(items, date_bytes=4) -> bytes:
    """``items``: (freq_hz, mode, pref[, description]) tuples."""
    out = struct.pack(">I", 0x7F) + b"\x00" + b"FrequencyList_v2_101::FrequencyItems\x00"
    out += struct.pack(">I", len(items))
    for it in items:
        f, mode, pref = it[:3]
        desc = it[3] if len(it) > 3 else ""
        out += (struct.pack(">Q", f) + _cstr(mode) + _cstr("ALL") + _qdt(date_bytes) + _qdt(date_bytes)
                + _qstr(desc) + _qstr("") + bytes([1 if pref else 0]))
    return out


def ini_text(items, date_bytes=4) -> str:
    raw = variant_bytes(items, date_bytes)
    esc = "".join(chr(b) if (48 <= b < 58 or 65 <= b < 91 or 97 <= b < 123) else f"\\x{b:02x}"
                  for b in raw)
    return ("[Common]\nMyCall=WA1HCO\n"
            f'FrequenciesForRegionModes_v2="@Variant({esc})"\nFoo=1\n')


# Jeff's 40 m: FT8 7.074 and FT4 7.0475 preferred, an ALL entry at 7.052 preferred too.
JEFF = [
    (7_056_000, "FT8", False), (7_074_000, "FT8", True), (7_047_500, "FT4", True),
    (7_052_000, "ALL", True), (7_076_000, "JT65", False), (7_078_000, "JT9", False),
    (14_074_000, "FT8", True), (50_313_000, "FT8", True), (144_174_000, "FT8", True),
]


def _pref(entries, mode, band_mhz, near=None):
    return fl.preferred_dial_mhz(entries, mode, band_label(band_mhz * 1e6),
                                 near if near is not None else band_mhz, band_label)


@pytest.mark.parametrize("date_bytes", [4, 8])
def test_parses_both_qt_layouts(date_bytes):
    e = fl.parse_ini_text(ini_text(JEFF, date_bytes))
    assert [(x.freq_hz, x.mode, x.preferred) for x in e] == [(f, m, p) for f, m, p in JEFF]


def test_description_text_survives():
    e = fl.parse_ini_text(ini_text([(7_074_000, "FT8", True, "Calling \u00e9")]))
    assert e[0].description == "Calling \u00e9"


def test_preferred_ft8_is_the_pref_ft8_entry_not_the_all_entry():
    e = fl.parse_ini_text(ini_text(JEFF))
    assert _pref(e, "FT8", 7.074) == 7.074
    assert _pref(e, "FT4", 7.074) == 7.0475
    assert _pref(e, "FT8", 14.074) == 14.074
    assert _pref(e, "FT8", 50.313) == 50.313
    assert _pref(e, "FT8", 144.174) == 144.174


def test_all_entries_never_count():
    e = fl.parse_ini_text(ini_text([(7_052_000, "ALL", True), (7_074_000, "FT8", False)]))
    assert _pref(e, "FT8", 7.074) is None            # not 7.052, not the unmarked 7.074


def test_nothing_preferred_is_none_and_mode_must_match_exactly():
    e = fl.parse_ini_text(ini_text([(7_074_000, "FT8", False), (7_047_500, "FT4", True)]))
    assert _pref(e, "FT8", 7.074) is None
    assert _pref(e, "JT65", 7.074) is None
    assert _pref(None, "FT8", 7.074) is None


def test_several_preferred_use_the_one_nearest_the_last_used_dial():
    e = fl.parse_ini_text(ini_text([(7_056_000, "FT8", True), (7_074_000, "FT8", True)]))
    assert _pref(e, "FT8", 7.074, near=7.075) == 7.074
    assert _pref(e, "FT8", 7.074, near=7.050) == 7.056


def test_other_band_preferred_does_not_leak():
    e = fl.parse_ini_text(ini_text([(14_074_000, "FT8", True)]))
    assert _pref(e, "FT8", 7.074) is None


def test_unreadable_list_is_none_not_an_error(tmp_path, caplog):
    p = tmp_path / "w.ini"
    p.write_text('FrequenciesForRegionModes_v2="@Variant(\\x00\\x01garbage)"\n')
    assert fl.read_entries(p) is None
    assert fl.read_entries(tmp_path / "missing.ini") is None
    p.write_text("[Common]\nMyCall=X\n")
    assert fl.read_entries(p) is None


def test_reread_when_the_file_changes_and_never_written(tmp_path):
    p = tmp_path / "w.ini"
    p.write_text(ini_text([(7_074_000, "FT8", False)]))
    os.utime(p, ns=(1_000_000_000, 1_000_000_000))
    before = (p.read_bytes(), p.stat().st_mtime_ns)
    assert _pref(fl.read_entries(p), "FT8", 7.074) is None
    assert (p.read_bytes(), p.stat().st_mtime_ns) == before          # untouched
    p.write_text(ini_text([(7_074_000, "FT8", True)]))
    os.utime(p, ns=(2_000_000_000, 2_000_000_000))
    assert _pref(fl.read_entries(p), "FT8", 7.074) == 7.074


# ── the home dial ────────────────────────────────────────────────────────────

def _eng(mode="FT8", pm=("FT8", "FT4"), calling=7.056):
    return SimpleNamespace(mode=mode, period_modes=pm, calling_freq_mhz=calling)


def _ini(monkeypatch, tmp_path, items):
    p = tmp_path / "WSJT-X - Skim.ini"
    p.write_text(ini_text(items))
    monkeypatch.setattr(flex_pan, "pref_ini_path", lambda: p)
    return p


def test_home_dial_is_the_pref_ft8_over_the_last_used_dial(monkeypatch, tmp_path):
    _ini(monkeypatch, tmp_path, JEFF)
    assert flex_pan.home_dial_mhz(_eng(calling=7.056)) == 7.074     # last used 7.056, Pref 7.074
    assert flex_pan.home_dial_mhz(_eng(mode="FT4", pm=("FT4",), calling=7.074)) == 7.0475
    assert flex_pan.home_dial_mhz(_eng(calling=14.074)) == 14.074


def test_home_dial_falls_back_when_nothing_is_preferred(monkeypatch, tmp_path):
    _ini(monkeypatch, tmp_path, [(7_074_000, "FT8", False), (7_052_000, "ALL", True)])
    assert flex_pan.home_dial_mhz(_eng(calling=7.0745)) == 7.0745   # the stored dial
    assert flex_pan.home_dial_mhz(_eng(calling=14.074)) == 14.074


def test_home_dial_without_a_wsjtx_ini_is_the_stored_dial():
    assert flex_pan.home_dial_mhz(_eng(calling=7.074)) == 7.074     # conftest: no ini


def test_home_dial_follows_a_changed_list(monkeypatch, tmp_path):
    p = _ini(monkeypatch, tmp_path, [(7_056_000, "FT8", True)])
    os.utime(p, ns=(1_000_000_000, 1_000_000_000))
    assert flex_pan.home_dial_mhz(_eng(calling=7.074)) == 7.056
    p.write_text(ini_text([(7_074_000, "FT8", True)]))
    os.utime(p, ns=(2_000_000_000, 2_000_000_000))
    assert flex_pan.home_dial_mhz(_eng(calling=7.074)) == 7.074


def test_msk144_alone_has_no_home_dial(monkeypatch, tmp_path):
    _ini(monkeypatch, tmp_path, JEFF)
    assert flex_pan.home_dial_mhz(_eng(mode="MSK144", pm=(), calling=50.260)) is None
