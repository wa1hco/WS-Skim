#!/usr/bin/env python3
# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Measure the JT4 sync detector: false hits per period and detection rate.

Two measurements, both on synthetic 60 s periods of complex IQ:

* false hits: noise only, candidates at or above the threshold per period;
* detection: a JT4 signal of known SNR (in 2500 Hz) at a random frequency
  and DT, the fraction found within 15 Hz and 0.3 s of the truth.  The
  second column counts a hit anywhere inside the jt9 tolerance for the
  submode, which is all that jt9 needs to decode it.

Example::

    measure_jt4_detector.py --letter A --rate 48000 --periods 40 --trials 40

This is a developer tool.  Operators never need it.
"""
from __future__ import annotations

import argparse
import sys
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ws_skim.decode import modes  # noqa: E402
from ws_skim.dsp import sync_tone as st  # noqa: E402


def synth(snr_db, f0, rng, fs, letter, dt_s=0.0):
    """One period: unit-variance I/Q noise plus a JT4 signal with random data."""
    m = modes.get(f"JT4{letter}")
    n = int(m.period_s * fs)
    x = rng.standard_normal(n) + 1j * rng.standard_normal(n)
    tones = 2 * rng.integers(0, 2, 206) + np.array(st.JT4_SYNC_BITS)
    amp = np.sqrt(2 * 2500.0 / fs * 10 ** (snr_db / 10.0))
    k0 = int(round((m.nominal_start_s + dt_s) * fs))
    nsig = int(round(206 / m.baud * fs))
    isym = np.minimum((np.arange(nsig) / fs * m.baud).astype(int), 205)
    phase = 2 * np.pi * np.cumsum(f0 + tones[isym] * m.tone_spacing_hz) / fs
    a, b = max(0, k0), min(n, k0 + nsig)
    x[a:b] += amp * np.exp(1j * phase[a - k0: b - k0])
    return x.astype(np.complex64)


def _noise(args):
    seed, fs, letter = args
    rng = np.random.default_rng(10_000 + seed)
    n = int(60 * fs)
    x = (rng.standard_normal(n) + 1j * rng.standard_normal(n)).astype(np.complex64)
    t0 = time.process_time()
    res = st.search(x, fs, st.spec_for(f"JT4{letter}"), threshold=0.0, max_candidates=50)
    return sorted((c.score for c in res.candidates), reverse=True), time.process_time() - t0


def _trial(args):
    snr, seed, fs, letter, thr = args
    rng = np.random.default_rng(777 + seed)
    spec = st.spec_for(f"JT4{letter}")
    f0 = rng.uniform(-fs / 2 * 0.8, fs / 2 * 0.8 - 3 * spec.spacing_hz - 100)
    dt = rng.uniform(-1.0, 1.0)
    res = st.search(synth(snr, f0, rng, fs, letter, dt), fs, spec, threshold=0.0,
                    max_candidates=50)
    tol = modes.get(f"JT4{letter}").default_tolerance_hz
    strict = any(abs(c.freq_hz - f0) < 15 and abs(c.dt_s - dt) < 0.3 and c.score >= thr
                 for c in res.candidates)
    loose = any(abs(c.freq_hz - f0) <= tol and c.score >= thr for c in res.candidates)
    return snr, strict, loose


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--letter", default="A", choices=list("ABCDEFG"), help="JT4 submode")
    ap.add_argument("--rate", type=float, default=48_000.0, help="IQ sample rate, Hz")
    ap.add_argument("--periods", type=int, default=40, help="noise-only periods")
    ap.add_argument("--trials", type=int, default=40, help="signals per SNR")
    ap.add_argument("--snr", default="-30,-29,-28,-27,-26,-25,-24,-22",
                    help="comma-separated SNRs in 2500 Hz")
    ap.add_argument("--threshold", type=float, default=st.JT4_THRESHOLD)
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args(argv)
    snrs = [float(s) for s in a.snr.split(",")]
    with Pool(a.workers) as pool:
        noise = pool.map(_noise, [(i, a.rate, a.letter) for i in range(a.periods)])
        scores = [s for s, _ in noise]
        cpu = np.mean([c for _, c in noise])
        print(f"JT4{a.letter} at {a.rate:.0f} Hz, threshold {a.threshold}")
        print(f"false hits per period: "
              f"{sum(len([v for v in s if v >= a.threshold]) for s in scores) / a.periods:.2f}"
              f"   (CPU {cpu:.2f} s per period)")
        res = pool.map(_trial, [(s, i, a.rate, a.letter, a.threshold)
                                for s in snrs for i in range(a.trials)])
    print(f"{'SNR':>6} {'found (15 Hz, 0.3 s)':>22} {'within jt9 tolerance':>22}")
    for s in snrs:
        r = [x for x in res if x[0] == s]
        print(f"{s:6.1f} {np.mean([x[1] for x in r]):22.2f} {np.mean([x[2] for x in r]):22.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
