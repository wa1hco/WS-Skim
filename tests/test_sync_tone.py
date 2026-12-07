"""Q65 / JT65 single-period sync-tone detector: pattern, Pd, false alarms.

JT4 has its own file (``test_sync_tone_jt4.py``)."""
from __future__ import annotations

import numpy as np
import pytest

from ws_skim.decode import modes
from ws_skim.dsp import sync_tone as st

FS = 12_000


def _iq(mode: str, snr_db: float, f0: float, rng: np.random.Generator,
        fs: float = FS, dt_s: float = 0.0) -> np.ndarray:
    """One period of complex IQ: unit-variance I/Q noise plus an FSK signal.

    When tone tools are not needed, ``it`` is the on/off sync pattern only
    (tone 0 on sync symbols).  That is enough to test detection.  Full
    message tones are used by the end-to-end test when jt9 is present.
    """
    m = modes.get(mode)
    spec = st.spec_for(mode)
    it = np.ones(spec.n_symbols, np.int16)
    for i in spec.sync_symbols:
        it[i] = 0
    # Non-sync symbols sit 8 spacings up so they do not fill tone 0.
    it = np.where(it == 1, 8, 0)
    n = int(m.period_s * fs)
    x = rng.standard_normal(n) + 1j * rng.standard_normal(n)
    amp = np.sqrt(2 * 2500 / 6000) * 10 ** (0.05 * snr_db) / np.sqrt(2)
    k0 = int((m.nominal_start_s + dt_s) * fs)
    nsig = int(len(it) / m.baud * fs)
    t = np.arange(nsig) / fs
    isym = np.minimum((t * m.baud).astype(int), len(it) - 1)
    freq = f0 + it[isym] * m.tone_spacing_hz
    phase = 2 * np.pi * np.cumsum(freq) / fs
    if k0 < n and k0 + nsig > 0:
        a, b = max(0, k0), min(n, k0 + nsig)
        x[a:b] += amp * np.exp(1j * phase[a - k0: b - k0])
    return x.astype(np.complex64)


def test_specs_cover_q65_jt65_and_jt4_not_ft8():
    assert st.supported("Q65-15A") and st.supported("q65-60e") and st.supported("JT65C")
    assert st.supported("JT4A") and st.supported("jt4g")
    assert not st.supported("FT8") and not st.supported("MSK144")
    assert st.spec_for("Q65-30A") is st.spec_for("Q65-30E")
    assert st.spec_for("Q65-15A").n_sync == 22
    assert st.spec_for("JT65A").n_sync == 63
    assert st.spec_for("Q65-15A").nominal_start_s == 0.5
    assert st.spec_for("Q65-60A").nominal_start_s == st.spec_for("JT65A").nominal_start_s == 1.0


@pytest.mark.parametrize("mode,f0", [
    ("Q65-15A", 1500.0), ("Q65-30A", -2000.0), ("Q65-30B", 800.0),
    ("Q65-60A", 1500.0), ("Q65-60C", 400.0), ("Q65-60E", -3500.0),
    ("JT65A", 1270.0), ("JT65C", 2000.0),
])
def test_detects_a_strong_signal_across_submodes(mode, f0):
    x = _iq(mode, -16, f0, np.random.default_rng(7))
    hits = [c for c in st.detect(x, FS, mode) if abs(c.freq_hz - f0) < 15]
    assert hits, f"{mode} at {f0} Hz was not found"
    assert abs(hits[0].dt_s) < 0.4
    assert hits[0].family == modes.get(mode).family


def test_dt_is_measured_from_the_nominal_start():
    x = _iq("Q65-30A", -16, 1500.0, np.random.default_rng(3), dt_s=0.6)
    hits = [c for c in st.detect(x, FS, "Q65-30A") if abs(c.freq_hz - 1500) < 15]
    assert hits and hits[0].dt_s == pytest.approx(0.6, abs=0.2)


def test_a_constant_carrier_is_not_a_candidate():
    fs, f0, n = FS, 1800.0, int(30 * FS)
    rng = np.random.default_rng(4)
    t = np.arange(n) / fs
    x = (rng.standard_normal(n) + 1j * rng.standard_normal(n)
         + 0.2 * np.exp(2j * np.pi * f0 * t)).astype(np.complex64)
    hits = [c for c in st.detect(x, fs, "Q65-30A") if abs(c.freq_hz - f0) < 20]
    assert hits == []


def test_false_alarm_rate_on_noise():
    # Seeded so CI is stable; the threshold was set from a 30-period run so
    # a 12 kHz span is well under one false candidate per period on average.
    n_c = 0
    for mode, n in (("Q65-15A", 8), ("Q65-30A", 6), ("Q65-60A", 4), ("JT65A", 4)):
        for i in range(n):
            rng = np.random.default_rng(2000 + 17 * i + len(mode))
            x = (rng.standard_normal(int(modes.get(mode).period_s * FS))
                 + 1j * rng.standard_normal(int(modes.get(mode).period_s * FS))).astype(np.complex64)
            n_c += len(st.detect(x, FS, mode))
    assert n_c <= 2


@pytest.mark.parametrize("mode,snr,f0", [
    ("Q65-15A", -20, 1500.0),
    ("Q65-30A", -22, 1500.0),
    ("Q65-60A", -24, 1500.0),
    ("JT65A", -24, 1270.0),
])
def test_detects_near_the_single_period_decode_threshold(mode, snr, f0):
    hits = 0
    for i in range(6):
        x = _iq(mode, snr, f0, np.random.default_rng(30 + i))
        if any(abs(c.freq_hz - f0) < 15 for c in st.detect(x, FS, mode)):
            hits += 1
    assert hits >= 5


def _tones(mode, f0, snr_db, n, fs=FS):
    """FSK sync-tone waveform only (no noise), length ``n``."""
    m, spec = modes.get(mode), st.spec_for(mode)
    it = np.where(np.isin(np.arange(spec.n_symbols), spec.sync_symbols), 0, 8)
    amp = np.sqrt(2 * 2500 / 6000) * 10 ** (0.05 * snr_db) / np.sqrt(2)
    k0 = int(m.nominal_start_s * fs)
    nsig = int(len(it) / m.baud * fs)
    t = np.arange(nsig) / fs
    isym = np.minimum((t * m.baud).astype(int), len(it) - 1)
    phase = 2 * np.pi * np.cumsum(f0 + it[isym] * m.tone_spacing_hz) / fs
    y = np.zeros(n, np.complex64)
    end = min(n, k0 + nsig)
    if end > max(0, k0):
        y[max(0, k0):end] = amp * np.exp(1j * phase[:end - max(0, k0)]).astype(np.complex64)
    return y


def test_two_signals_are_both_reported():
    n = int(30 * FS)
    rng = np.random.default_rng(8)
    x = (rng.standard_normal(n) + 1j * rng.standard_normal(n)).astype(np.complex64)
    x = x + _tones("Q65-30A", 800.0, -16, n) + _tones("Q65-30A", 2500.0, -16, n)
    found = [c.freq_hz for c in st.detect(x, FS, "Q65-30A")]
    assert any(abs(f - 800) < 15 for f in found)
    assert any(abs(f - 2500) < 15 for f in found)
