# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# Licensed under GPL-3.0-or-later.
"""R4.4 — GPU-vs-CPU parity gate for the TFMF surface (shadow test).

The TFMF detector (``MSK144TFMFDetectorBlock`` / ``_build_tfmf_display_surface``)
has a CuPy path and a NumPy/SciPy fallback.  Before the GPU topology may
drive anything (R4.2 ``gpu_tfmf``), both must agree on the same IQ: same
candidates (frequency, time, SNR within tolerance) and the same SNR surface.

The GPU comparison is skipped on machines without a usable GPU (CI, the
dev box).  The comparator itself is exercised CPU-vs-CPU so the gate is
known to work before it ever meets a GPU.
"""
from __future__ import annotations

from unittest import mock

import numpy as np
import pytest

from ws_skim import processing

FREQ_TOL_HZ = 2.0
TIME_TOL_S = 0.005
SNR_TOL_DB = 0.5
SURFACE_TOL_DB = 0.5


def _fixture_iq(seconds=(2.5, 5.5)) -> np.ndarray:
    from tests.process_iq_golden import _load_fixture
    iq = _load_fixture(48_000)
    a, b = (int(s * 48_000) for s in seconds)
    return np.ascontiguousarray(iq[a:b])


def _surface(iq, use_gpu: bool):
    with mock.patch.object(processing, "_HAS_CUPY", bool(use_gpu)):
        return processing._build_tfmf_display_surface(iq)


def compare(ref, other) -> list[str]:
    """Return human-readable parity failures between two (surface, cands)."""
    (s_ref, c_ref), (s_oth, c_oth) = ref, other
    errs = []
    if (s_ref is None) != (s_oth is None):
        return ["one path returned no surface"]
    if s_ref is not None:
        if s_ref.shape != s_oth.shape:
            errs.append(f"surface shape {s_ref.shape} != {s_oth.shape}")
        else:
            d = np.nanmax(np.abs(np.asarray(s_ref, float) - np.asarray(s_oth, float)))
            if d > SURFACE_TOL_DB:
                errs.append(f"surface max |Δ| {d:.3f} dB > {SURFACE_TOL_DB}")
    if len(c_ref) != len(c_oth):
        errs.append(f"candidate count {len(c_ref)} != {len(c_oth)}")
    for a in c_ref:
        match = [b for b in c_oth
                 if abs(a.freq_hz - b.freq_hz) <= FREQ_TOL_HZ
                 and abs(a.time_s - b.time_s) <= TIME_TOL_S]
        if not match:
            errs.append(f"no match for candidate {a.freq_hz:.1f} Hz @ {a.time_s:.3f} s")
        elif abs(match[0].snr_db - a.snr_db) > SNR_TOL_DB:
            errs.append(f"SNR {a.snr_db:.2f} vs {match[0].snr_db:.2f} dB at {a.freq_hz:.1f} Hz")
    return errs


def test_comparator_cpu_vs_cpu_is_clean():
    iq = _fixture_iq()
    ref = _surface(iq, use_gpu=False)
    assert ref[0] is not None and ref[1], "fixture should give TFMF candidates"
    assert compare(ref, _surface(iq, use_gpu=False)) == []


def test_comparator_flags_a_shifted_candidate():
    iq = _fixture_iq()
    surf, cands = _surface(iq, use_gpu=False)
    shifted = [mock.Mock(freq_hz=c.freq_hz + 50.0, time_s=c.time_s, snr_db=c.snr_db) for c in cands]
    assert compare((surf, cands), (surf, shifted))


@pytest.mark.skipif(not processing._HAS_CUPY, reason="no usable GPU (CuPy) — GPU-vs-CPU parity skipped")
def test_gpu_matches_cpu_on_fixture():
    iq = _fixture_iq()
    problems = compare(_surface(iq, use_gpu=False), _surface(iq, use_gpu=True))
    assert not problems, "GPU TFMF diverges from CPU:\n  " + "\n  ".join(problems)
