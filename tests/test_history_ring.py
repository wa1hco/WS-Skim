"""HistoryRing (block-float int16 IQ), period audio extraction, the engine and
block-graph hooks, and the router end to end on audio cut from the ring."""
from __future__ import annotations

import time
from types import SimpleNamespace

import numpy as np
import pytest

from ws_skim.dsp import history_ring as hr
from ws_skim.decode import modes

P0 = 1_700_000_000 // 120 * 120          # an even UTC minute


def _cnoise(n, seed=1, scale=1.0):
    r = np.random.default_rng(seed)
    return ((r.standard_normal(n) + 1j * r.standard_normal(n)) * scale).astype(np.complex64)


# ── sizing ───────────────────────────────────────────────────────────────

def test_history_only_with_an_averaging_mode():
    assert hr.history_seconds(["MSK144", "FT8", "FT4"]) == 0
    assert hr.history_seconds([]) == 0
    assert hr.history_seconds(["FT8", "Q65-60A"]) == 660
    assert hr.history_seconds(["JT65"]) == 660 and hr.history_seconds(["jt4g"]) == 660
    assert hr.AVERAGING_HISTORY_S == 2 * 5 * 60 + 60


@pytest.mark.parametrize("fs,mb", [(48_000, 126.8), (96_000, 253.6), (192_000, 507.1)])
def test_memory_sizing(fs, mb):
    assert hr.memory_bytes(fs) / 1e6 == pytest.approx(mb, abs=0.2)


def test_ring_allocates_what_memory_bytes_says():
    r = hr.HistoryRing(12_000, 30)
    assert r.nbytes == hr.memory_bytes(12_000, 30)
    assert r.capacity % hr.BLOCK == 0 and r.capacity >= 30 * 12_000


# ── ring behaviour ───────────────────────────────────────────────────────

def test_wraparound_keeps_the_newest_samples():
    r = hr.HistoryRing(2048, 3)                      # 6144 samples
    x = _cnoise(50_000, 2)
    rng = np.random.default_rng(3)
    i = 0
    while i < x.size:
        m = int(rng.integers(1, 3000))
        r.write(x[i:i + m], i)
        i += m
    lost = (hr.BLOCK - x.size % hr.BLOCK) % hr.BLOCK     # rest of the head block
    assert r.abs_end == x.size and r.oldest == x.size - r.capacity + lost
    got = r.read(r.oldest, x.size - r.oldest)
    want = x[r.oldest:]
    assert np.max(np.abs(got - want)) < 4 * np.max(np.abs(want)) / 32767
    assert r.available(r.oldest, x.size - r.oldest) and not r.available(r.oldest - 1, 10)
    old = r.read(r.oldest - 100, 200)
    assert np.all(old[:100] == 0) and np.allclose(old[100:], want[:100], atol=1e-3)


def test_block_float_requantises_a_partly_written_block():
    r = hr.HistoryRing(2048, 2)
    quiet = _cnoise(100, 4, 1e-4)
    loud = _cnoise(100, 5, 10.0)
    r.write(quiet, 0)
    r.write(loud, 100)
    got = r.read(0, 200)
    peak = np.max(np.abs(np.r_[loud.real, loud.imag]))
    assert np.max(np.abs(got[:100] - quiet)) <= 1.01 * peak / 32767
    assert np.max(np.abs(got[100:] - loud)) <= 1.01 * peak / 32767
    # A fresh block gets its own scale: quiet samples stay precise.
    r.write(quiet, hr.BLOCK)
    q = r.read(hr.BLOCK, 100)
    assert np.max(np.abs(q - quiet)) < 1e-4 / 3000


def test_gap_zero_fills_and_overlap_is_ignored():
    r = hr.HistoryRing(2048, 2)
    r.write(np.ones(100, np.complex64), 0)
    r.write(2 * np.ones(100, np.complex64), 300)      # 200-sample gap
    got = r.read(0, 400)
    assert np.allclose(got[:100], 1, atol=1e-4) and np.all(got[100:300] == 0) and np.allclose(got[300:], 2, atol=1e-4)
    r.write(9 * np.ones(150, np.complex64), 350)      # 50 already written
    assert r.abs_end == 500
    assert np.allclose(r.read(350, 50), 2, atol=1e-3) and np.allclose(r.read(400, 100), 9, atol=1e-3)
    r.write(np.zeros((10, 2), np.complex64), 500)     # 2-D: column 0 (H)
    assert r.abs_end == 510
    r.reset(1000)
    assert r.abs_end == 1000 and r.oldest == 1000 and not r.available(990, 5)


def test_empty_ring_starts_at_the_first_write():
    r = hr.HistoryRing(2048, 2)
    r.write(np.ones(100, np.complex64), -5_000)        # e.g. a counter from before
    assert r.oldest == -5_000 and r.abs_end == -4_900
    assert np.allclose(r.read(-5_000, 100), 1, atol=1e-4)


def test_period_alignment_uses_anchors_written_at_the_time():
    fs = 2048
    r = hr.HistoryRing(fs, 700)
    true_fs = fs * (1 + 20e-6)                        # radio clock 20 ppm fast
    t0 = P0 - 600.0
    chunk = 4096
    for a in range(0, int(620 * fs), chunk):
        r.write(np.zeros(chunk, np.complex64), a, t0 + a / true_fs)
    for utc in (P0 - 540.0, P0 - 300.0, P0):
        want = (utc - t0) * true_fs
        assert abs(r.sample_at(utc) - want) <= 1.0
    # Extrapolating from the newest anchor alone would be off by ~0.01 s here.
    assert hr.HistoryRing(fs, 1).sample_at(P0) is None


# ── audio extraction ─────────────────────────────────────────────────────

FS = 48_000
DIAL = 7_000.0


def _ring_with(sig_fn, seconds=40.0, t0=P0 - 20.0):
    """A ring holding ``sig_fn(t)`` (complex baseband at FS) from UTC t0."""
    r = hr.HistoryRing(FS, seconds + 5)
    n = int(seconds * FS)
    chunk = 4800
    for a in range(0, n, chunk):
        t = (a + np.arange(chunk)) / FS + t0
        r.write(sig_fn(t).astype(np.complex64), a, t0 + a / FS)
    return r


def test_extraction_matches_a_direct_mix():
    f_audio, phi = 1234.5, 0.7
    r = _ring_with(lambda t: 0.5 * np.exp(1j * (2 * np.pi * (DIAL + f_audio) * (t - P0) + phi)))
    src = hr.BufferAudioSource(r)
    a = src.audio(DIAL, P0, 15.0)
    assert a.shape == (15 * 12_000,) and a.dtype == np.float32
    t = np.arange(a.size) / 12_000                    # sample 0 = the period start
    direct = 0.5 * np.cos(2 * np.pi * f_audio * t + phi)   # Re{iq * exp(-j 2 pi dial t)}
    err = a - direct
    assert 10 * np.log10(np.mean(err ** 2) / np.mean(direct ** 2)) < -50


def test_burst_lands_at_its_period_offset():
    start = 0.5
    r = _ring_with(lambda t: np.where((t - P0) >= start,
                                      np.exp(2j * np.pi * (DIAL + 1500) * (t - P0)), 0))
    a = hr.BufferAudioSource(r).audio(DIAL, P0, 15.0)
    env = np.abs(a[5_000:7_000])
    onset = 5_000 + int(np.argmax(env > 0.5))
    assert abs(onset - int(start * 12_000)) <= 4


def test_signals_below_the_dial_and_out_of_band_are_rejected():
    r = _ring_with(lambda t: np.exp(2j * np.pi * (DIAL + 1000) * t)
                   + np.exp(2j * np.pi * (DIAL - 700) * t)        # LSB image would sit at 700
                   + np.exp(2j * np.pi * (DIAL + 6500) * t))      # above the audio band
    a = hr.BufferAudioSource(r).audio(DIAL, P0, 15.0)
    sp = np.abs(np.fft.rfft(a * np.hanning(a.size)))
    f = np.fft.rfftfreq(a.size, 1 / 12_000)
    ref = sp[np.abs(f - 1000) < 2].max()
    assert 20 * np.log10(sp[np.abs(f - 700) < 3].max() / ref) < -60
    assert 20 * np.log10(sp[(f > 5300)].max() / ref) < -60


def test_cache_and_missing_periods():
    r = _ring_with(lambda t: np.exp(2j * np.pi * (DIAL + 1000) * t))
    src = hr.BufferAudioSource(r, cache_bytes=1 << 20)
    a = src.audio(DIAL, P0, 15.0)
    assert src.audio(DIAL, P0, 15.0) is a and src.hits == 1 and src.misses == 1
    assert src.audio(DIAL, P0 - 60, 15.0) is None          # before the ring
    assert src.audio(DIAL, P0 + 15, 15.0) is None          # not fully written
    src.audio(DIAL + 500, P0, 15.0)                         # 720 kB each: evicts the first
    assert src.audio(DIAL, P0, 15.0) is not a


def test_candidate_at_snaps_the_dial():
    c = hr.candidate_at("q65-60a", 7_270.0, score=3)
    assert c.mode == "Q65-60A" and c.key == 6_000.0 and c.audio_hz == 1_270.0
    c2 = hr.candidate_at("JT65A", 7_499.0)
    assert c2.key == 6_000.0 and 1_000 <= c2.audio_hz < 1_500
    assert hr.candidate_at("JT4A", -3_100.0).audio_hz == pytest.approx(1_400.0)


def test_engine_ring_view_reads_the_existing_ring():
    from ws_skim.decode.msk144_detection import _read_ring
    n = 48_000
    x = _cnoise(70_000, 6)
    ring = np.zeros((n, 2), np.complex64)
    pos = 0
    for i in range(0, x.size, 7_000):
        c = x[i:i + 7_000]
        idx = (pos + np.arange(c.size)) % n
        ring[idx, 0] = c
        pos = (pos + c.size) % n
    eng = SimpleNamespace(sample_rate=48_000, _iq_ring=ring, _iq_ring_pos=pos,
                          _iq_abs_sample=x.size,
                          timebase=SimpleNamespace(sample_at=lambda u: int(u)))
    v = hr.EngineRingView(eng)
    assert v.oldest == x.size - n and v.sample_at(1234.0) == 1234
    got = v.read(x.size - 30_000, 30_000)
    np.testing.assert_array_equal(got, _read_ring(ring, pos, x.size, x.size - 30_000, 30_000)[:, 0])
    np.testing.assert_array_equal(got, x[-30_000:])


# ── engine and block-graph hooks ─────────────────────────────────────────

def test_engine_has_no_history_by_default_and_gets_one_for_averaging():
    from ws_skim import processing
    from ws_skim.engine import Engine
    e = Engine(center_freq_mhz=50.260, calling_freq_mhz=50.260, sample_rate=48_000, fft_size=2048)
    e.use_blocks = False
    e.source_mode = "radio"
    assert e._history is None
    assert hr.configure_engine_history(e, ["FT8", "FT4"]) is None and e._history is None
    e.average_modes = ("Q65-60A",)
    h = hr.configure_engine_history(e, ["FT8", "Q65-60A"])
    assert h is e._history and h.seconds >= 660 and h.nbytes == hr.memory_bytes(48_000)
    assert hr.configure_engine_history(e, ["Q65-30B"]) is h     # same size: kept
    t0 = time.time()
    x = _cnoise(4096 * 3, 7, 1e-3)
    for k in range(3):
        e._chunk_rx_wall = t0 + k * 4096 / 48_000
        processing.process_iq_data(e, x[k * 4096:(k + 1) * 4096], 0, 0)
    assert h.abs_end == e._iq_abs_sample == 3 * 4096
    np.testing.assert_allclose(h.read(0, 3 * 4096), x, atol=1e-3 / 3000 * 8)
    assert h.sample_at(e.timebase.utc_at(4096)) == 4096
    e.average_modes = ()
    hr.configure_engine_history(e, ["MSK144"])
    assert e._history is None


def test_graph_spec_history_adds_a_history_block(tmp_path):
    from ws_skim.blocks import Runtime
    from ws_skim.blocks.topology import TOPOLOGY_CPU, GraphSpec, build_graph
    ring = hr.HistoryRing(48_000, 5)
    spec = GraphSpec(topology=TOPOLOGY_CPU, sample_rate_hz=48_000, channel_offset_hz=1500.0,
                     center_freq_mhz=50.260, blanker_name="Bypass", nb_factor=4.0,
                     output_dir=str(tmp_path), decode_events_jsonl=str(tmp_path / "d.jsonl"),
                     history=ring)
    rt = Runtime()
    build_graph(rt, spec)
    assert "history" in {b.name for b in rt.blocks}


def test_history_block_fills_the_ring():
    from ws_skim.blocks import HistoryBlock, HistoryBlockConfig, Record, Runtime, make_sample_stream
    ring = hr.HistoryRing(48_000, 5)
    rt = Runtime()
    blk = rt.add(HistoryBlock("history"), HistoryBlockConfig(history=ring, get_timeout_s=0.02))
    iq = make_sample_stream("iq", queue_depth_seconds=1.0, sample_rate_hz=48_000,
                            n_samples_per_record=1024)
    blk.inputs["iq"] = iq
    rt.start()
    try:
        for k in range(4):
            start = k * 1024 + (1024 if k == 3 else 0)        # one dropped record
            iq.put(Record(data=np.full(1024, k + 1, np.complex64), sample_rate_hz=48_000,
                          start_sample=start, wall_clock_at_production=P0 + start / 48_000))
        deadline = time.monotonic() + 2
        while ring.abs_end < 5 * 1024 and time.monotonic() < deadline:
            time.sleep(0.01)
    finally:
        rt.stop(timeout_s=1.0)
    assert ring.abs_end == 5 * 1024
    got = ring.read(0, 5 * 1024).real
    assert np.allclose(got[:3072], np.repeat([1, 2, 3], 1024), atol=1e-3)
    assert np.all(got[3072:4096] == 0) and np.allclose(got[4096:], 4, atol=1e-3)
    assert ring.sample_at(P0 + 1.0) == 48_000


# ── router end to end on audio cut from the ring (real jt9) ─────────────

def _find_fork_jt9():
    from pathlib import Path

    from ws_skim.decode.msk144_detection import find_jt9
    for p in ("/workspace/jt9-pkg/root/usr/bin/jt9", find_jt9()):
        if p and Path(p).is_file() and (Path(p).parent / "jt65code").is_file():
            return p
    return None


JT9 = _find_fork_jt9()


def _analytic_iq(audio12k, dial_hz, fs):
    """Complex baseband at ``fs`` whose USB audio at ``dial_hz`` is ``audio12k``."""
    from scipy.signal import hilbert, resample_poly
    z = hilbert(audio12k.astype(np.float64))
    z = resample_poly(z, fs // 12_000, 1)
    n = np.arange(z.size)
    return (z * np.exp(2j * np.pi * dial_hz / fs * n)).astype(np.complex64)


@pytest.mark.skipif(JT9 is None, reason="fork jt9 with jt65code not installed")
def test_router_decodes_weak_jt65_from_the_ring():
    import _router_synth as synth
    from ws_skim.decode import decoder_router as dr
    m = modes.get("JT65A")
    tone0 = 7_270.0
    cand = hr.candidate_at("JT65A", tone0, score=1.0)
    it = synth.tones(JT9, "JT65")
    rng = np.random.default_rng(0)
    ring = hr.HistoryRing(FS, hr.AVERAGING_HISTORY_S)
    t_start = P0 - 8 * 60                              # oldest same-parity period
    a = int((t_start - P0) * FS)
    for k in range(9):                                 # P0-480 ... P0, both parities
        p = t_start + 60 * k
        snr = -27 if k % 2 == 0 else -60               # opposite parity: noise only
        audio = synth.period("JT65A", it, snr, cand.audio_hz, rng)
        iq = _analytic_iq(audio, cand.key, FS)
        for i in range(0, iq.size, 48_000):
            ring.write(iq[i:i + 48_000], a + i, p + i / FS)
        a += iq.size
    src = hr.BufferAudioSource(ring)
    router = dr.DecoderRouter(jt9_path=JT9)
    t = time.time()
    out = router.decode_period([cand], src, P0)
    elapsed = time.time() - t
    hits = [o for o in out if o.message == "K1ABC W9XYZ EN37"]
    assert hits and hits[0].period_start_utc == P0 and hits[0].averaged
    assert abs(hits[0].audio_hz - cand.audio_hz) <= 3
    assert src.misses == 5 and src.hits == 1           # single run's period reused
    assert elapsed < 60
    assert m.period_s == 60
