# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# Licensed under GPL-3.0-or-later.
"""Unit tests for the ``process_iq_data`` stream stages (docs/TODO.md R2/R3).

Bit-level parity with the pre-split monolith is checked by
``tests/test_process_iq_parity.py``; these tests pin each stage's contract.
"""
from __future__ import annotations

from unittest import mock

import numpy as np
import pytest

from ws_skim import processing
from ws_skim.engine import Engine
from ws_skim.iq_records import ChunkRecord

T0 = 1_780_000_003.0


def _engine():
    e = Engine(center_freq_mhz=50.260, calling_freq_mhz=50.260,
               sample_rate=48_000, fft_size=2048)
    e.use_blocks = False
    e.source_mode = "radio"
    return e


def _noise(n, seed=1):
    r = np.random.default_rng(seed)
    return ((r.standard_normal(n) + 1j * r.standard_normal(n)) * 1e-3).astype(np.complex64)


# ── R2: the source stage emits a timestamped record ─────────────────────────

def test_source_stage_record_carries_both_clocks():
    e = _engine()
    e._chunk_rx_wall = T0
    rec = processing._stage_source(e, _noise(1024), 0, 0)
    assert isinstance(rec, ChunkRecord)
    assert rec.start_sample == 0 and rec.n_input == 1024 and not rec.is_wav
    assert rec.wall == pytest.approx(T0)
    assert rec.wall == e.timebase.utc_at(rec.start_sample)
    assert e._chunk_rx_wall == 0.0          # arrival stamp consumed by its chunk


def test_source_stage_wav_uses_file_cursor_not_wall_clock():
    e = _engine()
    e.source_mode = "wav"
    rec = processing._stage_source(e, _noise(1024), 7, 250_000_000_000)
    assert rec.is_wav and rec.wall == pytest.approx(7.25)


def test_source_stage_splits_dual_pol():
    e = _engine()
    e.dual_pol = True
    iq = np.stack([_noise(512, 1), _noise(512, 2)], axis=1)
    rec = processing._stage_source(e, iq, 0, 0)
    assert rec.dual_pol and rec.v is not None
    np.testing.assert_array_equal(rec.h, iq[:, 0])
    np.testing.assert_array_equal(rec.v, iq[:, 1])


def test_waterfall_time_comes_from_the_record():
    """R2: the display stage reads the record's wall clock (no recompute)."""
    e = _engine()
    with mock.patch("time.time", lambda: T0):
        e._chunk_rx_wall = T0
        processing.process_iq_data(e, _noise(4096), 0, 0)
    rec = e._last_chunk_record
    # _sbuf_t0 = record wall − buffered-before / sr, advanced by whole FFT hops.
    hop = e.fft_size // 2
    n_hops = (4096 - e.fft_size) // hop + 1
    assert e._sbuf_t0 == pytest.approx(rec.wall + n_hops * hop / e.sample_rate)


def test_block_pump_records_use_timebase_wall_clock():
    """R2: block-primary Records are stamped from the chunk record (TimeBase,
    re-pegged per period), not from a private free-running anchor."""
    e = _engine()
    pushed = []

    class _FakeStream:
        def put(self, r):
            pushed.append(r)

    e.use_blocks = True
    e._block_runtime = object()            # pretend the runtime is running
    e._block_iq_in_stream = _FakeStream()
    try:
        from ws_skim.block_pipeline import BlockPipeline
        with mock.patch.object(BlockPipeline, "ensure", lambda self, eng: None):
            for k in range(3):
                e._chunk_rx_wall = T0 + k * 1024 / 48_000.0
                e.process_iq_data(_noise(1024, k), 0, 0)
    finally:
        e._block_runtime = None
    assert len(pushed) == 3
    for k, r in enumerate(pushed):
        assert r.start_sample == k * 1024                       # gap-free block counter
        assert r.metadata["iq_abs_sample"] == k * 1024
        assert r.wall_clock_at_production == pytest.approx(
            e.timebase.utc_at(r.metadata["iq_abs_sample"]))


# ── R3 blank stage ───────────────────────────────────────────────────────────

def test_blank_stage_returns_cleaned_chunk_and_sets_freeze_flags():
    from ws_skim.iq_records import BlankedChunk
    e = _engine()
    e._chunk_rx_wall = T0
    iq = _noise(4096)
    iq[2000:2040] += 5.0                     # a strong impulse the blanker should hit
    rec = processing._stage_source(e, iq, 0, 0)
    blk = processing._stage_blank(e, rec)
    assert isinstance(blk, BlankedChunk)
    assert blk.cleaned_h.shape == rec.h.shape and blk.cleaned_v is None
    assert blk.blank_mask.shape == rec.h.shape
    np.testing.assert_allclose(blk.mag_h, np.abs(rec.h), rtol=1e-6)
    assert isinstance(e._skip_pct25_update_h, bool)
    assert e._skip_pct25_update_v == e._skip_pct25_update_h   # single-pol: V follows H


# ── R3 ring stage ────────────────────────────────────────────────────────────

def test_ring_stage_appends_and_wraps():
    from ws_skim.decode.msk144_detection import _read_ring
    e = _engine()
    ring_n = e._iq_ring.shape[0]
    e._iq_ring_pos = ring_n - 100              # force a wrap on the next write
    e._iq_abs_sample = 10_000
    e._chunk_rx_wall = T0
    rec = processing._stage_source(e, _noise(1024), 0, 0)
    blk = processing._stage_blank(e, rec)
    processing._stage_ring(e, blk, rec.dual_pol)
    assert e._iq_abs_sample == 10_000 + 1024
    assert e._iq_ring_pos == (ring_n - 100 + 1024) % ring_n
    got = _read_ring(e._iq_ring, e._iq_ring_pos, e._iq_abs_sample, 10_000, 1024)
    np.testing.assert_array_equal(got[:, 0], blk.cleaned_h)
    assert not np.any(got[:, 1])               # single-pol: V column zero


# ── R3 channelize stage ──────────────────────────────────────────────────────

def _through_ring(e, iq, wall=T0):
    e._chunk_rx_wall = wall
    rec = processing._stage_source(e, iq, 0, 0)
    blk = processing._stage_blank(e, rec)
    processing._stage_ring(e, blk, rec.dual_pol)
    return rec, blk


def test_channelize_stage_accumulates_and_anchors_loop_wall():
    from ws_skim.iq_records import ChannelChunk
    e = _engine()
    rec, blk = _through_ring(e, _noise(4096))
    chan = processing._stage_channelize(e, rec, blk)
    assert isinstance(chan, ChannelChunk)
    n = chan.channels_h.shape[1]
    assert chan.channels_h.shape[0] == processing.N_CHANNELS and n > 0
    assert e._ch_buf_end == n
    np.testing.assert_array_equal(e._ch_buf[:, :n], chan.channels_h)
    assert chan.loop_wall == pytest.approx(rec.wall)      # no carry on the first call


def test_channelize_stage_settle_gate_discards_accumulation():
    e = _engine()
    e._tx_settle_remaining = 5000
    rec, blk = _through_ring(e, _noise(4096))
    processing._stage_channelize(e, rec, blk)
    assert e._ch_buf_end == 0
    assert e._tx_settle_remaining == 5000 - 4096


def test_channelize_stage_skips_channelizer_in_ft8():
    e = _engine()
    e.mode = "FT8"
    rec, blk = _through_ring(e, _noise(4096))
    chan = processing._stage_channelize(e, rec, blk)
    assert chan.channels_h.shape == (processing.N_CHANNELS, 0)


# ── R3 detect stage ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("use_blocks", [False, True])
def test_detect_stage_drains_hops_and_advances_heatmap(use_blocks):
    e = _engine()
    e.use_blocks = use_blocks
    e._tfmf_worker_busy = True               # keep the TFMF display worker out of it
    rec, blk = _through_ring(e, _noise(8192))
    chan = processing._stage_channelize(e, rec, blk)
    n_before = e._ch_buf_end
    hops0 = e._ch_snr_hop_count
    with mock.patch.object(processing, "extract_and_decode") as dec:
        processing._stage_detect(e, chan, rec.dual_pol)
    assert e._ch_buf_end < processing.CH_DETECT_SIZE
    n_hops = e._ch_snr_hop_count - hops0
    assert n_hops >= 1 and n_hops == (n_before - processing.CH_DETECT_SIZE) // processing._CH_DETECT_HOP + 1
    dec.assert_not_called()                  # noise only — no decode launch


def test_detect_stage_ft8_hands_period_to_ft8_engine():
    e = _engine()
    e.mode = "FT8"
    rec, blk = _through_ring(e, _noise(4096))
    chan = processing._stage_channelize(e, rec, blk)
    with mock.patch("ws_skim.decode.ft8_engine.maybe_dispatch_period") as disp:
        processing._stage_detect(e, chan, rec.dual_pol)
    disp.assert_called_once_with(e)
    assert e._ch_buf_end == 0


# ── R3 display stage ─────────────────────────────────────────────────────────

def test_display_stage_writes_waterfall_rows_on_record_time():
    e = _engine()
    e._fast_graph_win = None                 # headless → waterfall computed
    rec, blk = _through_ring(e, _noise(8192))
    sentinel = -130.0
    processing._stage_display(e, rec, blk)
    hop = e.fft_size // 2
    assert e._sbuf_end < e.fft_size
    written = np.where(np.any(e.spec_staging != sentinel, axis=1))[0]
    assert written.size >= (8192 - e.fft_size) // hop       # ≥1 row per FFT block
    t_in_win = rec.wall % e.history_secs
    assert written[0] == min(max(round(t_in_win * e.blocks_per_sec), 0), e.max_history - 1)


def test_driver_is_just_the_stage_chain():
    """process_iq_data is a short driver over the six stages (R3)."""
    import inspect
    src = inspect.getsource(processing.process_iq_data)
    body = src.split('"""')[-1]
    for stage in ("_stage_source", "_stage_blank", "_stage_ring",
                  "_stage_channelize", "_stage_detect", "_stage_display"):
        assert stage in body
    assert len([ln for ln in body.splitlines() if ln.strip() and not ln.strip().startswith("#")]) <= 12


# ── Phase 5 #15 / #16 ────────────────────────────────────────────────────────

def test_flex_drain_has_no_orphaned_wall_clock_accounting():
    """#15: the Flex drain loop's _drain_t0/_drain_samples anchor was dead
    (stamping is the source stage's job) and is deleted."""
    import inspect
    import re
    from ws_skim import runtime
    src = inspect.getsource(runtime)
    assert not re.search(r"^\s*_drain_(t0|samples)\s*[+]?=", src, re.M)


def test_blocks_use_stride_not_hop_internally():
    """#16 (contained): block internals say stride; public names
    (``sustained_hops``, ``ch_snr_hop_count``) wait for the default flip."""
    from ws_skim.blocks import DisplayBlock
    d = DisplayBlock("d")
    assert hasattr(d, "_ch_snr_stride_count") and not hasattr(d, "_ch_snr_hop_count")
