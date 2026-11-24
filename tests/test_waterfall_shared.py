# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# Licensed under GPL-3.0-or-later.
"""SpectrogramBlock consolidation: legacy display stage ≡ DisplayBlock waterfall.

Both now use ``ws_skim/waterfall.py``.  Feed the same timestamped IQ to the
legacy ``_stage_display`` and to ``DisplayBlock`` and check the rows they
write match (same window gain, same row placement).
"""
from __future__ import annotations

import numpy as np
import pytest

from ws_skim import waterfall
from ws_skim.blocks import DisplayBlock, DisplayBlockConfig, Record

T0 = 1_780_000_003.0


def test_window_gain_is_rms():
    w, g = waterfall.waterfall_window(2048)
    assert g == pytest.approx(float(np.sqrt(np.mean(w.astype(np.float64) ** 2))), rel=1e-6)


def test_row_index_rounds_and_clamps():
    assert waterfall.row_index(46.99999999 / 46.875 + 15 * 7, 15.0, 46.875, 703) == 47
    assert waterfall.row_index(14.9999, 15.0, 46.875, 703) == 702


class _ListStream:
    def __init__(self, items):
        self._items = list(items)

    def get(self, timeout=None):
        if not self._items:
            raise TimeoutError
        return self._items.pop(0)


def test_display_block_matches_legacy_display_stage():
    from ws_skim import processing
    from ws_skim.engine import Engine

    rng = np.random.default_rng(3)
    n_chunk, n_chunks = 4096, 6
    iq = ((rng.standard_normal(n_chunk * n_chunks) + 1j * rng.standard_normal(n_chunk * n_chunks))
          * 1e-2).astype(np.complex64)
    iq[10000:10400] += np.exp(2j * np.pi * 3000 / 48000 * np.arange(400)).astype(np.complex64)

    # Legacy display stage.
    e = Engine(center_freq_mhz=50.260, calling_freq_mhz=50.260, sample_rate=48_000, fft_size=2048)
    e.use_blocks = False
    e.source_mode = "radio"
    e._fast_graph_win = None
    recs = []
    for k in range(n_chunks):
        e._chunk_rx_wall = T0 + k * n_chunk / 48_000.0
        e.process_iq_data(iq[k * n_chunk:(k + 1) * n_chunk], 0, 0)
        r = e._last_chunk_record
        recs.append(Record(data=iq[k * n_chunk:(k + 1) * n_chunk].copy(), sample_rate_hz=48_000,
                           start_sample=r.start_sample, wall_clock_at_production=r.wall))
    # DisplayBlock waterfall on the same wall clocks.  The legacy path blanks
    # first, so feed DisplayBlock the cleaned IQ the legacy ring holds.
    from ws_skim.detection import _read_ring
    cleaned = _read_ring(e._iq_ring, e._iq_ring_pos, e._iq_abs_sample, 0, n_chunk * n_chunks)[:, 0]
    recs = [Record(data=cleaned[k * n_chunk:(k + 1) * n_chunk].copy(), sample_rate_hz=48_000,
                   start_sample=r.start_sample, wall_clock_at_production=r.wall_clock_at_production)
            for k, r in enumerate(recs)]
    d = DisplayBlock("disp")
    d.configure(DisplayBlockConfig(name="disp", iq_fft_size=2048, iq_sample_rate_hz=48_000))
    d.on_start()
    d._drain_iq_records(_ListStream(recs))

    legacy = np.asarray(e.spec_staging, dtype=np.float32)
    block = d._spec_staging
    rows = np.where(np.any(block != waterfall.WATERFALL_SENTINEL_DB, axis=1))[0]
    assert rows.size >= 20
    np.testing.assert_allclose(block[rows], legacy[rows], atol=1e-4)
