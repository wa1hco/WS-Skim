"""Averaging hook: off by default, enables the history ring, detect → router."""
from __future__ import annotations

import time
from types import SimpleNamespace

import numpy as np
import pytest

from ws_skim.decode import average_dispatch as ad
from ws_skim.dsp import history_ring as hr
from ws_skim.decode import modes
from ws_skim.timebase import TimeBase

P0 = 1_700_000_000 // 120 * 120
FS = 12_000


def test_default_engine_does_not_allocate_history_or_search():
    from ws_skim import processing
    from ws_skim.engine import Engine
    e = Engine(center_freq_mhz=50.260, calling_freq_mhz=50.260,
               sample_rate=48_000, fft_size=2048)
    e.use_blocks = False
    e.source_mode = "radio"
    assert e.average_modes == () and e._history is None
    e._chunk_rx_wall = time.time()
    processing.process_iq_data(e, (np.random.default_rng(0).standard_normal(4096)
                                   + 1j * np.random.default_rng(1).standard_normal(4096)
                                   ).astype(np.complex64), 0, 0)
    assert e._history is None
    ad.maybe_dispatch_averaging(e)
    assert e._history is None and getattr(e, "_average_result", None) is None


def test_setting_average_modes_allocates_the_11_minute_ring():
    from ws_skim.engine import Engine
    e = Engine(center_freq_mhz=50.260, calling_freq_mhz=50.260,
               sample_rate=48_000, fft_size=2048)
    e.use_blocks = False
    e.average_modes = ("Q65-60A",)
    ad.maybe_dispatch_averaging(e)          # no timebase anchor yet: still allocates
    assert e._history is not None
    assert e._history.seconds >= 660
    assert e._history.nbytes == hr.memory_bytes(48_000)
    e.average_modes = ()
    ad.maybe_dispatch_averaging(e)
    assert e._history is None


def _stub(mode="Q65-30A", fs=FS):
    tb = TimeBase(fs, period_secs=modes.get(mode).period_s)
    tb.mark_period_start(sample=0, wall=P0)
    hist = hr.HistoryRing(fs, hr.AVERAGING_HISTORY_S, start_sample=0)
    return SimpleNamespace(
        sample_rate=fs, average_modes=(mode,), timebase=tb,
        _iq_abs_sample=0, _history=hist, _history_modes=(mode,),
        _background_stopping=False, _average_busy=False,
        _average_router=None, _average_results={}, _average_result=None,
        _average_last_k={},
    )


def _write_period(eng, mode, audio_or_iq, p0, utc_offset=0.0):
    """Write one period of IQ starting at sample for ``p0``."""
    fs = eng.sample_rate
    s0 = int(round((p0 - P0) * fs))
    # If the ring is empty and s0 != 0, write() starts there.
    n = audio_or_iq.size
    for i in range(0, n, 4096):
        eng._history.write(audio_or_iq[i:i + 4096], s0 + i, p0 + i / fs)
    eng._iq_abs_sample = max(eng._iq_abs_sample, s0 + n)


def test_hook_dispatches_a_due_period_and_records_candidates():
    """A strong Q65-30A tone is found once the period has ended plus TAIL."""
    from tests.test_sync_tone import _iq
    mode, f0 = "Q65-30A", 1500.0
    eng = _stub(mode)
    x = _iq(mode, -16, f0, np.random.default_rng(1), fs=FS)
    _write_period(eng, mode, x, P0)
    # Not yet: still inside the tail.
    eng._iq_abs_sample = int((30 + 1) * FS)
    ad.maybe_dispatch_averaging(eng)
    time.sleep(0.05)
    assert eng._average_result is None
    # Past the tail: period 0 is due (k = floor((32-2)/30)-1 = 0).
    eng._iq_abs_sample = int((30 + ad.TAIL_S + 0.5) * FS)
    # Re-anchor so utc_at tracks the sample counter from P0.
    ad.maybe_dispatch_averaging(eng)
    deadline = time.monotonic() + 8
    while eng._average_busy and time.monotonic() < deadline:
        time.sleep(0.05)
    rec = eng._average_result
    assert rec is not None and rec["mode"] == mode
    assert any(abs(c.freq_hz - f0) < 15 for c in rec["candidates"])


def _find_fork_jt9():
    from pathlib import Path
    from ws_skim.decode.msk144_detection import find_jt9
    for p in ("/workspace/jt9-pkg/root/usr/bin/jt9", find_jt9()):
        if p and Path(p).is_file() and (Path(p).parent / "q65code").is_file():
            return p
    return None


JT9 = _find_fork_jt9()


@pytest.mark.skipif(JT9 is None, reason="fork jt9 with q65code not installed")
def test_detect_router_jt9_end_to_end():
    """A weak Q65-30A in the history ring is detected, averaged, and decoded."""
    import _router_synth as synth
    from ws_skim.decode import decoder_router as dr
    from ws_skim.dsp.sync_tone import detect

    mode, f0, snr, fs = "Q65-30A", 7_270.0, -20.0, 48_000
    m = modes.get(mode)
    cand0 = hr.candidate_at(mode, f0, 1.0)
    it = synth.tones(JT9, "Q65")
    rng = np.random.default_rng(3)
    ring = hr.HistoryRing(fs, hr.AVERAGING_HISTORY_S)
    # Same construction as test_history_ring: USB audio upconverted to IQ.
    from tests.test_history_ring import _analytic_iq
    t_start = P0 - 8 * m.period_s
    a = int((t_start - P0) * fs)
    last = None
    for k in range(9):
        p = t_start + m.period_s * k
        period_snr = snr if k % 2 == 0 else -60
        audio = synth.period(mode, it, period_snr, cand0.audio_hz, rng)
        last = audio
        iq = _analytic_iq(audio, cand0.key, fs)
        for i in range(0, iq.size, 24_000):
            ring.write(iq[i:i + 24_000], a + i, p + i / fs)
        a += iq.size
    # Detect on the last (P0) period of wideband IQ.
    s0 = ring.sample_at(P0)
    iq_p = ring.read(s0, int(m.period_s * fs))
    hits = [c for c in detect(iq_p, fs, mode) if abs(c.freq_hz - f0) < 30]
    assert hits, "detector should find the -20 dB Q65-30A"
    src = hr.BufferAudioSource(ring)
    rcands = [hr.candidate_at(mode, c.freq_hz, c.score) for c in hits]
    out = dr.DecoderRouter(jt9_path=JT9).decode_period(rcands, src, P0)
    msgs = [o for o in out if o.message == "K1ABC W9XYZ EN37" and o.period_start_utc == P0]
    assert msgs, "router should decode the Q65-30A from the detected frequency"
    assert last is not None


def _jt4_jt9():
    from pathlib import Path
    return JT9 if JT9 and (Path(JT9).parent / "jt4code").is_file() else None


@pytest.mark.skipif(_jt4_jt9() is None, reason="fork jt9 with jt4code not installed")
def test_detect_router_jt9_end_to_end_jt4():
    """A weak JT4A in the history ring is found by the JT4 detector, then
    decoded by jt9 from the audio at the detected tone-0 frequency."""
    import _router_synth as synth
    from tests.test_history_ring import _analytic_iq
    from ws_skim.decode import decoder_router as dr
    from ws_skim.dsp.sync_tone import detect

    mode, f0, snr, fs = "JT4A", 7_270.0, -24.0, 48_000
    m = modes.get(mode)
    cand0 = hr.candidate_at(mode, f0, 1.0)
    it = synth.tones(JT9, "JT4")
    rng = np.random.default_rng(5)
    ring = hr.HistoryRing(fs, hr.AVERAGING_HISTORY_S)
    t_start = P0 - 3 * m.period_s
    a = int((t_start - P0) * fs)
    for k in range(4):                                  # four 60 s periods, last at P0
        p = t_start + m.period_s * k
        iq = _analytic_iq(synth.period(mode, it, snr, cand0.audio_hz, rng), cand0.key, fs)
        for i in range(0, iq.size, 24_000):
            ring.write(iq[i:i + 24_000], a + i, p + i / fs)
        a += iq.size
    src = hr.BufferAudioSource(ring)
    router = dr.DecoderRouter(jt9_path=_jt4_jt9())
    found, detected = [], 0
    for k in range(4):                                  # detect, then decode, period by period
        p0 = t_start + m.period_s * k
        iq_p = ring.read(ring.sample_at(p0), int(m.period_s * fs))
        hits = [c for c in detect(iq_p, fs, mode) if abs(c.freq_hz - f0) < 15]
        if not hits:                                    # near the 50 % point: skip, as live
            continue
        detected += 1
        rc = [hr.candidate_at(mode, c.freq_hz, c.score) for c in hits]
        found += [o for o in router.decode_period(rc, src, p0)
                  if o.message == "K1ABC W9XYZ EN37"]
    assert detected >= 3, f"detector found the {snr:.0f} dB JT4A in only {detected} of 4 periods"
    assert found, "router should decode the JT4A (averaged if no single period does)"
    assert abs(found[-1].audio_hz - cand0.audio_hz) < 15


def test_counts_follow_each_published_period_and_drop_when_cleared():
    from ws_skim.engine import Engine
    e = Engine(center_freq_mhz=144.174, calling_freq_mhz=144.174,
               sample_rate=48_000, fft_size=2048)
    e.use_blocks = False
    e.set_average_modes(("Q65-60", "JT4"), {"Q65": "A", "JT4": "F"})
    assert ad.counts(e) == [
        ad.ModeCounts("Q65-60A"),
        ad.ModeCounts("JT4F"),
    ]
    ad._publish(e, "Q65-60A", ["x", "y"], ["a", "b", "c", "d"], P0, 0.1, 1.0)
    ad._publish(e, "JT4F", [], ["a"], P0, 0.1, 1.0)
    ad._publish(e, "Q65-60A", ["z"], ["a", "b"], P0 + 60, 0.1, 1.0)
    got = {c.mode: c for c in ad.counts(e)}
    assert got["Q65-60A"] == ad.ModeCounts("Q65-60A", 2, 1, 6, 3, 2)
    assert got["JT4F"] == ad.ModeCounts("JT4F", 1, 0, 1, 0, 1)
    # Dropping a mode forgets its running counts; the other mode stays.
    e.set_average_modes(("JT4",))
    assert ad.counts(e) == [ad.ModeCounts("JT4F", 1, 0, 1, 0, 1)]
    e.set_average_modes(())
    assert ad.counts(e) == []
    assert getattr(e, "_average_count_log", {}) == {}
