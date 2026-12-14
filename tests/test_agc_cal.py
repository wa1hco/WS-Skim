"""Receive level of WS Skim's own Flex slice for WSJT-X (flexclient/agc_cal.py).

AGC off on WS Skim's slice and the level moved until WSJT-X's input meter
reads about 20 dB on the noise (the quiet gap between FT8 periods), within
+/-3 dB, with headroom for the busy peaks.  Starts from the level the slice has and falls back to keeping it,
when there is nothing to measure, and only ever changes WS Skim's own slice.
"""
from __future__ import annotations

import logging
import math

import numpy as np
import pytest

from flexclient import agc_cal
from flexclient.agc_cal import (
    CalibrationCancelled, Levels, find_level, make_measure, measure_levels, meter_db,
)
from flexclient.client import FlexDAXIQ
from tests.test_flex_owned_pan import FakeRadio, OP_SLICE, _owned, _touches_operator

RATE = agc_cal.AUDIO_RATE


# ── WSJT-X's meter ────────────────────────────────────────────────────────────

def test_meter_is_10log10_of_mean_square_of_16_bit_values():
    # lib/symspec.f90: pxdb = 10*log10(sum(id2**2)/n), id2 = 16-bit values
    x = np.full(1000, 100 / 32768.0)                  # 16-bit value 100 everywhere
    assert meter_db(x) == pytest.approx(10 * math.log10(100.0 ** 2))   # 40 dB
    rms10 = np.random.default_rng(0).normal(0, 10 / 32768.0, 120000)   # rms 10 LSB
    assert meter_db(rms10) == pytest.approx(20.0, abs=0.05)            # the 20 dB target
    assert meter_db(np.zeros(10)) is None and meter_db(np.zeros(0)) is None


def _period(noise_rms_lsb, busy_rms_lsb=None, peak_lsb=None, seed=1, seconds=16.0):
    """16 s of audio: signals (busy) for 12.6 s of every 15 s, quiet gap after."""
    rng = np.random.default_rng(seed)
    n = int(seconds * RATE)
    x = rng.normal(0, noise_rms_lsb, n)
    if busy_rms_lsb:
        t = np.arange(n) / RATE
        busy = (t % 15.0) < 12.6
        x[busy] = rng.normal(0, busy_rms_lsb, int(busy.sum()))
    if peak_lsb:
        x[int(5.0 * RATE)] = peak_lsb
    return x / 32768.0


def test_levels_noise_is_the_quiet_gap_busy_is_the_loud_part():
    lv = measure_levels(_period(10.0, busy_rms_lsb=300.0))
    assert lv.noise_db == pytest.approx(20.0, abs=0.6)
    assert lv.busy_db == pytest.approx(20 * math.log10(300.0), abs=0.6)    # about 49.5 dB
    assert lv.peak_dbfs < -15


def test_levels_peak_is_dbfs_of_the_16_bit_samples():
    lv = measure_levels(_period(10.0, busy_rms_lsb=300.0, peak_lsb=23198.0))
    assert lv.peak_dbfs == pytest.approx(-3.0, abs=0.05)


def test_levels_none_for_silence_or_too_short():
    assert measure_levels(np.zeros(RATE * 16)) is None
    assert measure_levels(np.ones(100) * 0.01) is None


# ── simulated radio: the slice's audio vs its level ──────────────────────────

class SimSlice:
    """With AGC off the audio moves ``slope`` dB per level point; ``noise0`` is
    the noise meter reading at level 0, ``busy_above`` how far the busy part
    sits over the noise (dB), the peak ``crest`` dB over the busy part."""

    def __init__(self, noise0=5.0, slope=0.5, busy_above=40.0, crest=14.0, jitter=0.0, seed=2):
        self.noise0, self.slope, self.busy_above, self.crest = noise0, slope, busy_above, crest
        self.jitter = jitter
        self.rng = np.random.default_rng(seed)
        self.level = 0
        self.history = []

    def set(self, n):
        self.level = n
        self.history.append(n)
        return True

    def measure(self):
        j = float(self.rng.normal(0, self.jitter)) if self.jitter else 0.0
        noise = self.noise0 + self.slope * self.level + j
        busy = noise + self.busy_above
        # peak dBFS: busy meter dB (re 16-bit rms) + crest, minus 90.3 dB (full scale)
        return Levels(noise, busy, busy + self.crest - 90.31)


@pytest.mark.parametrize("noise0,slope", [(5.0, 0.5), (0.0, 0.3), (12.0, 1.0), (-5.0, 0.4), (8.0, 0.7)])
def test_level_converges_to_the_target_within_tolerance(noise0, slope):
    sim = SimSlice(noise0=noise0, slope=slope)
    r = find_level(sim.set, sim.measure)
    assert r.measured
    assert abs(r.levels.noise_db - 20.0) <= 3.0
    assert sim.level == r.level                       # the final level is the one applied
    assert len(r.steps) <= agc_cal.MAX_MEASUREMENTS


def test_starts_at_the_fallback_level_and_stops_when_already_in_range():
    sim = SimSlice(noise0=10.0, slope=0.5)            # level 20 reads 20.0 dB
    r = find_level(sim.set, sim.measure)
    assert sim.history == [20, 20] and r.level == 20 and len(r.steps) == 1


def test_jittery_reading_still_lands_in_range():
    sim = SimSlice(noise0=3.0, slope=0.6, jitter=1.0, seed=9)
    r = find_level(sim.set, sim.measure)
    assert r.measured and abs(r.levels.noise_db - 20.0) <= 3.0


def test_both_levels_are_logged(caplog):
    caplog.set_level(logging.INFO, logger="flexclient.agc_cal")
    sim = SimSlice()
    find_level(sim.set, sim.measure)
    msg = " ".join(r.getMessage() for r in caplog.records)
    assert "noise" in msg and "busy" in msg and "peak" in msg and "AGC off" in msg


def test_headroom_lowers_the_level_when_peaks_near_full_scale():
    # At level 20 the noise reads 20 dB, the busy part 60 dB and, with a crest
    # of 29.3 dB, the strongest sample sits at -1 dBFS: too close to clipping.
    sim = SimSlice(noise0=10.0, slope=0.5, busy_above=40.0, crest=29.3)
    sim.level = 20
    assert sim.measure().peak_dbfs == pytest.approx(-1.0, abs=0.1)
    sim = SimSlice(noise0=10.0, slope=0.5, busy_above=40.0, crest=29.3)
    r = find_level(sim.set, sim.measure)
    assert r.measured and r.headroom_lowered
    assert r.levels.peak_dbfs <= agc_cal.PEAK_LIMIT_DBFS
    assert r.levels.noise_db >= agc_cal.MIN_NOISE_DB
    assert r.level < 20 and sim.level == r.level


def test_headroom_never_sinks_the_noise_under_the_minimum():
    sim = SimSlice(noise0=10.0, slope=0.5, busy_above=60.0, crest=40.0)   # impossible
    r = find_level(sim.set, sim.measure)
    assert r.measured and r.levels.noise_db >= agc_cal.MIN_NOISE_DB
    assert "peaks reach" in r.reason


def test_no_headroom_step_when_peaks_are_fine():
    sim = SimSlice(noise0=10.0, slope=0.5, busy_above=40.0, crest=14.0)
    r = find_level(sim.set, sim.measure)
    assert not r.headroom_lowered and r.reason == ""


def test_no_audio_falls_back_to_agc_off_level_20():
    sim = SimSlice()
    r = find_level(sim.set, lambda: None)
    assert not r.measured and r.level == 20 and sim.level == 20
    assert "no audio" in r.reason and "AGC off, level 20" in r.summary()


def test_unreachable_target_falls_back_to_level_20():
    sim = SimSlice(noise0=60.0, slope=0.0)            # the level has no effect
    r = find_level(sim.set, sim.measure)
    assert not r.measured and r.level == 20 and sim.level == 20
    assert "could not bring the noise" in r.reason
    sim2 = SimSlice(noise0=-40.0, slope=0.2)          # even level 100 is too quiet
    r2 = find_level(sim2.set, sim2.measure)
    assert not r2.measured and sim2.level == 20


def test_refused_change_stops_without_more_commands():
    calls = []

    def refuse(n):
        calls.append(n)
        return False
    r = find_level(refuse, lambda: Levels(20.0, 60.0, -20.0))
    assert calls == [20] and not r.measured


def test_cancel_stops_and_sets_nothing_more():
    sim = SimSlice(noise0=0.0, slope=0.3)
    state = {"n": 0}

    def cancelled():
        state["n"] += 1
        return state["n"] > 3

    with pytest.raises(CalibrationCancelled):
        find_level(sim.set, sim.measure, cancelled=cancelled)
    done = len(sim.history)
    assert done <= 2


def test_make_measure_settles_then_captures_one_long_period():
    reads = []

    def read(sec):
        reads.append(sec)
        return _period(10.0, busy_rms_lsb=200.0, seconds=sec) if sec > 5 else np.zeros(1)
    lv = make_measure(read)()
    assert reads == [agc_cal.SETTLE_S, agc_cal.CAPTURE_S]
    assert agc_cal.CAPTURE_S > 15.0                   # always holds an FT8 gap
    assert lv.noise_db == pytest.approx(20.0, abs=0.7)


def test_make_measure_no_audio():
    assert make_measure(lambda s: None)() is None
    first = {"n": 0}

    def read(sec):
        first["n"] += 1
        return np.zeros(int(sec * RATE)) if first["n"] == 1 else None
    assert make_measure(read)() is None


# ── only WS Skim's own slice is ever changed ─────────────────────────────────

def _made(tmp_path):
    radio = FakeRadio()
    owned = _owned(radio, tmp_path)
    owned.create(7.074)
    return radio, owned


def test_agc_off_and_level_only_on_our_slice(tmp_path):
    radio, owned = _made(tmp_path)
    radio.cmds.clear()
    assert owned.set_agc_off()
    assert radio.cmds == [f"slice set {owned.slice_id} agc_mode=off"]
    assert owned.set_agc_level(22)
    assert radio.cmds[-1] == f"slice set {owned.slice_id} agc_off_level=22 agc_threshold=22"
    assert owned.slice_id != OP_SLICE
    assert radio.slices[OP_SLICE].get("agc_threshold") is None
    assert radio.slices[OP_SLICE].get("agc_mode") is None
    assert not _touches_operator(radio.cmds)
    assert owned.set_agc_level(250) and radio.cmds[-1].endswith("agc_threshold=100")
    assert owned.set_agc_level(-4) and radio.cmds[-1].endswith("agc_threshold=0")
    assert all(c.startswith(f"slice set {owned.slice_id} agc_") for c in radio.cmds)


def test_agc_guard_refuses_a_slice_that_is_not_ours(tmp_path):
    radio, owned = _made(tmp_path)
    radio.cmds.clear()
    owned.slice_id = OP_SLICE          # e.g. a stale id now used by the operator
    assert not owned.set_agc_off() and not owned.set_agc_level(22)
    assert radio.cmds == []


def test_agc_guard_refuses_on_empty_snapshot(tmp_path):
    radio, owned = _made(tmp_path)
    radio.cmds.clear()
    with owned.state.lock:
        owned.state.pans.clear()
    assert not owned.set_agc_off() and not owned.set_agc_level(22)
    assert radio.cmds == []


def test_agc_guard_without_a_slice():
    radio = FakeRadio()
    owned = _owned(radio)
    assert not owned.set_agc_off() and not owned.set_agc_level(22)
    assert radio.cmds == []


# ── logging ───────────────────────────────────────────────────────────────────

def test_slice_settings_logged_at_start_and_on_change(tmp_path, caplog):
    radio, owned = _made(tmp_path)
    caplog.set_level(logging.INFO, logger="flexclient.owned_pan")
    owned.log_slice_settings("start-up")
    lines = [r.getMessage() for r in caplog.records]
    assert any("WS Skim's" in m and "start-up" in m for m in lines)
    assert any("operator's" in m for m in lines)
    caplog.clear()
    n = owned.slice_id
    radio.emit(f"slice {n} agc_mode=med agc_threshold=71 filter_lo=100 filter_hi=3100 "
               f"dax=2 audio_level=0")
    msg = " ".join(r.getMessage() for r in caplog.records)
    assert "settings changed" in msg and "agc_threshold None→71" in msg
    assert "filter=100..3100 Hz" in msg and "dax=2" in msg and "audio_level=0" in msg
    caplog.clear()
    radio.emit(f"slice {OP_SLICE} agc_threshold=50")          # operator: not logged
    assert not any("settings changed" in r.getMessage() for r in caplog.records)




# ── the worker in FlexDAXIQ, end to end against the fake radio ───────────────

class SimTap:
    """DAX audio of the fake radio's slice: the noise follows agc_off_level."""

    def __init__(self, radio, slice_id, noise0=5.0, slope=0.5, busy_rms=None):
        self.radio, self.slice_id = radio, slice_id
        self.noise0, self.slope, self.busy_rms = noise0, slope, busy_rms
        self.closed = False
        self.seed = 11

    def read(self, sec):
        if sec <= 0:
            return np.zeros(0)
        lvl = int(self.radio.slices[self.slice_id].get("agc_off_level", 0))
        rms = 10 ** ((self.noise0 + self.slope * lvl) / 20.0)
        self.seed += 1
        return _period(rms, busy_rms_lsb=(self.busy_rms or rms * 40), seed=self.seed, seconds=sec)

    def close(self):
        self.closed = True


def _client(tmp_path):
    radio, owned = _made(tmp_path)
    c = FlexDAXIQ(own_pan=True)
    c.AGC_WAIT_DAX_S = 2.0
    c.owned = owned
    return c, radio, owned


def test_worker_sets_agc_off_then_the_level_from_slice_audio(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    c, radio, owned = _client(tmp_path)
    radio.emit(f"slice {owned.slice_id} dax=2 agc_mode=med agc_threshold=71")
    taps = []
    c.agc_audio_tap_factory = lambda letter: taps.append(SimTap(radio, owned.slice_id)) or taps[-1]
    c._agc_gen = 1
    radio.cmds.clear()
    c._agc_run(1)
    r = c.agc_result
    assert r.measured and abs(r.levels.noise_db - 20.0) <= 3.0
    assert radio.cmds[0] == f"slice set {owned.slice_id} agc_mode=off"      # AGC off first
    assert all(cmd.startswith(f"slice set {owned.slice_id} agc_") for cmd in radio.cmds)
    assert all(("agc_mode=off" in cmd or "agc_off_level=" in cmd) for cmd in radio.cmds)
    assert not _touches_operator(radio.cmds)
    assert radio.slices[owned.slice_id]["agc_off_level"] == str(r.level)
    assert taps[0].closed
    assert "AGC off" in c.agc_status and str(r.level) in c.agc_status
    log = " ".join(x.getMessage() for x in caplog.records)
    assert "before the receive level is set" in log and "agc_mode=med" in log     # settings before
    assert "after the receive level was set" in log and "agc_mode=off" in log      # and after


def test_worker_without_audio_sets_agc_off_level_20(tmp_path):
    c, radio, owned = _client(tmp_path)
    c.agc_audio_tap_factory = None
    c._agc_gen = 1
    radio.cmds.clear()
    c._agc_run(1)
    assert radio.cmds == [f"slice set {owned.slice_id} agc_mode=off",
                          f"slice set {owned.slice_id} agc_off_level=20 agc_threshold=20"]
    assert not c.agc_result.measured and c.agc_result.level == 20
    assert "could not measure" in c.agc_status


def test_worker_aborts_without_a_confirmed_slice(tmp_path):
    c, radio, owned = _client(tmp_path)
    with owned.state.lock:
        owned.state.pans.clear()                    # empty snapshot
    radio.cmds.clear()
    c._agc_gen = 1
    c._agc_run(1)
    assert radio.cmds == [] and c.agc_status == ""


def test_worker_turns_agc_off_even_when_the_slice_was_set_to_off_already(tmp_path):
    c, radio, owned = _client(tmp_path)
    radio.emit(f"slice {owned.slice_id} agc_mode=off agc_off_level=33")
    c._agc_gen = 1
    radio.cmds.clear()
    c._agc_run(1)
    assert radio.cmds[0] == f"slice set {owned.slice_id} agc_mode=off"


def test_band_change_restarts_calibration(tmp_path, monkeypatch):
    c, radio, owned = _client(tmp_path)
    started = []
    monkeypatch.setattr(c, "recalibrate_agc", lambda: started.append(1))
    owned.target_center_mhz = 7.074
    c._owned_want_center = 14.074
    c._owned_wake.set()
    import threading
    import time
    t = threading.Thread(target=c._owned_loop, daemon=True)
    t.start()
    for _ in range(50):
        if started:
            break
        time.sleep(0.05)
    c._owned_stop.set()
    c._owned_wake.set()
    t.join(2)
    assert started


# ── reading the slice audio (PipeWire / nDAX) ────────────────────────────────

class _SlowStream:
    """Delivers audio about 10x faster than real time, like a live source."""

    def __init__(self, data):
        self.data, self.pos = data, 0

    def read(self, n):
        import time
        time.sleep(n / 2 / RATE / 10)
        chunk = self.data[self.pos:self.pos + n]
        self.pos += n
        return chunk


class _FakeProc:
    def __init__(self, data):
        self.stdout = _SlowStream(data)
        self.terminated = False

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        return 0


def test_pipewire_tap_reads_and_closes():
    from ws_skim.sources import agc_audio
    x = (np.sin(np.arange(RATE * 20) * 0.1) * 1000).astype("<i2")
    procs = []

    def popen(cmd, **kw):
        procs.append(_FakeProc(x.tobytes()))
        return procs[-1]

    tap = agc_audio.PipeWireTap("flex.sliceB.rx", cmd=["parec"], popen=popen)
    tap.STALL_S = 0.5
    got = tap.read(0.5)
    assert got is not None and got.size == RATE // 2
    assert abs(float(np.max(np.abs(got))) - 1000 / 32768) < 1e-3
    tap.close()
    assert procs[0].terminated


def test_no_ndax_means_no_tap(monkeypatch):
    from ws_skim.sources import agc_audio
    from ws_skim.wsjtx import skim_wsjtx
    monkeypatch.setattr(skim_wsjtx, "find_helpers",
                        lambda letter: skim_wsjtx.Helpers(letter=letter))
    assert agc_audio.tap_for_letter("B") is None


def test_parec_command_only_reads_the_source(monkeypatch):
    from ws_skim.sources import agc_audio
    monkeypatch.setattr(agc_audio.shutil, "which", lambda n: "/usr/bin/" + n if n == "parec" else None)
    cmd = agc_audio._command("flex.sliceB.rx")
    assert cmd[0].endswith("parec") and "--device=flex.sliceB.rx" in cmd
    assert not any("volume" in c or "move" in c for c in cmd)





# ── AGC-T calibration and the slice dial do not fight ─────────────────────────

def test_band_change_calibrates_after_the_slice_is_on_the_new_dial():
    """The worker parks the slice on the new band's dial first; only then does
    the AGC-T search start, so it measures the audio WSJT-X will hear."""
    import threading
    import time
    from types import SimpleNamespace

    from flexclient.client import FlexDAXIQ
    from test_flex_owned_pan import FakeRadio, _owned
    from ws_skim.sources import flex_pan

    radio = FakeRadio()
    e = SimpleNamespace(mode="FT8", period_modes=("FT8", "FT4"), source_mode="radio",
                        _flex_own_pan=True, calling_freq_mhz=7.074, sample_rate=96000)
    o = _owned(radio)
    o.home_dial_mhz = flex_pan.home_dial_mhz(e)
    o.create(flex_pan.wanted_center_mhz(e, 96000))
    o.start_stream(96000)
    cl = FlexDAXIQ(own_pan=True)
    cl.owned = o
    cl._dax_setup = SimpleNamespace(pan_frequency_mhz=None, pan_bandwidth_hz=None)
    seen = []
    cl.recalibrate_agc = lambda: seen.append(
        (radio.slices[o.slice_id]["freq"], radio.pans[o.pan_id]["center"]))
    e.calling_freq_mhz = 14.074
    cl.set_home_dial(flex_pan.home_dial_mhz(e))
    cl.retune(flex_pan.wanted_center_mhz(e, 96000))
    t = threading.Thread(target=cl._owned_loop, daemon=True)
    t.start()
    time.sleep(1.2)
    cl._owned_stop.set()
    cl._owned_wake.set()
    t.join(3)
    assert len(seen) == 1
    slice_mhz, centre = seen[0]
    assert slice_mhz == pytest.approx(14.074) and centre == pytest.approx(14.071, abs=1e-4)
    # AGC-T is its own command on our slice; tuning never touches it and vice versa.
    assert not any("agc_threshold" in c for c in radio.cmds if c.startswith("slice tune"))


def test_mode_change_on_the_same_band_does_not_restart_the_calibration():
    from types import SimpleNamespace

    from flexclient.client import FlexDAXIQ
    from test_flex_owned_pan import FakeRadio, _owned
    radio = FakeRadio()
    o = _owned(radio)
    o.home_dial_mhz = 7.074
    o.create(7.0624)
    o.start_stream(96000)
    cl = FlexDAXIQ(own_pan=True)
    cl.owned = o
    cl._dax_setup = SimpleNamespace(pan_frequency_mhz=None, pan_bandwidth_hz=None)
    calls = []
    cl.recalibrate_agc = lambda: calls.append(1)
    cl.set_home_dial(7.0475)
    import threading
    import time
    t = threading.Thread(target=cl._owned_loop, daemon=True)
    t.start()
    time.sleep(1.2)
    cl._owned_stop.set()
    cl._owned_wake.set()
    t.join(3)
    assert calls == []
    assert radio.slices[o.slice_id]["freq"] == pytest.approx(7.0475)



# ── test.49: start from the slice's own level, bounded steps, silence ────────

def _jeff_slice():
    """Jeff's live data on 40 m: level 20 read 1.1 dB, his hand setting of 39
    read about 20 dB (1 dB per level point)."""
    return SimSlice(noise0=1.1 - 20.0, slope=1.0)


def test_starts_from_the_slices_current_level_and_stops_when_already_in_range():
    sim = _jeff_slice()
    r = find_level(sim.set, sim.measure, start=39, fallback=39)
    assert sim.history == [39, 39] and r.level == 39 and r.measured and len(r.steps) == 1
    assert abs(r.levels.noise_db - 20.0) <= 3.0


def test_from_20_the_search_reaches_jeffs_39_in_bounded_steps():
    sim = _jeff_slice()
    r = find_level(sim.set, sim.measure, start=20, fallback=20)
    assert r.measured and abs(r.levels.noise_db - 20.0) <= 3.0 and 37 <= r.level <= 41
    levels = [lvl for lvl, _ in r.steps]
    assert levels[0] == 20
    assert all(abs(b - a) <= agc_cal.MAX_STEP for a, b in zip(levels, levels[1:]))
    assert agc_cal.MAX_STEP == 10 and agc_cal.DEFAULT_SLOPE_DB == 1.0


def test_steps_never_exceed_ten_points_whatever_the_error():
    sim = SimSlice(noise0=-80.0, slope=0.4)                  # needs a long way up
    r = find_level(sim.set, sim.measure, start=0, fallback=0)
    levels = [lvl for lvl, _ in r.steps]
    assert all(abs(b - a) <= 10 for a, b in zip(levels, levels[1:]))


def test_no_audio_at_all_keeps_the_current_level_not_20():
    sim = SimSlice()
    r = find_level(sim.set, lambda: None, start=39, fallback=39)
    assert not r.measured and r.level == 39 and sim.level == 39
    assert "AGC off, level 39" in r.summary()


def test_audio_lost_after_a_step_keeps_the_estimated_level_not_20():
    sim = _jeff_slice()
    seq = [sim.measure, lambda: None]
    calls = []

    def measure():
        calls.append(sim.level)
        return seq[min(len(calls), 2) - 1]()
    r = find_level(sim.set, measure, start=20, fallback=20)
    assert not r.measured and r.level == sim.level == 30      # the bounded step the reading pointed to
    assert "no audio at level 30" in r.reason and "1.1 dB at level 20" in r.reason


def test_a_stretch_of_digital_silence_is_left_out_not_fatal():
    # Dec 7, 2026: the radio transmitted during the second capture; the slice's
    # audio is exactly 0 then, which used to make the whole capture "no audio".
    x = _period(10.0, busy_rms_lsb=300.0)
    x[int(2.0 * RATE):int(9.0 * RATE)] = 0.0                  # 7 s of silence
    lv = measure_levels(x)
    assert lv is not None and lv.silent_s == pytest.approx(7.0, abs=0.6)
    assert lv.noise_db == pytest.approx(20.0, abs=0.7)        # silence is not "the quiet gap"
    assert measure_levels(np.zeros(RATE * 16)) is None
    y = _period(10.0)
    y[RATE:] = 0.0                                            # only ~1 s of audio left
    assert measure_levels(y) is None


def test_make_measure_waits_for_a_transmission_and_repeats_an_overlapped_capture():
    st = {"tx": True, "waits": 0, "captures": 0}

    def transmitting():
        return st["tx"]

    def sleep(s):                       # the transmission ends after 3 half-seconds
        st["waits"] += 1
        if st["waits"] >= 3:
            st["tx"] = False

    def read(sec):
        if sec < 5:
            return np.zeros(1)
        st["captures"] += 1
        if st["captures"] == 1:
            st["tx"], st["waits"] = True, 0          # keyed during (and after) the first capture
        return _period(10.0, busy_rms_lsb=200.0, seconds=sec)

    lv = make_measure(read, transmitting=transmitting, sleep=sleep)()
    assert lv is not None and lv.noise_db == pytest.approx(20.0, abs=0.7)
    assert st["captures"] == 2                       # the overlapped capture was repeated


def test_make_measure_retries_a_stalled_capture_then_gives_up():
    n = {"captures": 0}

    def read(sec):
        if sec < 5:
            return np.zeros(1)
        n["captures"] += 1
        return None if n["captures"] == 1 else _period(10.0, seconds=sec)   # stalls once
    lv = make_measure(read)()
    assert lv is not None and n["captures"] == 2
    assert make_measure(lambda s: None)() is None
    assert make_measure(lambda s: np.zeros(int(s * RATE)))() is None       # silence every time


def test_worker_starts_from_the_slices_own_level(tmp_path):
    c, radio, owned = _client(tmp_path)
    radio.emit(f"slice {owned.slice_id} dax=2 agc_mode=off agc_threshold=25 agc_off_level=39")
    # the radio's noise at level 39 reads 20 dB
    c.agc_audio_tap_factory = lambda letter: SimTap(radio, owned.slice_id, noise0=-19.0, slope=1.0)
    c._agc_gen = 1
    radio.cmds.clear()
    c._agc_run(1)
    levels = [cmd for cmd in radio.cmds if "agc_off_level=" in cmd]
    assert levels[0].endswith("agc_off_level=39 agc_threshold=39")      # not 20
    assert c.agc_result.measured and c.agc_result.level == 39 and len(c.agc_result.steps) == 1


def test_worker_without_audio_keeps_the_slices_own_level(tmp_path):
    c, radio, owned = _client(tmp_path)
    radio.emit(f"slice {owned.slice_id} agc_mode=off agc_threshold=25 agc_off_level=39")
    c.agc_audio_tap_factory = None
    c._agc_gen = 1
    radio.cmds.clear()
    c._agc_run(1)
    assert radio.cmds == [f"slice set {owned.slice_id} agc_mode=off",
                          f"slice set {owned.slice_id} agc_off_level=39 agc_threshold=39"]
    assert c.agc_result.level == 39 and not c.agc_result.measured


def test_owned_pan_reports_transmitting_from_the_interlock(tmp_path):
    radio, owned = _made(tmp_path)
    with owned.state.lock:
        owned.state.interlock_state = "READY"
    assert not owned.radio_transmitting()
    with owned.state.lock:
        owned.state.interlock_state = "TRANSMITTING"
    assert owned.radio_transmitting()
    with owned.state.lock:
        owned.state.interlock_state = "RECEIVE"
    assert not owned.radio_transmitting()

# ── the last good level is applied at once ───────────────────────────────────

def test_band_key_and_saved_level_round_trip(tmp_path):
    f = tmp_path / "agc.json"
    assert agc_cal.band_key(50.2807) == "6m" and agc_cal.band_key(7.0721) == "40m"
    assert agc_cal.band_key(144.15) == "2m" and agc_cal.band_key(1296.1) == "1296"
    assert agc_cal.load_saved_level(f, "radio", 50.26) is None            # no file
    assert agc_cal.save_level(f, "radio", 50.26, 30, 21.7)
    assert agc_cal.save_level(f, "radio", 7.07, 41, 19.9)
    assert agc_cal.load_saved_level(f, "radio", 50.31) == 30             # same band
    assert agc_cal.load_saved_level(f, "radio", 7.074) == 41
    assert agc_cal.load_saved_level(f, "radio", 14.074) is None          # other band
    assert agc_cal.load_saved_level(f, "other radio", 50.26) is None
    f.write_text("not json")
    assert agc_cal.load_saved_level(f, "radio", 50.26) is None            # never raises
    assert agc_cal.save_level(f, "radio", 50.26, 25, 20.0)                # repairs it
    assert agc_cal.load_saved_level(f, "radio", 50.26) == 25


def test_worker_applies_the_saved_level_before_measuring(tmp_path):
    c, radio, owned = _client(tmp_path)
    store = tmp_path / "flex_agc_levels.json"
    c.agc_store_path = str(store)
    centre = owned.target_center_mhz or owned.reported_center_mhz
    agc_cal.save_level(store, owned.radio_key, centre, 30, 21.0)
    radio.emit(f"slice {owned.slice_id} dax=2 agc_mode=off agc_threshold=39 agc_off_level=45")
    seen = {}

    def factory(letter):
        # the first audio is asked for only now: the saved level must be on already
        seen["cmds"] = [cmd for cmd in radio.cmds if "agc_off_level=" in cmd]
        return SimTap(radio, owned.slice_id, noise0=-10.0, slope=1.0)   # 20 dB at level 30

    c.agc_audio_tap_factory = factory
    c._agc_gen = 1
    radio.cmds.clear()
    c._agc_run(1)
    assert seen["cmds"] == [f"slice set {owned.slice_id} agc_off_level=30 agc_threshold=30"]
    # it was still right: one reading, no stepping through other levels
    assert c.agc_result.measured and c.agc_result.level == 30 and len(c.agc_result.steps) == 1
    levels = [cmd for cmd in radio.cmds if "agc_off_level=" in cmd]
    assert all(cmd.endswith("agc_off_level=30 agc_threshold=30") for cmd in levels)


def test_a_saved_level_that_has_gone_wrong_is_corrected_in_the_background(tmp_path):
    c, radio, owned = _client(tmp_path)
    store = tmp_path / "flex_agc_levels.json"
    c.agc_store_path = str(store)
    centre = owned.target_center_mhz or owned.reported_center_mhz
    agc_cal.save_level(store, owned.radio_key, centre, 20, 12.0)         # was right once
    radio.emit(f"slice {owned.slice_id} dax=2 agc_mode=off agc_threshold=39 agc_off_level=45")
    c.agc_audio_tap_factory = lambda letter: SimTap(radio, owned.slice_id, noise0=-10.0, slope=1.0)
    c._agc_gen = 1
    radio.cmds.clear()
    c._agc_run(1)
    assert c.agc_result.measured and abs(c.agc_result.levels.noise_db - 20.0) <= 3.0
    assert agc_cal.load_saved_level(store, owned.radio_key, centre) == c.agc_result.level


def test_a_measured_level_is_remembered_but_a_fallback_is_not(tmp_path):
    c, radio, owned = _client(tmp_path)
    store = tmp_path / "flex_agc_levels.json"
    c.agc_store_path = str(store)
    centre = owned.target_center_mhz or owned.reported_center_mhz
    radio.emit(f"slice {owned.slice_id} agc_mode=off agc_threshold=25 agc_off_level=39")
    c.agc_audio_tap_factory = None                                    # nothing to measure
    c._agc_gen = 1
    c._agc_run(1)
    assert not c.agc_result.measured
    assert agc_cal.load_saved_level(store, owned.radio_key, centre) is None
    radio.emit(f"slice {owned.slice_id} dax=2 agc_mode=off agc_threshold=25 agc_off_level=39")
    c.agc_audio_tap_factory = lambda letter: SimTap(radio, owned.slice_id, noise0=-19.0, slope=1.0)
    c._agc_gen = 2
    c._agc_run(2)
    assert agc_cal.load_saved_level(store, owned.radio_key, centre) == 39


def test_the_store_sits_beside_the_owned_pan_record():
    import os
    c = FlexDAXIQ(own_pan=True, owned_store_path=os.path.join("cfg", "flex_owned_pan.json"))
    assert c.agc_store_path == os.path.join("cfg", "flex_agc_levels.json")
    assert FlexDAXIQ(own_pan=True).agc_store_path is None

