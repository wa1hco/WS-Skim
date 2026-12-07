# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""JT4 sync detector: the tone-LSB pattern, Pd, false alarms, polarity."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import numpy as np
import pytest

from ws_skim.decode import modes
from ws_skim.dsp import sync_tone as st

FS = 12_000
JT9_DIR = Path("/workspace/jt9-pkg/root/usr/bin")


def _jt4_iq(snr_db: float, f0: float, rng: np.random.Generator, fs: float = FS,
            letter: str = "A", dt_s: float = 0.0, flip: bool = False,
            tones: np.ndarray | None = None, noise: bool = True) -> np.ndarray:
    """One 60 s period of complex IQ: unit-variance I/Q noise plus a JT4
    signal (SNR in 2500 Hz).  Data bits are random unless ``tones`` is given;
    ``flip`` inverts the sync bit as WSJT-X does for "OOO" style messages;
    ``noise=False`` gives the signal alone."""
    m = modes.get(f"JT4{letter}")
    sync = np.array(st.JT4_SYNC_BITS)
    if flip:
        sync = 1 - sync
    if tones is None:
        tones = 2 * rng.integers(0, 2, 206) + sync
    n = int(m.period_s * fs)
    x = (rng.standard_normal(n) + 1j * rng.standard_normal(n)) if noise else np.zeros(n, complex)
    amp = np.sqrt(2 * 2500.0 / fs * 10 ** (snr_db / 10.0))
    k0 = int(round((m.nominal_start_s + dt_s) * fs))
    nsig = int(round(206 / m.baud * fs))
    isym = np.minimum((np.arange(nsig) / fs * m.baud).astype(int), 205)
    phase = 2 * np.pi * np.cumsum(f0 + tones[isym] * m.tone_spacing_hz) / fs
    a, b = max(0, k0), min(n, k0 + nsig)
    x[a:b] += amp * np.exp(1j * phase[a - k0: b - k0])
    return x.astype(np.complex64)


def test_pattern_is_the_wsjtx_sync_vector():
    assert len(st.JT4_SYNC_BITS) == 206 and set(st.JT4_SYNC_BITS) == {0, 1}
    assert sum(st.JT4_SYNC_BITS) == 103
    assert st.JT4_SYNC_BITS[:12] == (0, 0, 0, 1, 1, 0, 0, 0, 1, 1, 0, 1)


@pytest.mark.skipif(not (JT9_DIR / "jt4code").is_file(), reason="fork jt4code not installed")
@pytest.mark.parametrize("msg", ["K1ABC W9XYZ EN37", "CQ K1ABC FN42", "OOO"])
def test_pattern_matches_the_encoder(msg):
    out = subprocess.run([str(JT9_DIR / "jt4code"), msg], capture_output=True,
                         text=True, timeout=10).stdout
    it = [int(v) for v in re.findall(r"-?\d+", out.split("Channel symbols", 1)[1])][:206]
    assert [v & 1 for v in it] == list(st.JT4_SYNC_BITS)


def test_spec_follows_the_submode_spacing():
    a, g = st.spec_for("JT4A"), st.spec_for("JT4G")
    assert a is st.spec_for("jt4a") and a is not g
    assert a.spacing_hz == pytest.approx(4.375) and g.spacing_hz == pytest.approx(315.0)
    assert a.nominal_start_s == g.nominal_start_s == 1.0 and a.period_s == 60.0
    assert a.n_sync == 206 and a.exclude_hz == 20.0 and g.exclude_hz > 1000
    assert a.threshold == st.JT4_THRESHOLD


def test_uses_the_l2_spectrogram():
    from ws_skim.dsp import spectrogram as spg
    assert spg.level_name("JT4A") == spg.level_name("JT4G") == "L2"


@pytest.mark.parametrize("letter,f0", [
    ("A", 1000.0), ("B", -2000.0), ("C", 700.0), ("D", 1500.0),
    ("E", -1500.0), ("F", 800.0), ("G", -1800.0),
])
def test_detects_a_strong_signal_in_every_submode(letter, f0):
    x = _jt4_iq(-20, f0, np.random.default_rng(5), letter=letter)
    hits = [c for c in st.detect(x, FS, f"JT4{letter}") if abs(c.freq_hz - f0) < 15]
    assert hits, f"JT4{letter} at {f0} Hz was not found"
    assert abs(hits[0].dt_s) < 0.3
    assert hits[0].family == "JT4" and hits[0].period_s == 60.0


def test_dt_is_measured_from_the_nominal_start():
    x = _jt4_iq(-18, 1200.0, np.random.default_rng(3), dt_s=0.8)
    hits = [c for c in st.detect(x, FS, "JT4A") if abs(c.freq_hz - 1200) < 15]
    assert hits and hits[0].dt_s == pytest.approx(0.8, abs=0.2)


def test_an_inverted_sync_bit_is_found_too():
    # WSJT-X sends ``1 - npr`` for messages such as "OOO".
    x = _jt4_iq(-20, 1100.0, np.random.default_rng(9), flip=True)
    assert [c for c in st.detect(x, FS, "JT4A") if abs(c.freq_hz - 1100) < 15]


def test_a_constant_carrier_is_not_a_candidate():
    n, f0 = int(60 * FS), 1800.0
    rng = np.random.default_rng(4)
    t = np.arange(n) / FS
    x = (rng.standard_normal(n) + 1j * rng.standard_normal(n)
         + 0.2 * np.exp(2j * np.pi * f0 * t)).astype(np.complex64)
    assert [c for c in st.detect(x, FS, "JT4A") if abs(c.freq_hz - f0) < 40] == []


def test_two_tones_without_the_pattern_are_not_a_candidate():
    # Alternating tone pairs every symbol is a strong signal with the wrong
    # sync pattern; it must not score like a JT4 transmission.
    m = modes.get("JT4A")
    n, f0 = int(60 * FS), 1500.0
    rng = np.random.default_rng(6)
    x = rng.standard_normal(n) + 1j * rng.standard_normal(n)
    nsig = int(round(206 / m.baud * FS))
    isym = np.minimum((np.arange(nsig) / FS * m.baud).astype(int), 205)
    tones = (isym % 2) + 2 * rng.integers(0, 2, 206)[isym]
    phase = 2 * np.pi * np.cumsum(f0 + tones * m.tone_spacing_hz) / FS
    k0 = int(m.nominal_start_s * FS)
    x[k0:k0 + nsig] += 0.5 * np.exp(1j * phase)
    hits = [c for c in st.detect(x.astype(np.complex64), FS, "JT4A")
            if abs(c.freq_hz - f0) < 30]
    assert hits == []


def test_a_wide_submode_reports_one_candidate_per_signal():
    # A shifted tone pair sees part of the same signal; the exclusion
    # keeps those copies out.
    x = _jt4_iq(-16, 900.0, np.random.default_rng(12), letter="F")
    near = [c for c in st.detect(x, FS, "JT4F") if abs(c.freq_hz - 900) < 700]
    assert len(near) == 1 and abs(near[0].freq_hz - 900) < 15


def test_false_alarms_on_48_khz_noise():
    # The threshold was set from a 240-period white-noise run at 48 kHz:
    # about 0.4 false candidates per period (under one).  Seeded so CI is
    # stable.
    fs, n_c, periods = 48_000, 0, 5
    for i in range(periods):
        rng = np.random.default_rng(4100 + i)
        n = int(60 * fs)
        x = (rng.standard_normal(n) + 1j * rng.standard_normal(n)).astype(np.complex64)
        n_c += len(st.detect(x, fs, "JT4A"))
    assert n_c <= periods


@pytest.mark.parametrize("letter,f0,snr", [("A", 1000.0, -25), ("C", 700.0, -25), ("G", -1800.0, -24)])
def test_detects_below_the_single_period_decode_threshold(letter, f0, snr):
    # JT4A decodes at about -24.6 dB in one period; the detector finds it
    # at -25 dB nearly every time and at -27 dB about half the time (see
    # tools/dev/measure_jt4_detector.py).
    hits = 0
    for i in range(6):
        x = _jt4_iq(snr, f0, np.random.default_rng(40 + i), letter=letter)
        if any(abs(c.freq_hz - f0) < 15 + modes.get(f"JT4{letter}").tone_spacing_hz
               for c in st.detect(x, FS, f"JT4{letter}")):
            hits += 1
    assert hits >= 5


def test_two_signals_are_both_reported():
    x = _jt4_iq(-17, 800.0, np.random.default_rng(8))
    x = x + _jt4_iq(-17, 2500.0, np.random.default_rng(18), noise=False)
    found = [c.freq_hz for c in st.detect(x, FS, "JT4A")]
    assert any(abs(f - 800) < 15 for f in found)
    assert any(abs(f - 2500) < 15 for f in found)
