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

from ws_skim import flex_pan, msk_alongside, msk_subband, rates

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
    from ws_skim.runtime import _load_wav_complex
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
    from ws_skim.sdrconnect_source import SDRconnectSource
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
