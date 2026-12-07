# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""MSK144 alongside FT8/FT4 on one 96 kHz receiver (Mode menu).

On 6 m the MSK144 (50.260), FT8 (50.313) and FT4 (50.318) frequencies span
about 60 kHz, so one 96 kHz receiver holds all three.  FT8 and FT4 keep the
whole stream, as before.  MSK144 gets its own 48 kHz slice
(:mod:`ws_skim.dsp.msk_subband`: shift, anti-alias low-pass, decimate by 2)
centred on its calling frequency, decoded by a second, bare
:class:`~ws_skim.engine.Engine` in MSK144 mode on its own thread — the same
pattern as receiver 2 and the extra KiwiSDR slots.  So the MSK144 detector,
channelizer and decoder run unchanged at 48 kHz and search only their own
sub-band (MSK144 operators keep to their segment), and the decodes join the
same Roster, Band Activity, WSJT-X UDP and PSKReporter with their true RF.

Pan layout (:func:`fit_center_mhz`): the receiver centre is picked so the
MSK144 slice (calling frequency ± :data:`~ws_skim.dsp.msk_subband.SLICE_HALF_KHZ`)
and every enabled FT8/FT4 dial section fit inside the searched part of the
band (± 0.45 × rate, as FT8/FT4 use).  Inside that range the centre (DC)
keeps clear of the FT8/FT4 sections first, then sits as far from the MSK144
calling frequency as possible (out at the slice edge, where the detector
already skips channels).  6 m: centre about 50.2807 MHz, MSK144 slice
50.238-50.282, FT8/FT4 at +32/+37 kHz.  2 m: MSK144 144.150 with FT4 144.170
and FT8 144.174.  1.25 m has no FT8/FT4 frequency.

When it cannot run (a 48 kHz receiver, a band without MSK144, or the
frequencies do not fit) FT8/FT4 carry on alone and :func:`note` says why in
plain text.  MSK144 picked on its own in the Mode menu still runs at 48 kHz
on the main engine, exactly as before.
"""
from __future__ import annotations

import logging
import queue
import threading
import time
from collections import deque
from dataclasses import dataclass

import numpy as np

from ..dsp import msk_subband
from ..sources import rates

log = logging.getLogger(__name__)

#: QSettings key of the Mode menu check mark.
SETTING_KEY = "msk144_alongside"
#: FT8/FT4 dial section width (kHz above the dial) kept inside the band.
FT_SUBBAND_KHZ = 3.2
#: Blocks waiting for the MSK144 thread before the oldest is dropped
#: (~10 s of 96 kHz IQ in typical 8192-sample blocks).
QUEUE_BLOCKS = 128

NEEDS_WIDE = ("MSK144 alongside FT8/FT4 needs a 96 kHz receiver: the Flex with "
              "\"WS Skim makes its own panadapter\" ticked, or an SDRplay radio "
              "through SDRconnect. FT8/FT4 carry on alone.")
NO_MSK_BAND = ("MSK144 alongside FT8/FT4 runs on 6 m and 2 m only; "
               "FT8/FT4 carry on alone on this band.")


def enabled(eng) -> bool:
    """The operator ticked Mode → MSK144 alongside FT8/FT4."""
    return bool(getattr(eng, "_msk144_alongside", False))


def usable_half_khz(rate: int) -> float:
    """Half of the IQ band kept for decoding, kHz (same rule as FT8/FT4)."""
    return 0.45 * float(rate) / 1000.0 - 0.5


def fit_center_mhz(msk_mhz: float, dials_mhz, rate: int,
                   step_khz: float = 0.1) -> float | None:
    """Receiver centre holding the MSK144 slice and every FT8/FT4 section.

    ``None`` when they cannot all fit at ``rate``.
    """
    half = usable_half_khz(rate)
    msk = float(msk_mhz)
    sl = msk_subband.SLICE_HALF_KHZ / 1000.0
    ft = [(float(d), float(d) + FT_SUBBAND_KHZ / 1000.0) for d in dials_mhz if d]
    ivs = [(msk - sl, msk + sl)] + ft
    lo = min(a for a, _ in ivs)
    hi = max(b for _, b in ivs)
    if (hi - lo) * 1000.0 > 2.0 * half + 1e-9:
        return None
    c_min = hi - half / 1000.0
    c_max = lo + half / 1000.0
    mid = (lo + hi) / 2.0
    n = max(1, int(round((c_max - c_min) * 1e6 / (step_khz * 1000.0))))
    cands = [c_min + (c_max - c_min) * i / n for i in range(n + 1)]

    def ft_clear_khz(c):
        if not ft:
            return 2.0
        return min(0.0 if a <= c <= b else min(abs(c - a), abs(c - b)) * 1000.0
                   for a, b in ft)

    def key(c):
        return (round(min(ft_clear_khz(c), 2.0), 3),
                round(min(abs(c - msk) * 1000.0, msk_subband.SLICE_HALF_KHZ), 3),
                -abs(c - mid))
    return round(max(cands, key=key), 6)


@dataclass(frozen=True)
class Plan:
    active: bool
    msk_mhz: float | None = None
    center_mhz: float | None = None
    note: str = ""


def _ft_dials(eng) -> list[float]:
    from ..sources.flex_pan import band_dials_mhz
    return list(band_dials_mhz(eng)[1])


def plan(eng, rate: int | None = None) -> Plan:
    """Whether MSK144 runs alongside FT8/FT4 at ``rate`` and where the centre goes."""
    if not enabled(eng):
        return Plan(False)
    from .ft8_engine import enabled_period_modes
    if not enabled_period_modes(eng):
        return Plan(False)              # MSK144 alone: the main engine runs it
    from ..gui.bands import msk144_band_for
    msk = msk144_band_for(getattr(eng, "calling_freq_mhz", None))
    dials = _ft_dials(eng) if msk is not None else []
    if msk is None or not dials:
        return Plan(False, note=NO_MSK_BAND)
    r = int(rate if rate is not None else getattr(eng, "sample_rate", rates.BASE_RATE))
    if r < rates.WIDE_RATE:
        return Plan(False, float(msk), note=NEEDS_WIDE)
    c = fit_center_mhz(msk, dials, r)
    if c is None:
        return Plan(False, float(msk), note=(
            f"MSK144 {msk:.3f} MHz and the FT8/FT4 frequencies do not fit in "
            f"{r // 1000} kHz on this band; FT8/FT4 carry on alone."))
    return Plan(True, float(msk), c)


def wanted_center_mhz(eng, rate: int) -> float | None:
    """Receiver centre for the alongside layout, or None when it is off."""
    p = plan(eng, rate)
    return p.center_mhz if p.active else None


def note(eng) -> str:
    """Plain-text status: what MSK144 alongside is doing, or why it is not."""
    if not enabled(eng):
        return ""
    comp = getattr(eng, "_msk_companion", None)
    p = plan(eng)
    if not p.active:
        return p.note
    if comp is not None and comp.out_of_band:
        return (f"MSK144 {p.msk_mhz:.3f} MHz is waiting for the receiver to "
                "move its centre.")
    return f"MSK144 {p.msk_mhz:.3f} MHz alongside FT8/FT4 (its own 48 kHz slice)."


# ── the MSK144 decoder that runs beside FT8/FT4 ───────────────────────────

class _Hidden:
    def isVisible(self) -> bool:            # noqa: N802 (Qt name)
        return False


_HIDDEN = _Hidden()


class _Follow:
    """Visible exactly when the named window of the main engine is.

    The MSK144 engine skips the sync surface (CPU heavy, display only) unless
    something is looking at it; this makes the main window's Sync Detection and
    Sync Candidate Map the ones looking.
    """

    def __init__(self, main, attr: str):
        self._main = main
        self._attr = attr

    def isVisible(self) -> bool:            # noqa: N802 (Qt name)
        w = getattr(self._main, self._attr, None)
        return bool(w is not None and w.isVisible())

#: Seconds of 96 kHz IQ the MSK144 thread may fall behind before the oldest is
#: dropped.  The Flex hands over 1024-sample blocks (about 10 ms) and a stall
#: of a second or two (start-up, a band change) must not lose any of it.
QUEUE_SECONDS = 20.0
#: The MSK144 engine is fed this many 48 kHz samples per call (0.1 s, so about
#: ten channelizer calls a second instead of one per radio block).  A multiple
#: of the channelizer's decimation (4) so batching never moves a sample.
BATCH_OUT = 4800
#: A block this far (s) from where the previous one ended starts a new batch.
GAP_S = 0.5
#: How often the ``[msk144]`` summary line is logged (seconds).
STATS_PERIOD_S = 60.0

_WARM_LOCK = threading.Lock()
_WARMED = False


def warm_up() -> float:
    """Load the numba kernels and start their thread pool; seconds taken (0 if done).

    The first MSK144 block otherwise pays for it: the cached channelizer and
    sync-correlator kernels load and numba starts one worker per core, about
    1.5 s during which the IQ queue used to overflow.  Runs the same kernels the
    MSK144 engine uses on throw-away state, so nothing live is touched and no
    decode is launched.  Safe to call from any thread, any number of times.
    """
    global _WARMED
    with _WARM_LOCK:
        if _WARMED:
            return 0.0
        t0 = time.monotonic()
        try:
            from ..dsp import channelizer as ch
            from . import msk144_spd
            rng = np.random.default_rng(0)
            taps = ch.design_channelizer_filter(msk_subband.OUT_RATE)
            st = ch.make_channelizer_state(ch.N_CHANNELS, taps, msk_subband.OUT_RATE)
            x = (rng.standard_normal(BATCH_OUT)
                 + 1j * rng.standard_normal(BATCH_OUT)).astype(np.complex64)
            for _ in range(2):              # takes PARALLEL_KERNEL_LOCK itself
                ch.apply_channelizer(x, st, lp_taps=taps)
            msk144_spd._sync_correlate_batch(
                np.zeros((ch.N_CHANNELS, msk144_spd.NSPM), dtype=np.complex64))
            msk144_spd._sync_correlate(np.zeros(msk144_spd.NSPM, dtype=np.complex64))
        except Exception:
            log.debug("MSK144 alongside: warm-up failed", exc_info=True)
        _WARMED = True
        dt = time.monotonic() - t0
        log.info("MSK144 alongside: kernels ready in %.1f s", dt)
        return dt


def warm_up_async() -> None:
    """Start :func:`warm_up` in the background (once)."""
    if _WARMED or _WARM_LOCK.locked():
        return
    threading.Thread(target=warm_up, name="msk144-warmup", daemon=True).start()


class MskCompanion:
    """A bare MSK144 Engine fed with the 48 kHz slice of a 96 kHz stream."""

    def __init__(self, main, msk_mhz: float, threaded: bool = True):
        from ..engine import Engine
        self.main = main
        self.msk_mhz = float(msk_mhz)
        self.dec = msk_subband.SliceDecimator()
        eng = Engine(center_freq_mhz=self.msk_mhz, calling_freq_mhz=self.msk_mhz,
                     sample_rate=msk_subband.OUT_RATE)
        eng.source_mode = getattr(main, "source_mode", "idle")
        # A bare engine never runs update_displays, so set the centre MSK144
        # decodes are reported against (radio_khz) here.
        eng.display_center_freq_mhz = self.msk_mhz
        eng._fast_graph_win = _HIDDEN
        eng._detect_win = _HIDDEN
        eng._sync_detect_win = _Follow(main, "_sync_detect_win")
        eng._cand_map_win = _Follow(main, "_cand_map_win")
        blanker = getattr(main, "_msk144_blanker", None)
        if blanker:
            try:
                eng.set_blanker(str(blanker))
            except Exception:
                log.debug("MSK144 alongside: blanker %r not available", blanker)
        self.engine = eng
        self.threaded = bool(threaded)
        self._q: queue.Queue = queue.Queue()
        self._q_samples = 0                 # 96 kHz samples waiting in _q
        self._q_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.dropped = 0
        self.errors = 0
        self.out_of_band = False
        self._last_center = None
        self.decode_times: deque = deque(maxlen=2000)
        # 48 kHz samples waiting to make a full batch: [array, wall of its first sample]
        self._pend: list[list] = []
        self._pend_n = 0
        # Detections: every jt9 launch leaves a marker (id -> marker dict).  The
        # engine clears its own list every 15 s; this keeps the last two periods
        # for the Fast Graph and the counts for the status line.
        self.marker_log: dict[int, dict] = {}
        self.detections = 0
        self._det_times: deque = deque(maxlen=5000)
        self._decoded_ids: set = set()      # markers a decoder read a message for
        self._result_ids: set = set()       # markers a decoder has finished with
        self._stats_t = time.monotonic()
        self._stats_prev = (0, 0, 0, 0)

    # ── lifecycle ──
    def start(self) -> None:
        if not self.threaded or (self._thread is not None and self._thread.is_alive()):
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._drain, name="msk144-alongside",
                                        daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout)
        self._thread = None
        try:
            self.engine.stop_background_workers(timeout_s=timeout)
        except Exception:
            log.debug("MSK144 alongside: stop error", exc_info=True)

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    # ── IQ ──
    def submit(self, samples, wall: float, center_mhz: float, rate: int) -> None:
        """Queue one block of the main receiver's IQ (any thread)."""
        item = (np.array(samples, dtype=np.complex64, copy=True), float(wall),
                float(center_mhz), int(rate))
        if not self.threaded:
            self.feed(*item)
            return
        n = int(item[0].shape[0])
        limit = int(QUEUE_SECONDS * max(1, int(rate)))
        with self._q_lock:
            self._q.put_nowait(item)
            self._q_samples += n
            while self._q_samples > limit:
                try:
                    old = self._q.get_nowait()
                except queue.Empty:
                    break
                self._q_samples -= int(old[0].shape[0])
                self.dropped += 1
                if self.dropped <= 3 or self.dropped % 100 == 0:
                    log.warning("MSK144 alongside is behind; dropped %d blocks",
                                self.dropped)

    def queued_seconds(self) -> float:
        return self._q_samples / float(msk_subband.IN_RATE)

    def feed(self, samples, wall: float, center_mhz: float, rate: int) -> None:
        """Cut the MSK144 slice out of one block and run the MSK144 engine on it.

        The slice is collected until :data:`BATCH_OUT` samples (0.1 s) are ready,
        then the engine gets them in one call.
        """
        if int(rate) != self.dec.in_rate:
            self._drop_pending()
            return                          # not a 96 kHz block: nothing to cut
        x = np.asarray(samples)
        if x.ndim == 2:
            x = x[:, 0]
        shift = (self.msk_mhz - float(center_mhz)) * 1e6
        limit = (usable_half_khz(rate) - msk_subband.SLICE_HALF_KHZ) * 1000.0 + 1.0
        if abs(shift) > limit:
            # The receiver has not reached the alongside centre yet.
            self.out_of_band = True
            self._drop_pending()
            return
        self.out_of_band = False
        if self._last_center is None or abs(self._last_center - center_mhz) > 1e-9:
            self._drop_pending()
            self.dec.set_shift(shift)
            self._last_center = float(center_mhz)
        y = self.dec.process(x)
        if y.shape[0] == 0:
            return
        w = float(wall) - self.dec.delay_s
        if self._pend:
            last, lw = self._pend[-1][0], self._pend[-1][1]
            if abs(w - (lw + last.shape[0] / float(msk_subband.OUT_RATE))) > GAP_S:
                self._drop_pending()        # IQ went missing: do not splice across it
        self._pend.append([y, w])
        self._pend_n += int(y.shape[0])
        while self._pend_n >= BATCH_OUT:
            chunk, w0 = self._take(BATCH_OUT)
            self._process(chunk, w0)
        self._tick()

    def _drop_pending(self) -> None:
        self._pend.clear()
        self._pend_n = 0

    def _take(self, n: int):
        """The first ``n`` pending samples and the wall time of the first."""
        w0 = self._pend[0][1]
        parts, need = [], n
        while need:
            arr, wl = self._pend[0]
            if arr.shape[0] <= need:
                parts.append(arr)
                self._pend.pop(0)
                need -= arr.shape[0]
            else:
                parts.append(arr[:need])
                self._pend[0] = [arr[need:], wl + need / float(msk_subband.OUT_RATE)]
                need = 0
        self._pend_n -= n
        return (parts[0] if len(parts) == 1 else np.concatenate(parts)), w0

    def _process(self, chunk, wall0: float) -> None:
        eng = self.engine
        eng._chunk_rx_wall = float(wall0)
        eng.process_iq_data(chunk, 0, 0)
        self.poll_markers()

    # ── detections ──
    def poll_markers(self) -> None:
        """Remember every marker the engine has made (called from the MSK144 thread)."""
        mk = getattr(self.engine, "_jt9_markers", None)
        if not mk:
            return
        for m in list(mk):
            if not isinstance(m, dict):
                continue
            mid = m.get("id")
            if mid is None or mid in self.marker_log:
                continue
            self.marker_log[mid] = m
            if m.get("outcome") != "suppressed":
                self.detections += 1
                self._det_times.append(time.monotonic())
        cur = int(getattr(self.engine, "_ch_snr_boundary", 0) or 0)
        for mid in [k for k, m in self.marker_log.items()
                    if int(m.get("boundary", cur) or 0) < cur - 1]:
            del self.marker_log[mid]

    def note_result(self, rec: dict) -> None:
        """A jt9/SPD result for a marker came back (GUI thread)."""
        m = self.marker_log.get(rec.get("marker_id", -1))
        outcome = rec.get("outcome", "decoded")
        decoded = outcome == "decoded" or bool(rec.get("decoded"))
        if m is not None:
            if decoded:
                m["decoded"] = True
                m["outcome"] = "decoded"
                m["decoder"] = rec.get("decoder", "jt9")
                m["message"] = rec.get("message")
                if rec.get("wav_path"):
                    m["wav_path"] = rec.get("wav_path")   # the saved ping, for the Analysis Window
            else:
                m["outcome"] = outcome
        mid = rec.get("marker_id", -1)
        self._result_ids.add(mid)
        if decoded:
            self._decoded_ids.add(mid)

    @property
    def decodes(self) -> int:
        return len(self._decoded_ids)

    @property
    def no_decodes(self) -> int:
        return len(self._result_ids - self._decoded_ids)

    def markers(self, boundary: int) -> list[dict]:
        """Markers of one 15-s period (``boundary`` = the engine's period number)."""
        return [m for m in list(self.marker_log.values())
                if int(m.get("boundary", -1) or -1) == int(boundary)
                and m.get("outcome") != "suppressed"]

    def detections_last_minute(self) -> int:
        """Detections (jt9 launches) in the last 60 s."""
        now = time.monotonic()
        while self._det_times and now - self._det_times[0] > 60.0:
            self._det_times.popleft()
        return len(self._det_times)

    def current_boundary(self) -> int:
        return int(getattr(self.engine, "_ch_snr_boundary", 0) or 0)

    def stats_line(self, seconds: float, prev) -> str:
        det, dec, nod, drp = self.detections, self.decodes, self.no_decodes, self.dropped
        pend = max(0, (det - prev[0]) - (dec - prev[1]) - (nod - prev[2]))
        return (f"[msk144] last {seconds:.0f} s: {det - prev[0]} detections, "
                f"{det - prev[0]} jt9 launches, {dec - prev[1]} decoded, "
                f"{nod - prev[2]} no decode ({pend} pending), "
                f"{drp - prev[3]} IQ blocks dropped (queue {self.queued_seconds():.1f} s)")

    def _tick(self) -> None:
        now = time.monotonic()
        if now - self._stats_t < STATS_PERIOD_S:
            return
        line = self.stats_line(now - self._stats_t, self._stats_prev)
        self._stats_t = now
        self._stats_prev = (self.detections, self.decodes, self.no_decodes, self.dropped)
        log.info("%s", line)

    def _drain(self) -> None:
        warm_up()                           # numba kernels and pool, before live IQ
        while not self._stop.is_set():
            try:
                item = self._q.get(timeout=0.5)
            except queue.Empty:
                self._tick()
                continue
            with self._q_lock:
                self._q_samples -= int(item[0].shape[0])
            try:
                self.feed(*item)
            except Exception as exc:
                self.errors += 1
                if self.errors <= 3 or self.errors % 100 == 0:
                    log.exception("MSK144 alongside: process error #%d: %s",
                                  self.errors, exc)
                time.sleep(0.05)


# ── wiring into the main engine ───────────────────────────────────────────

_LOCK = threading.RLock()
#: Re-check the plan this often from the IQ thread (seconds).
CHECK_S = 0.5


def reconcile(eng, threaded: bool = True) -> None:
    """Start, stop or move the MSK144 decoder to match the plan."""
    with _LOCK:
        p = plan(eng)
        comp = getattr(eng, "_msk_companion", None)
        if not p.active:
            if comp is not None:
                eng._msk_companion = None
                comp.stop()
                log.info("MSK144 alongside stopped")
            return
        if comp is not None and abs(comp.msk_mhz - p.msk_mhz) < 1e-9:
            return
        if threaded:
            warm_up_async()                 # load the kernels while the engine is built
        if comp is not None:
            comp.stop()
        comp = MskCompanion(eng, p.msk_mhz, threaded=threaded)
        comp.start()
        eng._msk_companion = comp
        log.info("MSK144 alongside started: %.3f MHz slice", p.msk_mhz)


def tap(eng, iq_samples) -> None:
    """Hand one block of the main receiver's IQ to MSK144 (IQ thread).

    No-op unless MSK144 alongside is ticked or its decoder is running.
    """
    comp = getattr(eng, "_msk_companion", None)
    if comp is None and not enabled(eng):
        return
    now = time.monotonic()
    if now - getattr(eng, "_msk_alongside_checked", 0.0) >= CHECK_S:
        eng._msk_alongside_checked = now
        try:
            reconcile(eng, threaded=getattr(eng, "_msk_alongside_threaded", True))
        except Exception:
            log.exception("MSK144 alongside: reconcile failed")
        comp = getattr(eng, "_msk_companion", None)
    if comp is None:
        return
    wall = getattr(eng, "_chunk_rx_wall", 0.0) or time.time()
    comp.submit(iq_samples, wall, float(eng.center_freq_mhz), int(eng.sample_rate))


def stop(eng) -> None:
    with _LOCK:
        comp = getattr(eng, "_msk_companion", None)
        eng._msk_companion = None
        if comp is not None:
            comp.stop()


def drain_decodes(main, handle) -> int:
    """Hand MSK144-alongside decodes to ``handle(rec, calling_mhz)`` (GUI thread)."""
    comp = getattr(main, "_msk_companion", None)
    if comp is None:
        return 0
    q = comp.engine._decode_queue
    n = 0
    while True:
        try:
            rec = q.get_nowait()
        except queue.Empty:
            break
        if not isinstance(rec, dict) or rec.get("clear"):
            continue
        comp.note_result(rec)
        if rec.get("outcome", "decoded") == "decoded" or rec.get("decoded"):
            comp.decode_times.append(time.monotonic())
        handle(rec, comp.msk_mhz)
        n += 1
    return n


def detect_source(main):
    """The engine whose detector state the Tone / Sync Detection windows show.

    The MSK144 engine while MSK144 runs alongside FT8/FT4 (the main engine does
    not run the MSK144 detector then), otherwise the main engine itself.
    """
    comp = getattr(main, "_msk_companion", None)
    return comp.engine if comp is not None else main


def rate_text(main) -> str:
    """``MSK144 4/min (22 detections/min)`` while the alongside decoder runs, else empty."""
    comp = getattr(main, "_msk_companion", None)
    if comp is None:
        return ""
    cut = time.monotonic() - 60.0
    n = sum(1 for t in comp.decode_times if t >= cut)
    return f"MSK144 {n}/min ({comp.detections_last_minute()} detections/min)"
