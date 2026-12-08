"""DecoderRouter: jt9 commands, output parsing, averaging policy, and (when the
fork's jt9 is on this machine) real decodes of synthetic Q65 / JT65 / JT4."""
from __future__ import annotations

import os
import threading
from pathlib import Path

import numpy as np
import pytest

from ws_skim.decode import decoder_router as dr
from ws_skim.decode import modes

# An even UTC minute: 2023-11-14 22:12:00.
P0 = 1_700_000_000 // 120 * 120


# ── names, commands, parsing ─────────────────────────────────────────────

def test_wav_names_follow_wsjtx():
    assert dr.wav_name(P0, 60) == "231114_2212.wav"
    assert dr.wav_name(P0 + 30, 30) == "231114_221230.wav"
    assert dr.wav_name(P0 + 15.0004, 15) == "231114_221215.wav"


def test_jt9_command_single_and_average(tmp_path):
    m = modes.get("Q65-60B")
    f = [tmp_path / "a.wav", tmp_path / "b.wav"]
    single = dr.jt9_command("jt9", m, 1500.4, f[:1], tmp_path, depth=3)
    assert single[:8] == ["jt9", "-3", "-p", "60", "-b", "B", "-d", "3"]
    assert single[single.index("-f") + 1] == "1500"
    assert single[single.index("-F") + 1] == str(m.default_tolerance_hz)
    avg = dr.jt9_command("jt9", m, 1500, f, tmp_path, depth=3, average=True)
    assert avg[avg.index("-d") + 1] == "19"
    assert avg[-2:] == [str(x) for x in f]
    jt4 = dr.jt9_command("jt9", modes.get("JT4G"), 800, f, tmp_path, average=True, tolerance_hz=75)
    assert jt4[:6] == ["jt9", "-4", "-p", "60", "-b", "G"]
    assert jt4[jt4.index("-F") + 1] == "75"


# Real jt9 lines keep their trailing blanks (shown up to the |).
SAMPLE = "\n".join(line.rstrip("|") for line in [
    '0000 -21 -0.0 1000 $*                           |',
    '<DecodeFinished>   0   0        0|',
    '0004 -19 -0.0 1000 $* K1ABC W9XYZ EN37       f3 |',
    '0004 -19 -0.0 1000 $*                           |',
    '<DecodeFinished>   0   1        0|',
    '000100 -25  0.1 1500 :  K1ABC W9XYZ EN37                      q05|',
    '<DecodeFinished>   0   1     2000|',
    '**** -24  0.0 1270 #  K1ABC W9XYZ EN37          |',
    '0008 -24  0.0 1270 #  CQ W9XYZ EN37             |',
    '<DecodeFinished>   0   1        0|',
    '0010 -15  0.2 1520 :  W9XYZ K1ABC FN42                        q3 |',
    '<DecodeFinished>   0   1        0|',
])


def test_parse_blocks_flags_and_empty_lines():
    blocks = dr.parse_jt9_output(SAMPLE)
    assert len(blocks) == 5
    assert blocks[0] == []                                   # sync-only line dropped
    assert blocks[1] == [(-19, -0.0, 1000, "K1ABC W9XYZ EN37", 0, 3)]
    assert blocks[2] == [(-25, 0.1, 1500, "K1ABC W9XYZ EN37", 0, 5)]
    assert [d[3] for d in blocks[3]] == ["K1ABC W9XYZ EN37", "CQ W9XYZ EN37"]
    assert blocks[3][0][5] is None                           # JT65 prints no count
    assert blocks[4] == [(-15, 0.2, 1520, "W9XYZ K1ABC FN42", 3, 1)]


def test_wav_files_written_with_one_gain(tmp_path):
    import wave
    a = np.ones(100, np.float32)
    b = 3 * np.ones(100, np.float32)
    s = dr.common_scale([a, b])
    dr.write_wav(tmp_path / "a.wav", a, s)
    dr.write_wav(tmp_path / "b.wav", b, s)
    with wave.open(str(tmp_path / "a.wav")) as wa, wave.open(str(tmp_path / "b.wav")) as wb:
        assert wa.getframerate() == 12000 and wa.getsampwidth() == 2
        xa = np.frombuffer(wa.readframes(100), "<i2")
        xb = np.frombuffer(wb.readframes(100), "<i2")
    assert xb[0] == pytest.approx(3 * xa[0], abs=2)


def test_fit_period_pads_and_trims():
    m = modes.get("Q65-15A")
    assert dr.fit_period(np.ones(10), m).shape == (15 * 12000,)
    assert dr.fit_period(np.ones(20 * 12000), m).shape == (15 * 12000,)


# ── policy, with a fake jt9 ──────────────────────────────────────────────

class FakeRunner:
    """Decodes a candidate when its audio_hz is in ``single_ok`` (single run)
    or ``avg_ok`` (averaged run).  Records every call."""

    def __init__(self, single_ok=(), avg_ok=()):
        self.single_ok, self.avg_ok = set(single_ok), set(avg_ok)
        self.calls = []
        self.lock = threading.Lock()
        self.active = 0
        self.max_active = 0

    def run(self, mode, audio_hz, periods, depth, average, tolerance_hz=None):
        with self.lock:
            self.calls.append((mode.name, audio_hz, [p for p, _ in periods], depth, average))
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            ok = audio_hz in (self.avg_ok if average else self.single_ok)
            blocks = [[] for _ in periods]
            if ok:
                blocks[-1].append((-25, 0.1, int(audio_hz), f"MSG {audio_hz:g}", 0,
                                   len(periods) if average else 1))
            return blocks
        finally:
            with self.lock:
                self.active -= 1


def audio_all(c, p):
    return np.zeros(10, np.float32)


def test_single_success_skips_average():
    fr = FakeRunner(single_ok={1000})
    r = dr.DecoderRouter(fr, workers=2)
    out = r.decode_period([dr.Candidate("JT65A", 1000)], audio_all, P0)
    assert [o.message for o in out] == ["MSG 1000"]
    assert not out[0].averaged and out[0].n_avg == 1
    assert len(fr.calls) == 1 and fr.calls[0][4] is False and fr.calls[0][3] == 3


def test_average_uses_last_five_same_parity_periods():
    fr = FakeRunner(avg_ok={1000})
    r = dr.DecoderRouter(fr, workers=2)
    out = r.decode_period([dr.Candidate("JT4A", 1000)], audio_all, P0)
    avg = [c for c in fr.calls if c[4]]
    assert len(avg) == 1
    assert avg[0][2] == [P0 - 480, P0 - 360, P0 - 240, P0 - 120, P0]   # oldest first
    assert out[0].averaged and out[0].n_avg == 5 and out[0].period_start_utc == P0
    fr30 = FakeRunner()
    dr.DecoderRouter(fr30).decode_period([dr.Candidate("Q65-30A", 1500, 1)], audio_all, P0)
    assert [c for c in fr30.calls if c[4]][0][2] == [P0 - 240, P0 - 180, P0 - 120, P0 - 60, P0]


def test_average_policy_all_jt65_jt4_top_two_q65():
    fr = FakeRunner()
    cands = [dr.Candidate("JT65A", 700, 0.1), dr.Candidate("JT4B", 800, 0.2),
             dr.Candidate("JT65B", 900, 0.3),
             dr.Candidate("Q65-60A", 1000, 1.0), dr.Candidate("Q65-60A", 1100, 5.0),
             dr.Candidate("Q65-30B", 1200, 3.0), dr.Candidate("FT8", 1300, 9.0)]
    dr.DecoderRouter(fr, workers=4).decode_period(cands, audio_all, P0)
    singles = sorted(c[1] for c in fr.calls if not c[4])
    averaged = sorted(c[1] for c in fr.calls if c[4])
    assert singles == [700, 800, 900, 1000, 1100, 1200, 1300]
    assert averaged == [700, 800, 900, 1100, 1200]           # Q65 1000 (lowest) and FT8 skipped


def test_missing_history_and_too_short():
    fr = FakeRunner(avg_ok={1000})
    have = {P0, P0 - 240}
    r = dr.DecoderRouter(fr)
    out = r.decode_period([dr.Candidate("JT65A", 1000)], lambda c, p: audio_all(c, p) if p in have else None, P0)
    assert [c[2] for c in fr.calls if c[4]] == [[P0 - 240, P0]]
    assert out and out[0].n_avg == 2
    fr2 = FakeRunner(avg_ok={1000})
    out2 = dr.DecoderRouter(fr2).decode_period(
        [dr.Candidate("JT65A", 1000)], lambda c, p: audio_all(c, p) if p == P0 else None, P0)
    assert out2 == [] and not [c for c in fr2.calls if c[4]]
    fr3 = FakeRunner()
    assert dr.DecoderRouter(fr3).decode_period(
        [dr.Candidate("JT65A", 1000)], lambda c, p: None, P0) == [] and fr3.calls == []


def test_average_off_and_q65_cap_settable():
    fr = FakeRunner()
    dr.DecoderRouter(fr, average=False).decode_period([dr.Candidate("JT65A", 1)], audio_all, P0)
    assert not [c for c in fr.calls if c[4]]
    fr = FakeRunner()
    cands = [dr.Candidate("Q65-60A", f, f) for f in (1, 2, 3)]
    dr.DecoderRouter(fr, q65_average_max=1).decode_period(cands, audio_all, P0)
    assert [c[1] for c in fr.calls if c[4]] == [3]


def test_each_message_once_at_newest_decode():
    class Dup(FakeRunner):
        def run(self, mode, audio_hz, periods, depth, average, tolerance_hz=None):
            return [[(-20, 0.0, 1000, "CQ K1ABC FN42", 0, None)]] * len(periods)
    r = dr.DecoderRouter(Dup())
    cands = [dr.Candidate("JT65A", 1000), dr.Candidate("JT65A", 1003)]
    out = r.decode_period(cands, audio_all, P0)
    assert [(o.message, o.period_start_utc) for o in out] == [("CQ K1ABC FN42", P0)]
    assert r.decode_period(cands, audio_all, P0) == []          # already reported
    later = r.decode_period(cands, audio_all, P0 + 120)
    assert [o.period_start_utc for o in later] == [P0 + 120]    # newer period: reported
    r.forget()
    assert len(r.decode_period(cands, audio_all, P0)) == 1


def test_older_period_duplicates_suppressed():
    class Newest(FakeRunner):
        """Averaged run decodes the message in the 2nd and 4th of 5 files."""
        def run(self, mode, audio_hz, periods, depth, average, tolerance_hz=None):
            blocks = [[] for _ in periods]
            if average:
                blocks[1].append((-27, 0.0, 1000, "K1ABC W9XYZ EN37", 0, None))
                blocks[3].append((-26, 0.0, 1000, "K1ABC W9XYZ EN37", 0, None))
            return blocks
    r = dr.DecoderRouter(Newest())
    out = r.decode_period([dr.Candidate("JT4A", 1000)], audio_all, P0)
    assert [(o.period_start_utc, o.n_avg) for o in out] == [(P0 - 120, 4)]
    # Next same-parity period: the newest hit is now P0 (4th file), newer
    # than the one reported, so it is reported; a repeat of the call is not.
    nxt = r.decode_period([dr.Candidate("JT4A", 1000)], audio_all, P0 + 120)
    assert [o.period_start_utc for o in nxt] == [P0]
    assert r.decode_period([dr.Candidate("JT4A", 1000)], audio_all, P0 + 120) == []


def test_single_beats_average_in_same_period():
    class Both(FakeRunner):
        def run(self, mode, audio_hz, periods, depth, average, tolerance_hz=None):
            if average:
                return [[] for _ in periods[:-1]] + [[(-24, 0.0, 1000, "CQ W9XYZ EN37", 0, 5)]]
            return [[(-26, 0.0, 1000, "CQ W9XYZ EN37", 0, 1)]] if audio_hz == 1000 else [[]]
    out = dr.DecoderRouter(Both()).decode_period(
        [dr.Candidate("JT65A", 1000), dr.Candidate("JT65A", 1500)], audio_all, P0)
    assert len(out) == 1 and not out[0].averaged


def test_workers_capped_at_half_the_cores():
    half = max(1, (os.cpu_count() or 2) // 2)
    assert dr.default_workers() == half
    assert dr.DecoderRouter(FakeRunner(), workers=10_000).workers == half
    assert dr.DecoderRouter(FakeRunner(), workers=1).workers == 1


def test_runner_handles_missing_binary(tmp_path):
    runner = dr.Jt9Runner(str(tmp_path / "no-jt9"))
    m = modes.get("JT65A")
    assert runner.run(m, 1000, [(P0, np.zeros(60 * 12000))], 3, False) == []


# ── real jt9 (skipped when the fork's jt9 and its tone tools are absent) ─

def _find_fork_jt9() -> str | None:
    from ws_skim.decode.msk144_detection import find_jt9
    for p in ("/workspace/jt9-pkg/root/usr/bin/jt9", find_jt9()):
        if p and Path(p).is_file() and (Path(p).parent / "q65code").is_file() \
                and (Path(p).parent / "jt65code").is_file() and (Path(p).parent / "jt4code").is_file():
            return p
    return None


JT9 = _find_fork_jt9()
needs_jt9 = pytest.mark.skipif(JT9 is None, reason="fork jt9 with q65code/jt65code/jt4code not installed")


def _run(mode, snr, f0, seed, average=True):
    import _router_synth as synth
    m = modes.get(mode)
    it = synth.tones(JT9, m.family)
    rng = np.random.default_rng(seed)
    router = dr.DecoderRouter(jt9_path=JT9, average=average)
    starts = router.average_period_starts(m, P0)
    audio = {p: synth.period(mode, it, snr, f0, rng) for p in starts}
    return router.decode_period([dr.Candidate(mode, f0, 1.0)], lambda c, p: audio.get(p), P0)


def _at_p0(out):
    return [o for o in out if o.period_start_utc == P0 and o.message == "K1ABC W9XYZ EN37"]


@needs_jt9
@pytest.mark.parametrize("mode,f0", [("Q65-30A", 1500), ("JT65A", 1270), ("JT4A", 1000)])
def test_real_jt9_single_period(mode, f0):
    hit = _at_p0(_run(mode, -18, f0, seed=7))
    assert hit and not hit[0].averaged and hit[0].mode == mode


@needs_jt9
@pytest.mark.parametrize("mode,snr,f0,seed", [
    ("JT65A", -27, 1270, 0),      # single-period 50% point is -24.6 dB
    ("JT4A", -26, 1000, 1),       # -24.6 dB
    ("Q65-30A", -24.5, 1500, 3),  # -24.6 dB; averaging gains ~1 dB
])
def test_real_jt9_short_average_recovers_weak_signal(mode, snr, f0, seed):
    hit = _at_p0(_run(mode, snr, f0, seed))
    assert hit, "average of 5 same-parity periods should decode"
    assert hit[0].averaged and hit[0].n_avg > 1
