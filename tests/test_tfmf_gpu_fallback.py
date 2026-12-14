"""The TFMF GPU path must fail once, quietly and for good, and fall back to the CPU.

desktop-jeff has CuPy and an NVIDIA driver but no CUDA toolkit: the start-up
probe passed, then every dispatch failed to load libnvrtc.so.12 and the worker
logged it ten times a second, never drawing the Sync Detection surface.
"""
from __future__ import annotations

import logging

import numpy as np

from ws_skim import processing


def _noise(n=24000):
    rng = np.random.default_rng(1)
    return (rng.standard_normal(n) + 1j * rng.standard_normal(n)).astype(np.complex64) * 1e-3


def test_gpu_failure_falls_back_to_cpu_logs_once_and_stays_on_cpu(monkeypatch, caplog):
    calls = []

    def boom(*a, **k):
        calls.append(1)
        raise OSError("libnvrtc.so.12: cannot open shared object file")

    monkeypatch.setattr(processing, "_HAS_CUPY", True)
    monkeypatch.setattr(processing, "_tfmf_surface_gpu", boom)
    with caplog.at_level(logging.WARNING, logger=processing.logger.name):
        snr1, cands1 = processing._build_tfmf_display_surface(_noise())
        snr2, cands2 = processing._build_tfmf_display_surface(_noise())
    assert snr1 is not None and snr1.ndim == 2           # the CPU surface
    assert snr2 is not None
    assert processing._HAS_CUPY is False
    assert len(calls) == 1                               # never tried again
    notes = [r for r in caplog.records if "GPU could not be used" in r.getMessage()]
    assert len(notes) == 1
    text = notes[0].getMessage()
    assert "libnvrtc" in text and "CUDA" in text


def test_worker_failures_are_logged_a_few_times_not_every_dispatch(monkeypatch, caplog):
    monkeypatch.setitem(processing._tfmf_worker_errors, "n", 0)
    with caplog.at_level(logging.WARNING, logger=processing.logger.name):
        for _ in range(250):
            processing._tfmf_worker_warn("H", RuntimeError("x"))
    n = len([r for r in caplog.records if "TFMF worker" in r.getMessage()])
    assert n == 3 + 2                                     # 1-3, then #100 and #200
