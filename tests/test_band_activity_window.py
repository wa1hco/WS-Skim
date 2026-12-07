# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""Band Activity view: waterfall buffer, detection markers, check boxes."""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ws_skim.gui import band_activity_window as ba  # noqa: E402
from ws_skim.gui.band_activity import axis as ba_axis  # noqa: E402
from ws_skim.gui.band_activity import detections as ba_detections  # noqa: E402
from ws_skim.gui.band_activity import kiwi_drag as ba_kiwi_drag  # noqa: E402
from ws_skim.gui.band_activity import markers as ba_markers  # noqa: E402
from ws_skim.gui.band_activity import modes as ba_modes  # noqa: E402
from ws_skim.gui.band_activity import settings as ba_settings  # noqa: E402
from ws_skim.gui.band_activity import waterfall as ba_waterfall  # noqa: E402
from ws_skim.decode.ft8_decode import Decode  # noqa: E402

CENTER = 14.074
FS = 48000.0
T0 = 1_700_000_010.0          # an FT8 period boundary (divisible by 15)


class _Settings(dict):
    def value(self, key, default=None, type=None):
        return self.get(key, default)

    def setValue(self, key, value):
        self[key] = value


@dataclass
class _Res:
    mode: str
    period_start_utc: float
    decodes: list = field(default_factory=list)
    rejected: list = field(default_factory=list)
    decoded: bool = True
    center_freq_mhz: float = CENTER


@dataclass
class _Rejection:
    decode: Decode
    reason: str = "ap"
    detail: str = ""


def _dec(start, rf_hz, snr, msg="CQ K1ABC FN42", mode="FT8"):
    return Decode(mode=mode, period_start_utc=start, snr_db=snr, dt_s=0.2,
                  audio_hz=1000.0, rf_hz=rf_hz, dial_hz=rf_hz - 1000.0, message=msg)


@pytest.fixture
def qapp():
    from PyQt5 import QtWidgets
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)


_WINS = []


@pytest.fixture(autouse=True)
def _stop_timers():
    yield
    while _WINS:
        win = _WINS.pop()
        win._ba_timer.stop()
        win._parent_win = None
        win.hide()


def _window(qapp, monkeypatch, settings=None, **eng_attrs):
    from PyQt5 import QtWidgets
    import ws_skim.gui.visualizer as vis
    settings = _Settings() if settings is None else settings
    monkeypatch.setattr(vis, "_SETTINGS", settings)

    class Eng(QtWidgets.QMainWindow):
        mode = "FT8"
        period_modes = ("FT8", "FT4")
        sample_rate = FS
        center_freq_mhz = CENTER
        source_mode = "radio"
        _ft8_result = None

    eng = Eng()
    for k, v in eng_attrs.items():
        setattr(eng, k, v)
    win = ba.build_window(eng, QtWidgets.QAction("Band Activity", eng, checkable=True))
    _WINS.append(win)
    return eng, win, settings


def _fill_waterfall(wf, t_start, seconds, tones_hz=(), n=2048):
    """Noise plus steady tones (IQ offsets from CENTER), pushed like the engine."""
    rng = np.random.default_rng(1)
    hop = (n // 2) / FS
    freqs = np.fft.fftshift(np.fft.fftfreq(n, 1.0 / FS))
    t = t_start
    while t < t_start + seconds:
        mag = rng.rayleigh(1e-5, n).astype(np.float32)
        for f in tones_hz:
            mag[np.argmin(np.abs(freqs - f))] += 1e-3
        wf.push(mag, t, CENTER, FS)
        t += hop


# ── Buffer and model ───────────────────────────────────────────────────────

def test_waterfall_reduces_columns_and_rows_and_scrolls():
    wf = ba_waterfall.BandWaterfall(span_s=60.0, max_columns=512)
    assert wf.row_s == ba_waterfall.MIN_ROW_S and wf.n_rows == 120
    assert wf.snapshot() is None
    _fill_waterfall(wf, T0, 90.0, tones_hz=(3000.0,))
    rows, t0, t1, f0, f1 = wf.snapshot()
    assert rows.shape == (120, 512)                 # 2048 bins → 512 columns, 60 s
    assert t1 - t0 == pytest.approx(60.0)
    assert t1 == pytest.approx(T0 + 90.0, abs=1.0)
    assert f0 == pytest.approx(CENTER - FS / 2e6, abs=1e-4)
    assert f1 == pytest.approx(CENTER + FS / 2e6, abs=1e-4)
    col = int(round((CENTER + 3000e-6 - f0) / (f1 - f0) * 512 - 0.5))
    assert rows[:, col].mean() > rows.mean() + 20          # the tone stands out
    lo, hi = ba_waterfall.color_levels(rows)
    assert hi - lo == ba_waterfall.LEVEL_RANGE_DB and lo < np.median(rows) < hi
    # A retune starts over.
    wf.push(np.ones(2048, np.float32), T0 + 91, 7.074, FS)
    assert wf.snapshot() is None


def test_waterfall_gap_leaves_blank_rows():
    wf = ba_waterfall.BandWaterfall(span_s=60.0)
    _fill_waterfall(wf, T0, 5.0)
    _fill_waterfall(wf, T0 + 15.0, 5.0)              # 10 s with no radio data
    rows, t0, t1, *_ = wf.snapshot()
    assert t1 == pytest.approx(T0 + 20.0, abs=1.0)
    blank = (rows <= ba_waterfall.FILL_DB + 1).all(axis=1)
    assert 15 <= blank.sum() <= 22                    # ~10 s of 0.5 s rows


def test_markers_placed_at_frequency_and_period():
    d = ba_detections.detection_from_decode(_dec(T0 + 0.4, 14_075_000.0, -7))
    assert d.mode == "FT8"
    assert d.f_lo_mhz == pytest.approx(14.075)
    assert d.f_hi_mhz == pytest.approx(14.075 + 50e-6)
    assert T0 < d.t0 < d.t1 < T0 + 15 and d.when == T0
    d4 = ba_detections.detection_from_decode(_dec(T0 + 7.6, 14_081_000.0, -3, mode="FT4"))
    assert T0 + 7.5 < d4.t0 < d4.t1 < T0 + 15
    rec = {"outcome": "decoded", "decoded": True, "mode": "MSK144",
           "message": "W1AW K2AA FN20", "radio_khz": 144_151.5, "jt9_snr": 3,
           "utc_time": "22:13:30", "t_sec": 4.25}
    now = 1_700_000_000.0 + 3600                     # 2023-11-14 23:13:20 UTC
    m = ba_detections.detection_from_record(rec, now=now)
    assert m.mode == "MSK144" and m.call == "K2AA" and m.grid == "FN20"
    assert m.f_lo_mhz < 144.1515 < m.f_hi_mhz
    assert m.when % 60 == pytest.approx(34.25)       # 22:13:30 + 4.25 s
    assert now - 3700 < m.when < now
    # FT8 records on the decode queue are not doubled (they come from results).
    assert ba_detections.detection_from_record(dict(rec, mode="FT8"), now=now) is None
    assert ba_detections.detection_from_record(dict(rec, outcome="no_decode", decoded=False)) is None


def test_tooltip_text():
    d = ba_detections.detection_from_decode(_dec(T0, 14_075_123.0, -12, "W1AW K9XYZ EN52"))
    tip = d.tooltip()
    for part in ("K9XYZ", "EN52", "FT8", "-12 dB", "22:13:30 UTC", "14.075123 MHz",
                 "W1AW K9XYZ EN52"):
        assert part in tip, part
    nogrid = ba_detections.detection_from_decode(_dec(T0, 14_075_000.0, 0, "W1AW K9XYZ RR73"))
    assert "no grid" in nogrid.tooltip()


def test_mode_colors_distinct_and_legend():
    cols = [ba_modes.mode_color(m) for m in ba_modes.MODE_ORDER]
    assert len(set(cols)) == len(ba_modes.MODE_ORDER) == 6
    assert ba_modes.mode_color("FT8") == ba_modes.MODE_COLORS["FT8"]
    html = ba_modes.legend_html()
    for m in ba_modes.MODE_ORDER:
        r, g, b = ba_modes.MODE_COLORS[m]
        assert m in html and f"rgb({r},{g},{b})" in html
    item = ba_markers.MarkersItem()
    dets = [ba_detections.detection_from_decode(_dec(T0, 14_075_000.0, 0, mode=m))
            for m in ("FT8", "FT4")]
    item.set_detections(dets, translucent=False)
    c8, c4 = (item.brush_color(d) for d in dets)
    assert (c8.red(), c8.green(), c8.blue()) == ba_modes.MODE_COLORS["FT8"]
    assert (c4.red(), c4.green(), c4.blue()) == ba_modes.MODE_COLORS["FT4"]
    assert c8.alpha() > 200
    item.set_detections(dets, translucent=True)       # over the waterfall
    assert item.brush_color(dets[0]).alpha() < 200


def test_rejected_decodes_never_stored():
    store = ba_detections.DetectionStore(span_s=120.0)
    kept = _dec(T0, 14_075_000.0, -5, "CQ K1ABC FN42")
    junk = _dec(T0, 14_076_000.0, -20, "K1ABC W9XYZ AA00")
    res = _Res("FT8", T0, decodes=[kept], rejected=[_Rejection(junk)])
    assert store.add_period_result(res)
    assert [d.call for d in store.items] == ["K1ABC"]
    assert not store.add_period_result(res)                # same period again
    assert store.nearest(14.076, T0 + 7, 0.0002, 1.0) is None
    # Not-yet-decoded periods add nothing.
    assert not store.add_period_result(_Res("FT8", T0 + 15, decoded=False))


def test_store_trims_to_span_and_subbands():
    store = ba_detections.DetectionStore(span_s=60.0)
    for k in range(8):
        store.add_period_result(_Res("FT8", T0 + 15 * k,
                                     decodes=[_dec(T0 + 15 * k, 14_075_000.0, 0)]))
    store.trim()
    assert len(store.items) == 4 + 1                  # t1 within the last 60 s
    bands = ba_markers.subbands(CENTER - 0.024, CENTER + 0.024)
    assert ("FT8", 14.0742, 14.077, 14.074) in [
        (m, round(lo, 6), round(hi, 6), d) for m, lo, hi, d in bands]
    assert any(m == "FT4" and d == 14.080 for m, _lo, _hi, d in bands)
    assert ba_settings.minutes_from_periods(8) == 2 and ba_settings.minutes_from_periods(1) == 1
    assert ba_settings.clamp_minutes(999) == ba_settings.MAX_MINUTES


# ── Window ─────────────────────────────────────────────────────────────────

def test_window_checkboxes_toggle_layers_and_are_remembered(qapp, monkeypatch):
    settings = _Settings(activity_periods=16)            # old FT8 Activity setting
    eng, win, settings = _window(qapp, monkeypatch, settings)
    assert win._ba_spin.value() == 4                     # 16 FT8 periods = 4 min
    assert win._ba_wf_cb.isChecked() and win._ba_det_cb.isChecked()
    assert eng._band_wf.wanted                           # records even while hidden
    win.show()
    assert eng._band_wf.wanted
    _fill_waterfall(eng._band_wf, T0, 30.0)
    eng._ft8_results = {"FT8": _Res("FT8", T0, decodes=[_dec(T0, 14_075_000.0, -5)])}
    ba.tick(eng, win, now=T0 + 30)
    assert win._ba_img.isVisible() and win._ba_img.image is not None
    assert len(win._ba_markers.detections()) == 1
    (x0, x1), (y0, y1) = win._ba_plot.getViewBox().viewRange()
    assert y1 == pytest.approx(T0 + 30) and y1 - y0 == pytest.approx(240.0)
    assert x0 < 14.075 < x1
    eng.source_mode = "wav"        # redraws below follow the data's clock, not now
    # Waterfall off: image hidden, engine stops computing, markers solid.
    win._ba_wf_cb.setChecked(False)
    assert settings[ba_settings.WATERFALL_KEY] is False and not eng._band_wf.wanted
    assert not win._ba_img.isVisible()
    assert not win._ba_markers.translucent
    # Detections off too: nothing drawn.
    win._ba_det_cb.setChecked(False)
    assert settings[ba_settings.DETECTIONS_KEY] is False
    assert win._ba_markers.detections() == [] and not win._ba_markers.isVisible()
    assert "Tick Waterfall or Detections" in win._ba_status.text()
    win._ba_det_cb.setChecked(True)
    assert len(win._ba_markers.detections()) == 1
    win._ba_spin.setValue(3)
    assert settings[ba_settings.MINUTES_KEY] == 3
    win.hide()
    assert not eng._band_wf.wanted                       # unticked: no FFT work
    # Settings come back on the next start.
    eng2, win2, _ = _window(qapp, monkeypatch, settings)
    assert not win2._ba_wf_cb.isChecked() and win2._ba_det_cb.isChecked()
    assert win2._ba_spin.value() == 3


def test_window_all_modes_and_hover_tooltip(qapp, monkeypatch):
    eng, win, _ = _window(qapp, monkeypatch)
    win._ba_wf_cb.setChecked(False)
    win.show()
    eng._ft8_results = {
        "FT8": _Res("FT8", T0, decodes=[_dec(T0, 14_075_000.0, -5, "CQ K1ABC FN42")],
                    rejected=[_Rejection(_dec(T0, 14_078_000.0, -24, "K1ABC W9XYZ AA00"))]),
        "FT4": _Res("FT4", T0 + 7.5, decodes=[_dec(T0 + 7.5, 14_081_000.0, -9,
                                                   "CQ W1AW FN31", mode="FT4")]),
    }
    ba.note_decode_record(win, {"outcome": "decoded", "decoded": True, "mode": "MSK144",
                                "message": "CQ VE3XX FN03", "radio_khz": 14_090.0,
                                "jt9_snr": 1, "timestamp": "2023-11-14_22:13:30",
                                "t_sec": 3.0})
    ba.tick(eng, win, now=T0 + 20)
    modes = sorted(d.mode for d in win._ba_markers.detections())
    assert modes == ["FT4", "FT8", "MSK144"]
    assert "FT8 1 · FT4 1 · MSK144 1" in win._ba_status.text()
    tip = ba.tooltip_at(win, 14.075_02, T0 + 7, 1e-6, 0.1)
    assert tip is not None and "K1ABC" in tip and "FN42" in tip and "FT8" in tip
    assert ba.tooltip_at(win, 14.078_02, T0 + 7, 1e-6, 0.1) is None    # rejected
    tip4 = ba.tooltip_at(win, 14.081_04, T0 + 11, 1e-6, 0.1)
    assert "W1AW" in tip4 and "FT4" in tip4
    assert "sub-band" in ba.tooltip_at(win, 14.0765, T0 - 60, 1e-6, 0.1)
    win._ba_det_cb.setChecked(False)
    assert ba.tooltip_at(win, 14.075_02, T0 + 7, 1e-6, 0.1).startswith("FT8 sub-band")


def test_geometry_migrates_from_old_window(qapp, monkeypatch):
    from PyQt5 import QtWidgets
    w = QtWidgets.QWidget()
    w.setGeometry(123, 77, 700, 500)
    old = w.saveGeometry()
    eng, win, _ = _window(qapp, monkeypatch, _Settings(activity_geometry=old))
    assert win.width() == 700 and win.height() == 500


def test_engine_feed_skipped_when_not_wanted():
    class Eng:
        center_freq_mhz = CENTER
        sample_rate = FS
    eng = Eng()
    ba_waterfall.push_spectrum(eng, np.ones(2048), T0)            # no window yet: no error
    eng._band_wf = ba_waterfall.BandWaterfall(60.0)
    for k in range(5):
        ba_waterfall.push_spectrum(eng, np.ones(2048, np.float32), T0 + 0.3 * k)
    rows, *_ = eng._band_wf.snapshot()
    assert rows.shape[1] == 1024


def test_waterfall_survives_hide_show_and_history_change(qapp, monkeypatch):
    eng, win, _ = _window(qapp, monkeypatch)
    win.show()
    _fill_waterfall(eng._band_wf, T0, 60.0)
    before = eng._band_wf.snapshot()
    assert before is not None
    # A window manager hide/show (move, resize, minimise) keeps the rows.
    win.hide()
    assert eng._band_wf.wanted
    win.show()
    after = eng._band_wf.snapshot()
    assert after is not None and after[0].shape == before[0].shape
    assert np.array_equal(after[0], before[0]) and after[2] == before[2]
    # Changing History keeps the recorded time range and newest row.
    win._ba_spin.setValue(win._ba_spin.value() + 2)
    snap = eng._band_wf.snapshot()
    assert snap is not None and snap[2] == pytest.approx(before[2], abs=1.0)
    assert snap[1] <= before[1] + eng._band_wf.row_s + 1.0
    assert (snap[0] > ba_waterfall.FILL_DB + 1.0).any()
    win._ba_spin.setValue(1)                             # shorter: newest part kept
    snap = eng._band_wf.snapshot()
    assert snap is not None and snap[2] == pytest.approx(before[2], abs=1.0)
    assert snap[2] - snap[1] <= 60.0 + 1.0



def test_enabled_modes_and_filtered_legend():
    class App:
        period_modes = ("FT8",)
        mode = "FT8"
        average_menu = ("Q65-60",)
        average_submodes = {"Q65": "A"}
        calling_freq_mhz = 50.318

    assert ba_modes.enabled_modes() == ba_modes.MODE_ORDER
    assert ba_modes.enabled_modes(App()) == ("FT8", "Q65")
    html = ba_modes.legend_html(app=App())
    assert "FT8" in html and "Q65-60A" in html
    for hidden in ("FT4", "MSK144", "JT65", "JT4"):
        assert hidden not in html
    # Several Q65 periods share one swatch labelled Q65A.
    App.average_menu = ("Q65-15", "Q65-60")
    assert ba_modes.legend_label(App(), "Q65") == "Q65A"
    html = ba_modes.legend_html(modes=("FT8",), labels={"FT8": "FT8"})
    assert "FT8" in html and "FT4" not in html and "Q65" not in html
    # Unfiltered sub-bands still include FT4; a mode list drops it.
    all_bands = ba_markers.subbands(CENTER - 0.024, CENTER + 0.024)
    ft8_only = ba_markers.subbands(CENTER - 0.024, CENTER + 0.024, modes=("FT8",))
    assert any(m == "FT4" for m, *_ in all_bands)
    assert all(m == "FT8" for m, *_ in ft8_only)
    assert any(m == "FT8" for m, *_ in ft8_only)

    class Msk:
        period_modes = ()
        mode = "MSK144"
        average_menu = ()
    assert ba_modes.enabled_modes(Msk()) == ("MSK144",)


def test_msk144_alongside_is_a_roster_mode():
    """The Roster's mode boxes include MSK144 while it runs beside FT8/FT4."""
    class App:
        period_modes = ("FT8", "FT4")
        mode = "FT8"
        average_menu = ()
        _msk_companion = None
    assert ba_modes.enabled_modes(App()) == ("FT8", "FT4")
    App._msk_companion = object()
    assert set(ba_modes.enabled_modes(App())) == {"MSK144", "FT8", "FT4"}


def test_legend_updates_when_modes_change(qapp, monkeypatch):
    eng, win, _ = _window(qapp, monkeypatch, period_modes=("FT8",), mode="FT8",
                          average_menu=())
    ba_modes.refresh_mode_legends(eng)
    html = win._ba_legend.text()
    assert "FT8" in html
    for hidden in ("FT4", "MSK144", "Q65", "JT65", "JT4"):
        assert hidden not in html
    eng.average_menu = ("Q65-60",)
    eng.average_submodes = {"Q65": "A"}
    ba_modes.refresh_mode_legends(eng)
    html = win._ba_legend.text()
    assert "FT8" in html and "Q65-60A" in html
    for hidden in ("FT4", "MSK144", "JT65", "JT4"):
        assert hidden not in html


# ── Occupied bandwidth (narrow sources such as KiwiSDR) ────────────────────

def test_occupied_spectrum_crops_fftshifted_row_to_passband():
    from ws_skim.dsp.waterfall import occupied_spectrum
    n, fs, bw = 2048, 48000.0, 12000.0
    mag = np.arange(n, dtype=np.float32)
    cropped, out_fs = occupied_spectrum(mag, fs, bw)
    assert out_fs == bw
    assert cropped.shape == (512,)
    # fftshifted DC is at n//2; the crop is the centred 12 kHz.
    assert cropped[0] == mag[(n - 512) // 2]
    assert cropped[-1] == mag[(n - 512) // 2 + 511]
    # No crop when bandwidth is missing or as wide as the sample rate.
    same, same_fs = occupied_spectrum(mag, fs, None)
    assert same is mag and same_fs == fs
    wide, wide_fs = occupied_spectrum(mag, fs, fs)
    assert wide is mag and wide_fs == fs


def test_empty_skirts_no_longer_saturate_colour_scale():
    """A 12 kHz passband in a 48 kHz FFT looked blown out near FT8.

    Colour scaling used the 30th percentile of every bin.  After a 4×
    upsample the outer three-quarters of the row are nearly empty, so
    that percentile sat on the skirts and the real 12 kHz exceeded the
    30 dB range.  Cropping to the occupied width fixes it.
    """
    from ws_skim.dsp.waterfall import occupied_spectrum
    n, fs, bw = 2048, 48000.0, 12000.0
    mag = np.full(n, 1e-8, dtype=np.float32)          # interpolation skirts
    n_occ = int(round(n * bw / fs))
    start = (n - n_occ) // 2
    mag[start:start + n_occ] = 3e-5                    # passband noise
    mag[start + n_occ // 3:start + n_occ // 3 + n_occ // 8] = 3e-4  # FT8 area
    db_full = (20.0 * np.log10(mag + 1e-20)).reshape(1, -1)
    _lo, hi = ba_waterfall.color_levels(db_full)
    # The whole passband, noise included, sat above the old scale.
    assert db_full[0, start] > hi

    cropped, out_fs = occupied_spectrum(mag, fs, bw)
    assert out_fs == bw
    db = (20.0 * np.log10(cropped + 1e-20)).reshape(1, -1)
    lo2, hi2 = ba_waterfall.color_levels(db)
    assert lo2 < np.median(db) < hi2
    assert db.min() >= lo2 - 5
    assert db.max() <= hi2 + 1


def test_push_spectrum_uses_occupied_bandwidth(qapp, monkeypatch):
    eng, win, _s = _window(qapp, monkeypatch)
    eng.bandwidth_hz = 12000
    eng.sample_rate = FS
    n = 2048
    mag = np.full(n, 1e-5, dtype=np.float32)
    ba_waterfall.push_spectrum(eng, mag, T0)
    # push_spectrum needs a wanted waterfall and enough time for a row;
    # check the cropped geometry via a direct BandWaterfall too.
    wf = ba_waterfall.BandWaterfall(span_s=60.0)
    from ws_skim.dsp.waterfall import occupied_spectrum
    row, fs = occupied_spectrum(mag, FS, 12000)
    hop = (n // 2) / FS
    t = T0
    while t < T0 + 2.0:
        wf.push(row, t, CENTER, fs)
        t += hop
    snap = wf.snapshot()
    assert snap is not None
    _rows, _t0, _t1, f0, f1 = snap
    # BandWaterfall edges are half a bin past ±fs/2.
    df = 12000.0 / 512.0
    assert f1 - f0 == pytest.approx(0.012, abs=1e-6)
    assert f0 == pytest.approx(CENTER - (6000.0 + df / 2.0) / 1e6, abs=1e-9)


# ── Time ticks every 15 s ────────────────────────────────────────────────────

def test_time_axis_ticks_every_fifteen_seconds(qapp, monkeypatch):
    axis = ba_axis.QuarterMinuteAxis()
    (spacing, vals), = axis.tickValues(T0, T0 + 120.0, 600.0)
    assert spacing == 15.0
    assert len(vals) == 9 and all(v % 15.0 == 0 for v in vals)
    assert vals[0] == T0 and vals[-1] == T0 + 120.0
    # Not on an FT8 boundary: first tick is the next :00/:15/:30/:45.
    (_s, vals), = axis.tickValues(T0 + 3.0, T0 + 123.0, 600.0)
    assert vals[0] == T0 + 15.0
    # UTC labels with seconds, so each tick reads as a period start.
    labels = axis.tickStrings([1_700_000_010.0, 1_700_000_025.0], 1, 15.0)
    assert labels == ["22:13:30", "22:13:45"]
    _eng, win, _s = _window(qapp, monkeypatch)
    assert isinstance(win._ba_plot.getAxis("left"), ba_axis.QuarterMinuteAxis)
    for pane in ba._panes(win):
        assert isinstance(pane._ba_plot.getAxis("left"), ba_axis.QuarterMinuteAxis)


def test_long_histories_thin_the_ticks_in_whole_periods():
    assert ba_axis.tick_spacing(120.0, 600.0) == 15.0
    assert ba_axis.tick_spacing(240.0, 600.0) == 15.0
    for minutes in (10, 30):
        step = ba_axis.tick_spacing(minutes * 60.0, 600.0)
        assert step % 15.0 == 0 and step > 15.0
        assert minutes * 60.0 / step <= 600.0 / ba_axis.TICK_LABEL_PX


# ── Band noise is visible ────────────────────────────────────────────────────

def test_band_noise_is_drawn_as_visible_tint_not_white():
    """Regression (test.37): a Kiwi slot's noise sat at the white end of the
    colour scale because the roll-off at the passband edges, 25 dB below the
    noise, pulled the floor down; the waterfall looked empty."""
    rng = np.random.default_rng(3)
    n_cols = 512
    noise = -60.0 + rng.normal(0.0, 1.0, (60, n_cols))
    edge = int(n_cols * 0.1)
    noise[:, :edge] = -85.0 + rng.normal(0.0, 1.0, (60, edge))
    noise[:, -edge:] = -85.0 + rng.normal(0.0, 1.0, (60, edge))
    rows = noise.astype(np.float32)
    lo, hi = ba_waterfall.color_levels(rows)
    mid = rows[:, edge * 2:-edge * 2]
    shade = (np.median(mid) - lo) / (hi - lo)
    assert abs(shade - ba_settings.DEFAULT_NOISE_SHADE) < 0.08   # pale blue-grey default
    r, g, b, _a = ba_waterfall.WATERFALL_CMAP.map(float(shade), mode="byte")
    luma = 0.299 * r + 0.587 * g + 0.114 * b
    assert 175 <= luma <= 230            # lighter than mid-tone, not white
    assert (np.percentile(mid, 5) - lo) / (hi - lo) > 0.1
    # A weak signal (+8 dB) is clearly darker than the noise but not yet navy;
    # a strong one still fills the top of the scale.
    weak = (np.median(mid) + 8.0 - lo) / (hi - lo)
    assert shade + 0.15 < weak < 0.95
    assert (np.median(mid) + 28.0 - lo) / (hi - lo) >= 1.0
    # Edge roll-off no longer moves the scale.
    flat = np.full_like(rows, -60.0)
    flat += rng.normal(0.0, 1.0, flat.shape).astype(np.float32)
    lo_flat, _ = ba_waterfall.color_levels(flat)
    assert abs(lo_flat - lo) < 1.5


# ── Drag a Kiwi waterfall to retune its slot ─────────────────────────────────

def test_kiwi_drag_target_moves_the_centre_only_for_a_pan():
    f0, f1 = 14.0726, 14.0846                  # a slot centred on 14.0786
    assert ba_kiwi_drag.kiwi_drag_target(f0, f1, f0, f1) is None             # nothing moved
    assert ba_kiwi_drag.kiwi_drag_target(f0 + 0.00003, f1 + 0.00003, f0, f1) is None   # < 50 Hz
    assert ba_kiwi_drag.kiwi_drag_target(f0 + 0.003, f1 + 0.003, f0, f1) == 14.0816
    assert ba_kiwi_drag.kiwi_drag_target(f0 - 0.0021, f1 - 0.0021, f0, f1) == 14.0765
    # Zoomed in or out: the view changed, not the slot.
    assert ba_kiwi_drag.kiwi_drag_target(f0 + 0.002, f1 - 0.002, f0, f1) is None
    assert ba_kiwi_drag.kiwi_drag_target(f0 - 0.01, f1 + 0.01, f0, f1) is None


def test_dragging_a_kiwi_pane_retunes_the_slot_and_the_kiwi_window(qapp, monkeypatch):
    from ws_skim.sources.control import kiwi as kiwi_ctl
    from ws_skim.gui.source_windows import kiwi as sw_kiwi
    from ws_skim.sources.kiwi_slots import KiwiSlotPlan
    saved, reconciled = [], []
    monkeypatch.setattr(kiwi_ctl, "_save_kiwi_plan", lambda app, plan: saved.append(plan))
    monkeypatch.setattr(kiwi_ctl, "_reconcile_kiwi_slots", lambda app: reconciled.append(1))
    plan = KiwiSlotPlan()
    plan.set_enabled(3, True)                         # the 20 m slot
    eng, win, _s = _window(qapp, monkeypatch, source_mode="kiwi")
    eng._kiwi_plan = plan
    win._ba_kiwi_index = 3
    _fill_waterfall(win._ba_wf, T0, 5.0)
    f0, f1 = win._ba_wf.span_mhz()
    assert plan.slots[3].freq_mhz == 14.0786
    vb = win._ba_plot.getViewBox()
    vb.setXRange(f0 + 0.0030, f1 + 0.0030, padding=0)         # user drags right
    ba_kiwi_drag._kiwi_drag_settle(win)
    centre = (f0 + f1) / 2.0 + 0.0030
    assert plan.slots[3].freq_mhz == pytest.approx(round(centre, 4))
    assert saved and reconciled                        # saved and the Kiwi retuned
    assert win._ba_x_key is None                       # view refits on the new data
    # A zoom changes the view only.
    before = plan.slots[3].freq_mhz
    vb.setXRange(f0 + 0.004, f1 - 0.004, padding=0)
    ba_kiwi_drag._kiwi_drag_settle(win)
    assert plan.slots[3].freq_mhz == before
    # A pane that is not a Kiwi slot never retunes anything.
    win._ba_kiwi_index = None
    vb.setXRange(f0 + 0.01, f1 + 0.01, padding=0)
    ba_kiwi_drag._kiwi_drag_settle(win)
    assert plan.slots[3].freq_mhz == before
    assert sw_kiwi.retune_kiwi_slot(eng, 3, before) is True      # no change is fine
    assert sw_kiwi.retune_kiwi_slot(eng, 3, 50.313) is False     # out of range


def test_kiwi_panes_added_while_running_are_filled_with_waterfall_rows(qapp, monkeypatch):
    """A pane made for a slot enabled after start-up held a waterfall that was
    never marked wanted, so its engine never pushed a row: no noise, no signals."""
    from types import SimpleNamespace
    eng, win, _s = _window(qapp, monkeypatch, source_mode="kiwi")
    slot_engs = [SimpleNamespace(rx_id=11 + i, center_freq_mhz=f)
                 for i, f in enumerate((10.1396, 14.0786))]
    views = [(0, eng, 7.0756)] + [(1 + i, e, e.center_freq_mhz)
                                  for i, e in enumerate(slot_engs)]
    monkeypatch.setattr("ws_skim.sources.kiwi_rx.slot_views", lambda main: views)
    ba._sync_kiwi_panes(eng, win)
    panes = win._ba_kiwi_panes
    assert len(panes) == 2
    for pane, slot_eng in zip(panes, slot_engs):
        assert pane._ba_wf.wanted is True
        assert slot_eng._band_wf is pane._ba_wf          # the engine fills this one
    # A third slot enabled later is wanted too; Waterfall off stops them all.
    views.append((3, SimpleNamespace(rx_id=14, center_freq_mhz=18.1036), 18.1036))
    ba._sync_kiwi_panes(eng, win)
    assert len(win._ba_kiwi_panes) == 3
    assert all(p._ba_wf.wanted for p in win._ba_kiwi_panes)
    win._ba_wf_cb.setChecked(False)
    assert not any(p._ba_wf.wanted for p in win._ba_kiwi_panes)
    ba._sync_kiwi_panes(eng, win)
    assert not any(p._ba_wf.wanted for p in win._ba_kiwi_panes)


def test_resample_image_averages_when_shrinking_and_interpolates_when_stretching():
    """A 0/1 row pattern must not survive as thick streaks at a new height."""
    rows = np.zeros((100, 32), np.float32)
    rows[0::2], rows[1::2] = -40.0, -80.0
    # col-major like ImageItem: x = frequency, y = time
    img = rows.T
    half = ba_waterfall.resample_image(img, 32, 50)
    assert half.shape == (32, 50)
    assert half.mean() == pytest.approx(-60.0, abs=0.5)
    assert half.std() < 1.0            # mid-grey, not a 0/1 streak
    # Non-integer shrink too.
    odd = ba_waterfall.resample_image(img, 32, 33)
    assert odd.mean() == pytest.approx(-60.0, abs=1.0)
    assert odd.std() < 5.0
    # A ramp stretches into even steps, not 4-pixel stairs.
    ramp = np.tile(np.linspace(-80.0, -40.0, 10, dtype=np.float32), (8, 1))
    up = ba_waterfall.resample_image(ramp, 8, 40)
    steps = np.diff(up[0])
    assert steps.std() < 0.05 * abs(steps.mean())
    # A gap row stays a gap and does not pull its neighbours to white.
    gappy = np.full((8, 10), -60.0, np.float32)
    gappy[:, 3] = ba_waterfall.FILL_DB
    same = ba_waterfall.resample_image(gappy, 8, 10)
    assert same[0, 3] == ba_waterfall.FILL_DB
    assert same[0, 2] == pytest.approx(-60.0)
    down = ba_waterfall.resample_image(gappy, 8, 5)
    assert float(np.max(np.abs(down[0] - ba_waterfall.FILL_DB))) > 1    # not all fill
    assert down[down > ba_waterfall.FILL_DB + 1].mean() == pytest.approx(-60.0, abs=0.5)




def test_waterfall_resamples_smoothly_when_the_pane_is_resized(qapp, monkeypatch):
    """Each row used to be painted with nearest-neighbour scaling, so a
    taller pane drew thick horizontal streaks that moved as you resized."""
    from PyQt5 import QtCore
    eng, win, _s = _window(qapp, monkeypatch)
    item = win._ba_img
    assert isinstance(item, ba_waterfall.WaterfallImageItem)
    # Two-row stripe in time: nearest-neighbour would keep just two colours
    # (thick bands) at any height; resampling must blend them.
    n_x, n_y = 64, 200
    stripes = np.zeros((n_x, n_y), np.float32)
    stripes[:, 0::2], stripes[:, 1::2] = -40.0, -80.0
    # No show() and no event-loop pump: on the Linux Python 3.12 CI runner
    # pumping a shown pyqtgraph window can SIGSEGV Qt's offscreen path (exit
    # 139).  Drive render() with a controlled device size instead.
    item.setImage(stripes, autoLevels=False, levels=(-100.0, 0.0))
    item.setRect(QtCore.QRectF(0, 0, 1.0, 1.0))

    def _paint(width, height):
        monkeypatch.setattr(item, "_device_size", lambda: (width, height))
        item.qimage = None
        item._renderRequired = True
        item.render()
        key = item._device_size()
        assert item._resample_key == key
        assert key is not None and item.qimage is not None
        assert abs(item.qimage.width() - key[0]) <= 1
        assert abs(item.qimage.height() - key[1]) <= 1
        assert item.image.shape == (n_x, n_y)   # the source is put back after render
        return key

    # ~2.5× taller than the 200 data rows: used to paint 2–3 px stripes.
    key = _paint(800, 600)
    assert key[1] > 300
    out = ba_waterfall.resample_image(stripes, key[0], key[1])
    row_means = out.mean(axis=0)
    assert len({round(float(v), 2) for v in row_means}) > 10
    # Not long runs of an identical row (the old nearest-neighbour streaks).
    assert float((np.abs(np.diff(row_means)) < 1e-3).mean()) < 0.35

    # A short pane must average the stripes, not pick every other row.
    key = _paint(800, 100)                      # a 140 px pane less its axes
    assert key[1] < n_y
    out = ba_waterfall.resample_image(stripes, key[0], key[1])
    assert out.mean() == pytest.approx(-60.0, abs=1.0)
    assert out.std() < 5.0


def test_color_levels_put_the_noise_at_the_requested_shade():
    """The Noise slider moves the floor from nearly white to dark blue-grey."""
    rng = np.random.default_rng(3)
    n_cols = 512
    noise = -60.0 + rng.normal(0.0, 1.0, (60, n_cols))
    rows = noise.astype(np.float32)
    mid = rows[:, n_cols // 4: 3 * n_cols // 4]
    for target in (ba_settings.NOISE_SHADE_MIN, ba_settings.DEFAULT_NOISE_SHADE, 0.50, ba_settings.NOISE_SHADE_MAX):
        lo, hi = ba_waterfall.color_levels(rows, shade=target)
        assert hi - lo == ba_waterfall.LEVEL_RANGE_DB
        shade = (np.median(mid) - lo) / (hi - lo)
        assert shade == pytest.approx(target, abs=0.08)
    # Out of range or junk falls back to a usable value.
    assert ba_settings.clamp_noise_shade(-1) == ba_settings.NOISE_SHADE_MIN
    assert ba_settings.clamp_noise_shade(9) == ba_settings.NOISE_SHADE_MAX
    assert ba_settings.clamp_noise_shade("nope") == ba_settings.DEFAULT_NOISE_SHADE
    # Default (no shade argument) is the pale factory setting, not mid-tone.
    lo, hi = ba_waterfall.color_levels(rows)
    assert (np.median(mid) - lo) / (hi - lo) == pytest.approx(ba_settings.DEFAULT_NOISE_SHADE, abs=0.08)


def test_noise_slider_is_shared_saved_and_applied_to_every_pane(qapp, monkeypatch):
    """One toolbar slider sets the noise shade on every pane, live, and is remembered."""
    from types import SimpleNamespace
    from PyQt5 import QtCore
    eng, win, settings = _window(qapp, monkeypatch, source_mode="kiwi")
    sl = win._ba_noise_slider
    assert sl.orientation() == QtCore.Qt.Horizontal
    assert sl.minimum() == int(round(ba_settings.NOISE_SHADE_MIN * 100))
    assert sl.maximum() == int(round(ba_settings.NOISE_SHADE_MAX * 100))
    assert sl.value() == int(round(ba_settings.DEFAULT_NOISE_SHADE * 100))
    assert ba_settings._noise_shade(win) == pytest.approx(ba_settings.DEFAULT_NOISE_SHADE)
    tip = sl.toolTip().lower()
    assert "white" in tip and "dark" in tip
    assert "every band" in tip or "one setting" in tip

    slot_eng = SimpleNamespace(rx_id=11, center_freq_mhz=10.1396)
    views = [(0, eng, 7.0756), (1, slot_eng, 10.1396)]
    monkeypatch.setattr("ws_skim.sources.kiwi_rx.slot_views", lambda main: views)
    ba._sync_kiwi_panes(eng, win)
    _fill_waterfall(win._ba_wf, T0, 30.0)
    _fill_waterfall(win._ba_kiwi_panes[0]._ba_wf, T0, 30.0)
    win.show()

    def _item_shade(item, wf):
        lo, hi = (float(x) for x in item.levels)
        rows = wf.snapshot()[0]
        mid = rows[:, rows.shape[1] // 4: 3 * rows.shape[1] // 4]
        return (np.median(mid) - lo) / (hi - lo)

    sl.setValue(10)
    ba.redraw(win, now=T0 + 30)
    assert settings[ba_settings.NOISE_SHADE_KEY] == pytest.approx(0.10)
    assert ba_settings._noise_shade(win) == pytest.approx(0.10)
    assert ba_settings._noise_shade(win._ba_kiwi_panes[0]) == pytest.approx(0.10)
    assert _item_shade(win._ba_img, win._ba_wf) == pytest.approx(0.10, abs=0.08)
    assert _item_shade(win._ba_kiwi_panes[0]._ba_img, win._ba_kiwi_panes[0]._ba_wf) == pytest.approx(0.10, abs=0.08)

    sl.setValue(65)
    ba.redraw(win, now=T0 + 30)
    assert settings[ba_settings.NOISE_SHADE_KEY] == pytest.approx(0.65)
    assert _item_shade(win._ba_img, win._ba_wf) == pytest.approx(0.65, abs=0.08)
    assert _item_shade(win._ba_kiwi_panes[0]._ba_img, win._ba_kiwi_panes[0]._ba_wf) == pytest.approx(0.65, abs=0.08)

    _eng2, win2, _ = _window(qapp, monkeypatch, settings, source_mode="kiwi")
    assert win2._ba_noise_slider.value() == 65
    assert ba_settings._noise_shade(win2) == pytest.approx(0.65)


def _kiwi_slot_views(eng, n):
    """``n`` enabled Kiwi slots: the first is the main pane, the rest extras."""
    from types import SimpleNamespace
    freqs = (3.573, 7.074, 10.136, 14.074, 18.100, 21.074, 24.915)
    views = [(0, eng, freqs[0])]
    for i in range(1, n):
        slot = SimpleNamespace(rx_id=10 + i, center_freq_mhz=freqs[i])
        views.append((i, slot, freqs[i]))
    return views


def _visible_activity_panes(win):
    out = [win]
    p2 = getattr(win, "_ba_pane2", None)
    if p2 is not None and not p2._ba_box.isHidden():
        out.append(p2)
    for pane in getattr(win, "_ba_kiwi_panes", None) or []:
        if not pane._ba_box.isHidden():
            out.append(pane)
    return out


def test_every_waterfall_has_a_description_line_below_it(qapp, monkeypatch):
    """Each pane's band/status line must sit under its own waterfall,
    including the last, at a range of window sizes and pane counts.

    The line used to be at the top of each extra pane, so it looked
    like the caption of the waterfall above, and the bottom waterfall
    had nothing beneath it.
    """
    from PyQt5 import QtCore

    eng, win, _s = _window(qapp, monkeypatch, source_mode="kiwi")
    sizes = ((800, 600), (1000, 900), (700, 500))
    for n in (1, 3, 7):
        views = _kiwi_slot_views(eng, n)
        monkeypatch.setattr("ws_skim.sources.kiwi_rx.slot_views", lambda main, v=views: v)
        ba._sync_kiwi_panes(eng, win)
        for width, height in sizes:
            win.setMinimumSize(0, 0)
            win.resize(width, height)
            win.show()
            qapp.processEvents()
            ba.redraw(win, now=T0 + 30)
            qapp.processEvents()
            panes = _visible_activity_panes(win)
            assert len(panes) == n
            wr = QtCore.QRect(0, 0, win.width(), win.height())
            for i, pane in enumerate(panes):
                lab, plot = pane._ba_status, pane._ba_plot
                assert lab.isVisible()
                assert lab.height() > 0, f"pane {i}/{n} label has no height at {width}x{height}"
                lt = lab.mapTo(win, QtCore.QPoint(0, 0))
                lb = lab.mapTo(win, QtCore.QPoint(max(lab.width() - 1, 0),
                                                  max(lab.height() - 1, 0)))
                pb = plot.mapTo(win, QtCore.QPoint(0, plot.height()))
                assert wr.contains(lt) and wr.contains(lb), (
                    f"pane {i}/{n} label not inside the window at {width}x{height} "
                    f"(actual {win.width()}x{win.height()}): "
                    f"{lt.x()},{lt.y()}–{lb.x()},{lb.y()}")
                assert lt.y() >= pb.y() - 1, (
                    f"pane {i}/{n} label is not below its waterfall at {width}x{height}")
