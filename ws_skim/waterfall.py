# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# Licensed under GPL-3.0-or-later.
"""Shared waterfall (spectrogram) kernel — one implementation for both paths.

docs/TODO.md §13.7 option 3 "SpectrogramBlock": the block path already has a
spectrogram block — :class:`ws_skim.blocks.DisplayBlock` (#10b) — so rather
than add another block, the per-FFT-block maths lives here and is used by
both the legacy display stage (``processing._stage_display``) and
``DisplayBlock``.  This removed a real divergence: ``DisplayBlock`` normalised
by the window's *mean* (coherent gain) while the legacy waterfall uses its
*RMS*, so the block waterfall read ~1.8 dB hotter than the one on screen.

Conventions (CLAUDE.md): ``magnitude`` is |X| normalised by
``fft_size · window_gain``; ``power_db`` is ``20·log10(magnitude / full_scale)``
— an amplitude ratio expressed as power dB.
"""
from __future__ import annotations

import numpy as np

WATERFALL_SENTINEL_DB = -130.0


def waterfall_window(fft_size: int) -> tuple[np.ndarray, float]:
    """Hanning window (float32) and its RMS gain ``sqrt(mean(w²))``."""
    w = np.hanning(int(fft_size)).astype(np.float32)
    return w, float(np.sqrt(np.mean(w ** 2)))


def fft_row(block: np.ndarray, window: np.ndarray, window_gain: float,
            full_scale: float = 1.0) -> tuple[np.ndarray, np.ndarray]:
    """One waterfall row: centred spectrum ``(magnitude, power_db)`` of ``block``."""
    fft_size = block.shape[-1]
    X = np.fft.fftshift(np.fft.fft(block * window))
    magnitude = np.abs(X) / (fft_size * window_gain)
    power_db = 20.0 * np.log10(magnitude / full_scale + 1e-12)
    return magnitude, power_db


def row_index(wall: float, period_s: float, blocks_per_sec: float, n_rows: int) -> int:
    """Row of the 15-s waterfall that a block starting at ``wall`` lands on.

    ``round`` not ``int``: FP reconstruction of the sample-clock time is
    systematically a few tens of picoseconds low (46.99999999 → 47).
    Clamped to ``[0, n_rows-1]``.
    """
    t_in_window = wall % period_s
    return min(max(round(t_in_window * blocks_per_sec), 0), n_rows - 1)
