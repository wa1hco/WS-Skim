# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# Licensed under GPL-3.0-or-later.
"""MSK144 alongside FT8/FT4 from one 96 kHz receiver (msk_subband, msk_alongside)."""
from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from ws_skim.sources import flex_pan, rates
from ws_skim.decode import msk_alongside
from ws_skim.dsp import msk_subband

FS = 96_000
FIXTURE = Path(__file__).parent / "fixtures" / "parity_strong10.wav"


def _tone(f_hz, n, fs=FS, phase=0.0):
    t = np.arange(n) / fs
    return np.exp(1j * (2 * np.pi * f_hz * t + phase)).astype(np.complex64)


def _peak_hz(y, fs):
    w = np.hanning(len(y))
    spec = np.abs(np.fft.fft(y * w))
    f = np.fft.fftfreq(len(y), 1 / fs)
    return float(f[int(np.argmax(spec))]), spec


# ── shift + decimate ──────────────────────────────────────────────────────

def test_filter_meets_spec():
    from scipy.signal import freqz
    w, h = freqz(msk_subband.design_slice_filter(), worN=16384, fs=FS)
    a = 20 * np.log10(np.abs(h) + 1e-15)
    pb = a[w <= msk_subband.PASSBAND_HZ]
    assert pb.max() - pb.min() < 0.01
    assert a[w >= msk_subband.STOPBAND_HZ].max() < -90


def test_tone_lands_at_offset_from_slice_centre():
    shift = -20_700.0                      # 6 m: MSK144 20.7 kHz below the pan centre
    x = _tone(shift + 5_000.0, FS)         # 5 kHz above the slice centre
    dec = msk_subband.SliceDecimator(shift_hz=shift)
    y = dec.process(x)
    assert len(y) == FS // 2
    f, _ = _peak_hz(y[200:], msk_subband.OUT_RATE)
    assert f == pytest.approx(5_000.0, abs=3.0)
    assert np.abs(y[200:]).mean() == pytest.approx(1.0, abs=0.01)


def test_out_of_slice_signal_is_rejected():
    shift = -20_700.0
    # FT8 at +33.8 kHz from the pan centre = +54.5 kHz from the slice centre
    # (would alias to +6.5 kHz without the filter); and one just past the
    # stopband edge.
    for off in (54_500.0, 27_000.0, -30_000.0):
        x = _tone(shift + off, FS)
        y = msk_subband.SliceDecimator(shift_hz=shift).process(x)
        assert 20 * np.log10(np.abs(y[200:]).max() + 1e-12) < -85, off


def test_block_boundaries_are_invisible():
    rng = np.random.default_rng(3)
    x = (rng.standard_normal((40_001, 2)) + 1j * rng.standard_normal((40_001, 2))
         ).astype(np.complex64)
    whole = msk_subband.SliceDecimator(shift_hz=12_345.0).process(x)
    dec = msk_subband.SliceDecimator(shift_hz=12_345.0)
    parts, i = [], 0
    for n in (1, 7, 4096, 333, 8191, 2, 10_000, 17_371):
        parts.append(dec.process(x[i:i + n]))
        i += n
    parts.append(dec.process(x[i:]))
    chunked = np.concatenate(parts)
    assert chunked.shape == whole.shape == (20_001, 2)
    assert np.allclose(chunked, whole, atol=1e-5)
    assert dec.delay_s == pytest.approx(47 / FS)


# ── rate rule ─────────────────────────────────────────────────────────────

def _eng(mode="FT8", pm=("FT8",), src="radio", own=True, along=True,
         calling=50.313, rate=FS):
    return SimpleNamespace(mode=mode, period_modes=pm, source_mode=src,
                           _flex_own_pan=own, _msk144_alongside=along,
                           calling_freq_mhz=calling, sample_rate=rate)


def test_rates_wide_with_ft8_and_msk144_alongside_is_96k():
    assert rates.wanted_rate(_eng()) == rates.WIDE_RATE
    assert rates.wanted_rate(_eng(src="sdrconnect", own=False)) == rates.WIDE_RATE
    # Not wide: 48 kHz as before.
    assert rates.wanted_rate(_eng(own=False)) == rates.BASE_RATE
    assert rates.wanted_rate(_eng(src="usrp")) == rates.BASE_RATE
    # MSK144 on its own: 48 kHz as before.
    assert rates.wanted_rate(_eng(mode="MSK144", pm=(), calling=50.260)) == rates.BASE_RATE


# ── layout ────────────────────────────────────────────────────────────────

def test_6m_layout_holds_msk144_ft8_and_ft4():
    c = msk_alongside.fit_center_mhz(50.260, [50.313, 50.318], FS)
    half = msk_alongside.usable_half_khz(FS) / 1000.0
    assert c - half <= 50.260 - 0.022 and 50.318 + 0.0032 <= c + half
    assert 50.2780 <= c <= 50.2810              # DC out at the MSK144 slice edge
    p = msk_alongside.plan(_eng(pm=("FT8", "FT4")))
    assert p.active and p.msk_mhz == pytest.approx(50.260) and p.center_mhz == c


def test_2m_layout_and_48k_does_not_fit():
    c = msk_alongside.fit_center_mhz(144.150, [144.174, 144.170], FS)
    assert c is not None
    half = msk_alongside.usable_half_khz(FS) / 1000.0
    assert c - half <= 144.128 and 144.1772 <= c + half
    assert msk_alongside.fit_center_mhz(50.260, [50.313], 48_000) is None


def test_plan_notes_are_plain_text():
    p = msk_alongside.plan(_eng(rate=48_000))
    assert not p.active and "96 kHz receiver" in p.note
    assert not msk_alongside.plan(_eng(calling=14.074)).active
    assert "6 m and 2 m" in msk_alongside.plan(_eng(calling=14.074)).note
    assert msk_alongside.plan(_eng(along=False)) == msk_alongside.Plan(False)
    assert not msk_alongside.plan(_eng(mode="MSK144", pm=(), calling=50.260)).active


def test_flex_centre_uses_layout_and_the_stream_rate():
    e = _eng(pm=("FT8", "FT4"))
    c = flex_pan.wanted_center_mhz(e, FS)
    assert c == msk_alongside.fit_center_mhz(50.260, [50.313, 50.318], FS)
    # The radio granted only 48 kHz: FT8/FT4 layout, not the 96 kHz one.
    rc = SimpleNamespace(owned=SimpleNamespace(rate=48_000))
    assert flex_pan.stream_rate(rc, FS) == 48_000
    assert flex_pan.wanted_center_mhz(e, flex_pan.stream_rate(rc, FS)) != c
    assert flex_pan.stream_rate(SimpleNamespace(owned=None), FS) == FS
    # Off: the old FT8/FT4 centre.
    e2 = _eng(pm=("FT8", "FT4"), along=False)
    assert flex_pan.wanted_center_mhz(e2, FS) != c


# ── end to end: MSK144 pings at 6 m in a 96 kHz stream with FT8 ──────────

def test_msk144_decodes_from_96k_stream_with_true_rf(tmp_path, monkeypatch):
    from scipy.signal import resample_poly
    from ws_skim.engine import Engine
    from ws_skim.sources.control.wav import _load_wav_complex
    monkeypatch.setenv("WS_SKIM_OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("MAP144_OUTPUT_DIR", str(tmp_path))
    x48, _ = _load_wav_complex(str(FIXTURE), 48_000)
    x48 = np.asarray(x48, dtype=np.complex64).ravel()[: 10 * 48_000]
    center = msk_alongside.fit_center_mhz(50.260, [50.313], FS)
    x96 = resample_poly(x48, 2, 1).astype(np.complex64)
    n = len(x96)
    x96 = x96 * _tone((50.260 - center) * 1e6, n)                 # MSK144 at 50.260
    x96 = x96 + 0.05 * _tone((50.3145 - center) * 1e6, n)          # FT8 at 50.3145

    e = Engine(center_freq_mhz=center, calling_freq_mhz=50.313, sample_rate=FS)
    e.source_mode = "radio"
    e.set_blanker("Bypass")
    e.set_mode("FT8")
    e._msk144_alongside = True
    e._msk_alongside_threaded = False
    e._analysis_no_decode = False
    wall0 = 1_780_000_000.0
    try:
        for s in range(0, n, 8192):
            e._chunk_rx_wall = wall0 + s / FS
            e.process_iq_data(x96[s:s + 8192], 0, 0)
        comp = e._msk_companion
        assert comp is not None and not comp.out_of_band
        assert comp.engine.sample_rate == 48_000
        assert comp.engine.center_freq_mhz == pytest.approx(50.260)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and any(
                t.is_alive() for t in comp.engine._jt9_threads):
            time.sleep(0.2)
        got = []
        msk_alongside.drain_decodes(e, lambda rec, mhz: got.append((rec, mhz)))
        dec = [(r, m) for r, m in got if r.get("decoded")]
        assert dec, "no MSK144 decode from the 96 kHz stream"
        for rec, mhz in dec:
            assert mhz == pytest.approx(50.260)
            msg = rec["message"]                       # A[P/N]ff...: offset in kHz
            khz = int(msg[2:4]) * (-1 if msg[1] == "N" else 1)
            assert rec["radio_khz"] == pytest.approx(50_260 + khz, abs=0.2), msg
        assert "MSK144" in msk_alongside.rate_text(e)
    finally:
        e.stop_background_workers(timeout_s=10)
    assert getattr(e, "_msk_companion", None) is None


def test_sdrconnect_output_centre_moves_for_the_layout_and_band_change_resets_it():
    from ws_skim.sources.sdrconnect_source import SDRconnectSource
    src = SDRconnectSource(calling_freq_mhz=50.313, control_tuning=False)
    src.device_rate = 2_000_000.0
    src.device_center_hz = 50_800_000.0
    src.set_center(50.2807)
    src._update_offset()
    assert src.center_freq_mhz == pytest.approx(50.2807)
    assert src.offset_hz == pytest.approx(50_280_700 - 50_800_000)
    src.retune(50.313)
    assert src.center_freq_mhz == pytest.approx(50.313)
    src._update_offset()
    assert src.offset_hz == pytest.approx(50_313_000 - 50_800_000)


# ── start-up drops, batching, detections visible ──────────────────────────

def _stub_main():
    return SimpleNamespace(source_mode="radio", _msk144_blanker="Bypass")


def _wide_noise(n, seed=0):
    rng = np.random.default_rng(seed)
    return ((rng.standard_normal(n) + 1j * rng.standard_normal(n)) * 0.01).astype(np.complex64)


def test_a_two_second_stall_at_96k_with_200_sample_blocks_drops_nothing():
    import threading
    comp = msk_alongside.MskCompanion(_stub_main(), 50.260, threaded=True)
    gate, seen = threading.Event(), []
    comp.feed = lambda s, w, c, r: (gate.wait(10), seen.append(len(s)))   # stalled drain
    msk_alongside._WARMED = True                                          # no warm-up here
    comp.start()
    try:
        blk = _wide_noise(200)
        for i in range(960):                                  # 2 s of 200-sample blocks
            comp.submit(blk, 1e9 + i * 200 / FS, 50.2807, FS)
        assert comp.dropped == 0
        assert comp.queued_seconds() > 1.9
        gate.set()
        deadline = time.monotonic() + 10
        while len(seen) < 960 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert len(seen) == 960 and comp.dropped == 0
    finally:
        gate.set()
        comp.stop()


def test_queue_is_bounded_in_seconds_and_drops_the_oldest():
    comp = msk_alongside.MskCompanion(_stub_main(), 50.260, threaded=True)   # not started
    blk = _wide_noise(FS)                                     # 1 s blocks
    n = int(msk_alongside.QUEUE_SECONDS) + 5
    for i in range(n):
        comp.submit(blk, float(i), 50.2807, FS)
    assert comp.dropped == 5
    assert comp.queued_seconds() == pytest.approx(msk_alongside.QUEUE_SECONDS)


def test_warm_up_is_idempotent_and_launches_nothing():
    msk_alongside._WARMED = False
    first = msk_alongside.warm_up()
    assert first >= 0.0 and msk_alongside._WARMED
    assert msk_alongside.warm_up() == 0.0


def test_batched_slice_gives_the_same_detections_as_small_batches(tmp_path, monkeypatch):
    from scipy.signal import resample_poly
    from ws_skim.sources.control.wav import _load_wav_complex
    monkeypatch.setenv("WS_SKIM_OUTPUT_DIR", str(tmp_path))
    monkeypatch.setenv("MAP144_OUTPUT_DIR", str(tmp_path))
    x48, _ = _load_wav_complex(str(FIXTURE), 48_000)
    x48 = np.asarray(x48, dtype=np.complex64).ravel()[: 10 * 48_000]
    x96 = resample_poly(x48, 2, 1).astype(np.complex64)
    center = msk_alongside.fit_center_mhz(50.260, [50.313], FS)
    x96 = x96 * _tone((50.260 - center) * 1e6, len(x96))

    def run(batch):
        monkeypatch.setattr(msk_alongside, "BATCH_OUT", batch)
        comp = msk_alongside.MskCompanion(_stub_main(), 50.260, threaded=False)
        comp.engine._analysis_no_decode = True           # count detections, no jt9
        for s in range(0, len(x96), 1024):
            comp.feed(x96[s:s + 1024], 1_780_000_000.0 + s / FS, center, FS)
        comp.poll_markers()
        return sorted((round(m["t"], 3), round(m["freq_khz"], 3))
                      for m in comp.marker_log.values())

    small = run(1200)
    big = run(4800)
    assert small, "the fixture pings were not detected"
    assert len(big) == len(small)
    # Same detections at the same frequencies; a detection is stamped when its
    # batch is processed, so the time moves by at most one batch (0.1 s) + a hop.
    assert np.allclose(sorted(f for _t, f in big), sorted(f for _t, f in small), atol=0.15)
    assert np.allclose(sorted(t for t, _f in big), sorted(t for t, _f in small), atol=0.2)


def test_channelizer_output_does_not_depend_on_batch_size():
    from ws_skim.dsp import channelizer as ch
    taps = ch.design_channelizer_filter(48_000)
    x = _wide_noise(48_000, seed=2)

    def run(n):
        st = ch.make_channelizer_state(ch.N_CHANNELS, taps, 48_000)
        return np.concatenate([ch.apply_channelizer(x[i:i + n], st, lp_taps=taps)
                               for i in range(0, len(x), n)], axis=1)
    a, b = run(1200), run(4800)
    assert a.shape == b.shape
    assert float(np.max(np.abs(a - b))) < 1e-3 * float(np.max(np.abs(a)))   # float32 only


def test_summary_line_counts_detections_and_results(caplog):
    import logging
    comp = msk_alongside.MskCompanion(_stub_main(), 50.260, threaded=False)
    comp.engine._jt9_markers.extend(
        {"id": i, "t": 1.0 + i, "freq_khz": -5.0, "boundary": 7, "outcome": "launched",
         "decoded": False} for i in range(3))
    comp.poll_markers()
    comp.note_result({"marker_id": 0, "outcome": "decoded", "decoded": True})
    comp.note_result({"marker_id": 1, "outcome": "no_decode"})
    assert (comp.detections, comp.decodes, comp.no_decodes) == (3, 1, 1)
    line = comp.stats_line(60.0, (0, 0, 0, 0))
    assert line.startswith("[msk144] last 60 s: 3 detections, 3 jt9 launches, 1 decoded, 1 no decode (1 pending)")
    comp._stats_t -= 100
    with caplog.at_level(logging.INFO, logger=msk_alongside.log.name):
        comp._tick()
    assert any("[msk144]" in r.getMessage() for r in caplog.records)
    main = SimpleNamespace(_msk_companion=comp)
    assert "3 detections/min" in msk_alongside.rate_text(main)


def test_fast_graph_marks_use_shape_and_true_rf(qapp_offscreen):
    from ws_skim.gui import fast_graph_marks as fgm
    ms = [{"id": 1, "t": 2.0, "freq_khz": -10.0, "outcome": "decoded", "decoded": True},
          {"id": 2, "t": 3.0, "freq_khz": 4.0, "outcome": "no_decode"},
          {"id": 3, "t": 4.0, "freq_khz": 0.0, "outcome": "launched"}]
    dec, nod, run = fgm.split_by_state(ms)
    assert [m["id"] for m in dec] == [1] and [m["id"] for m in nod] == [2] \
        and [m["id"] for m in run] == [3]
    x, y = fgm.marker_xy(ms, 50.260)
    assert list(x) == [2.0, 3.0, 4.0]
    assert y == pytest.approx([50.250, 50.264, 50.260])


@pytest.fixture
def qapp_offscreen():
    import os
    import sys
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt5 import QtWidgets
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)


def test_fast_graph_overlay_draws_markers_and_slice_without_showing(qapp_offscreen):
    """Overlay on two plain plots: no show(), no event pump (Qt offscreen can SIGSEGV)."""
    import pyqtgraph as pg
    from ws_skim.gui import fast_graph_marks as fgm
    eng = SimpleNamespace(realtime_plot=pg.PlotWidget(), spectrogram_plot=pg.PlotWidget())
    comp = msk_alongside.MskCompanion(_stub_main(), 50.260, threaded=False)
    comp.engine._ch_snr_boundary = 9
    comp.marker_log = {
        1: {"id": 1, "t": 2.0, "freq_khz": -10.0, "boundary": 9, "outcome": "decoded",
            "decoded": True},
        2: {"id": 2, "t": 3.0, "freq_khz": 4.0, "boundary": 9, "outcome": "no_decode"},
        3: {"id": 3, "t": 5.0, "freq_khz": 1.0, "boundary": 8, "outcome": "launched"},
    }
    eng._msk_companion = comp
    fgm.update(eng, 50.2327, 50.3287)
    marks = eng._fg_marks
    assert len(marks.cur.decoded.data) == 1 and len(marks.cur.nodec.data) == 1
    assert len(marks.cur.running.data) == 0
    assert len(marks.prev.running.data) == 1                 # previous 15 s pane
    assert marks.cur.decoded.data["y"][0] == pytest.approx(50.250)
    half = msk_subband.SLICE_HALF_KHZ / 1000.0
    assert marks.cur.lo.value() == pytest.approx(50.260 - half)
    assert marks.cur.hi.value() == pytest.approx(50.260 + half)
    eng._msk_companion = None
    fgm.update(eng, 50.2327, 50.3287)                        # no companion: overlay hidden
    assert not marks.cur.decoded.isVisible()


# ── clicking a detection opens the existing Analysis Window ───────────────

def _comp_with_markers():
    comp = msk_alongside.MskCompanion(_stub_main(), 50.260, threaded=False)
    comp.engine._ch_snr_boundary = 9
    comp.marker_log = {
        1: {"id": 1, "t": 2.0, "freq_khz": -10.0, "boundary": 9, "outcome": "decoded",
            "decoded": True, "wav_path": "/nonexistent/ping.wav"},
        2: {"id": 2, "t": 3.0, "freq_khz": 4.0, "boundary": 9, "outcome": "no_decode"},
        3: {"id": 3, "t": 5.0, "freq_khz": 1.0, "boundary": 8, "outcome": "launched"},
    }
    return comp


def test_click_picks_the_marker_under_the_pointer_in_the_right_pane(qapp_offscreen):
    import pyqtgraph as pg
    from ws_skim.gui import fast_graph_marks as fgm
    comp = _comp_with_markers()
    plot = pg.PlotWidget()
    plot.setXRange(0, 15.5, padding=0)
    plot.setYRange(50.2327, 50.3287, padding=0)
    px_x, px_y = plot.getViewBox().viewPixelSize()
    # a few pixels off the decoded marker (t=2 s, 50.250 MHz), current pane
    hit = fgm.marker_near(comp, plot, "current", 2.0 + 3 * px_x, 50.250 - 3 * px_y)
    assert hit is not None and hit["id"] == 1
    # the same spot in the previous pane is empty; marker 3 lives there
    assert fgm.marker_near(comp, plot, "previous", 2.0, 50.250) is None
    assert fgm.marker_near(comp, plot, "previous", 5.0, 50.261)["id"] == 3
    # far from everything
    assert fgm.marker_near(comp, plot, "current", 10.0, 50.30) is None


def test_open_detection_uses_saved_ping_else_the_iq_around_it(tmp_path, monkeypatch,
                                                              qapp_offscreen):
    import time
    from ws_skim.sources import capture
    from ws_skim.gui import fast_graph_marks as fgm
    from ws_skim.gui import captures as ui_captures
    opened = []
    monkeypatch.setattr(ui_captures, "_open_analysis_window", lambda eng, p: opened.append(str(p)))
    monkeypatch.setattr(capture, "default_captures_dir", lambda: tmp_path)
    comp = _comp_with_markers()
    eng = SimpleNamespace(statusBar=lambda: SimpleNamespace(showMessage=lambda *a: None),
                          nb_factor=6.0)
    # a decoded ping whose burst WAV exists opens that file
    wav = tmp_path / "ping.wav"
    wav.write_bytes(b"x")
    comp.marker_log[1]["wav_path"] = str(wav)
    fgm.open_detection(eng, comp, comp.marker_log[1])
    assert opened == [str(wav)]
    # no saved ping: 15 s of the MSK144 engine's ring is saved and opened
    e = comp.engine
    e._iq_ring[:] = (1 + 1j)
    e._iq_abs_sample = len(e._iq_ring)
    e._iq_ring_pos = 0
    e.history_secs = 15
    comp.marker_log[2]["boundary"] = int(time.time() / 15)
    comp.marker_log[2]["t"] = time.time() % 15 - 4.0
    fgm.open_detection(eng, comp, comp.marker_log[2])
    assert len(opened) == 2 and opened[1].startswith(str(tmp_path))
    assert opened[1].endswith(".wav") and (tmp_path / opened[1]).exists()


def test_detection_windows_read_the_msk144_engine_while_it_runs_alongside():
    main = _stub_main()
    assert msk_alongside.detect_source(main) is main
    comp = msk_alongside.MskCompanion(main, 50.260, threaded=False)
    main._msk_companion = comp
    assert msk_alongside.detect_source(main) is comp.engine
    # its sync surface follows the main window's Sync Detection window
    main._sync_detect_win = SimpleNamespace(isVisible=lambda: True)
    assert comp.engine._sync_detect_win.isVisible()
    main._sync_detect_win = SimpleNamespace(isVisible=lambda: False)
    assert not comp.engine._sync_detect_win.isVisible()


def test_a_decoded_result_keeps_the_saved_ping_path_on_its_marker():
    comp = _comp_with_markers()
    comp.note_result({"marker_id": 2, "outcome": "decoded", "decoded": True,
                      "message": "CQ W1AW FN31", "wav_path": "/tmp/x.wav"})
    assert comp.marker_log[2]["wav_path"] == "/tmp/x.wav"


def test_msk144_panels_stay_open_in_period_modes_only_with_alongside_on_an_msk_band():
    from ws_skim.gui import ft8_window
    eng = SimpleNamespace(_msk144_alongside=True, calling_freq_mhz=50.313)
    assert ft8_window._keeps_msk144_windows(eng)             # 6 m, alongside on
    eng.calling_freq_mhz = 14.074
    assert not ft8_window._keeps_msk144_windows(eng)         # no MSK144 on 20 m
    eng.calling_freq_mhz = 50.313
    eng._msk144_alongside = False
    assert not ft8_window._keeps_msk144_windows(eng)         # operator turned it off
