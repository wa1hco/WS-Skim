# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
"""Stored wideband IQ for the short average, and 12 kHz audio cut from it.

:class:`HistoryRing` keeps the last few minutes of the receiver's wideband
IQ as int16 I/Q pairs with one float scale per 2048-sample block
("block floating point"): 4 bytes a sample instead of complex64's 8, with
the quantisation noise ~90 dB under each block's peak.  It is only
allocated when a mode that averages (Q65, JT65, JT4) is enabled; its length
is then fixed at :data:`AVERAGING_HISTORY_S` = 2 x 5 x 60 s + 60 s = 11 min:
the 5 same-parity transmissions of a 60 s mode, the opposite-parity
periods between them, and a minute of margin for the decode to run.  With
no averaging mode on nothing is allocated and the engine's existing 30 s
ring is all there is, as before.

The ring stores its own sample-to-UTC anchors (one per ~15 s written), so a
period ten minutes back is located from the anchor written then, not by
extrapolating today's clock.

:class:`BufferAudioSource` is the :class:`~ws_skim.decode.decoder_router.DecoderRouter`
audio provider: for a candidate and a period start it reads that period
from the ring and makes WSJT-X style USB audio at 12 kHz (sample 0 = the
period start), with a small byte-capped cache so the averaging pass reuses
periods already cut for earlier calls.

Memory (from :func:`memory_bytes`): 11 min at 48 kHz is 127 MB, at 96 kHz
253 MB, at 192 kHz 507 MB.
"""
from __future__ import annotations

import logging
import threading
from collections import OrderedDict, deque
from functools import lru_cache
from math import ceil, gcd

import numpy as np
from scipy.signal import firwin, kaiserord, resample_poly

from ..decode import modes as _modes

log = logging.getLogger(__name__)

AUDIO_FS = _modes.AUDIO_FS
#: Transmissions in one short average (same value as the router's).
AVG_TRANSMISSIONS = 5
#: Margin after the newest period: time for the decode to run before the
#: oldest period it needs is overwritten.
HISTORY_MARGIN_S = 60.0
#: 2 x 5 x 60 s + 60 s: five same-parity 60 s transmissions plus margin.
AVERAGING_HISTORY_S = 2 * AVG_TRANSMISSIONS * 60.0 + HISTORY_MARGIN_S
BLOCK = 2048
#: One sample-to-UTC anchor kept per this many seconds written.
ANCHOR_EVERY_S = 15.0
_FULL = 32767.0


def needs_history(mode_names) -> bool:
    """True when any of ``mode_names`` (table names or families) averages."""
    for name in mode_names or ():
        key = str(name).strip().upper()
        if key in _modes.MODES:
            if _modes.MODES[key].can_average:
                return True
        elif key in ("Q65", "JT65", "JT4"):
            return True
    return False


def history_seconds(mode_names) -> float:
    """Ring length for these modes: 11 min with an averaging mode on, else 0
    (no extra history; the engine's own 30 s ring serves FT8/FT4/MSK144)."""
    return AVERAGING_HISTORY_S if needs_history(mode_names) else 0.0


def memory_bytes(sample_rate: float, seconds: float = AVERAGING_HISTORY_S) -> int:
    """Bytes a :class:`HistoryRing` of this size allocates."""
    n = _capacity(sample_rate, seconds)
    return n * 4 + (n // BLOCK) * 4


def _capacity(sample_rate: float, seconds: float) -> int:
    return max(1, ceil(int(round(seconds * sample_rate)) / BLOCK)) * BLOCK


class HistoryRing:
    """Fixed-length ring of complex IQ stored as block-float int16.

    Samples are addressed by an absolute index (the producer's sample
    counter); ``write`` takes the index of its first sample, zero-fills any
    jump forward and drops anything already written.  One writer thread,
    any number of reader threads.
    """

    def __init__(self, sample_rate: float, seconds: float = AVERAGING_HISTORY_S,
                 start_sample: int = 0):
        self.sample_rate = float(sample_rate)
        self.capacity = _capacity(sample_rate, seconds)
        self.seconds = self.capacity / self.sample_rate
        self._data = np.zeros((self.capacity, 2), np.int16)
        self._scale = np.zeros(self.capacity // BLOCK, np.float32)
        self._lock = threading.Lock()
        n_anchor = int(self.seconds / ANCHOR_EVERY_S) + 8
        self._anchors: deque[tuple[int, float]] = deque(maxlen=n_anchor)
        self.reset(start_sample)

    # ── state ──────────────────────────────────────────────────────────
    @property
    def nbytes(self) -> int:
        return self._data.nbytes + self._scale.nbytes

    @property
    def abs_end(self) -> int:
        """Absolute index one past the newest sample."""
        return self._end

    @property
    def oldest(self) -> int:
        """Absolute index of the oldest sample still held.  The rest of the
        block the newest sample is in belongs to the previous lap and has
        lost its scale, so it does not count."""
        end = self._end
        part = end % BLOCK
        return max(self._begin, end - self.capacity + (BLOCK - part if part else 0))

    def reset(self, start_sample: int = 0) -> None:
        with self._lock:
            self._begin = self._end = int(start_sample)
            self._anchors.clear()

    # ── writing ────────────────────────────────────────────────────────
    def write(self, iq, start_sample: int | None = None, utc: float | None = None) -> None:
        """Append ``iq`` (complex; 2-D input uses column 0), whose first
        sample has absolute index ``start_sample`` (default: right after the
        newest) and UTC ``utc`` (optional; feeds the time anchors)."""
        x = np.asarray(iq)
        if x.ndim == 2:
            x = x[:, 0]
        x = x.astype(np.complex64, copy=False)
        start = self._end if start_sample is None else int(start_sample)
        if self._end == self._begin and start != self._end:   # empty: start here
            with self._lock:
                self._begin = self._end = start
        if start < self._end:                     # overlap: keep only the new part
            cut = self._end - start
            if cut >= x.size:
                return
            x, start, utc = x[cut:], self._end, (None if utc is None else utc + cut / self.sample_rate)
        if start > self._end:
            self._zero(start - self._end)
        if utc is not None and (not self._anchors
                                or start - self._anchors[-1][0] >= ANCHOR_EVERY_S * self.sample_rate):
            self._anchors.append((start, float(utc)))
        n = x.size
        if n > self.capacity:
            x, start = x[-self.capacity:], start + n - self.capacity
            with self._lock:
                self._end = start
            n = x.size
        a = start
        i = 0
        while i < n:
            pos = a % self.capacity
            b = pos // BLOCK
            off = pos - b * BLOCK
            m = min(BLOCK - off, n - i)
            seg = x[i:i + m]
            peak = float(max(np.max(np.abs(seg.real)), np.max(np.abs(seg.imag)))) if m else 0.0
            need = peak / _FULL
            s = float(self._scale[b])
            if off == 0 or s == 0.0:
                if off:
                    self._data[pos - off:pos] = 0
                s = need
            elif need > s:                         # requantise the block's head
                head = self._data[pos - off:pos]
                head[:] = np.round(head * (s / need)).astype(np.int16)
                s = need
            if s > 0.0:
                q = self._data[pos:pos + m]
                q[:, 0] = np.clip(np.round(seg.real / s), -_FULL, _FULL)
                q[:, 1] = np.clip(np.round(seg.imag / s), -_FULL, _FULL)
            else:
                self._data[pos:pos + m] = 0
            self._scale[b] = s
            a += m
            i += m
            with self._lock:
                self._end = a

    def _zero(self, n: int) -> None:
        n_write = min(n, self.capacity)
        a = self._end + n - n_write
        while n_write > 0:
            pos = a % self.capacity
            m = min(self.capacity - pos, n_write)
            self._data[pos:pos + m] = 0
            b0, b1 = pos // BLOCK, (pos + m - 1) // BLOCK
            if pos % BLOCK == 0:
                self._scale[b0] = 0.0
            self._scale[b0 + 1:b1 + 1] = 0.0
            a += m
            n_write -= m
        with self._lock:
            self._end += n

    # ── reading ────────────────────────────────────────────────────────
    def available(self, start: int, n: int) -> bool:
        return start >= self.oldest and start + n <= self._end

    def read(self, start: int, n: int) -> np.ndarray:
        """``n`` complex64 samples from absolute index ``start``; samples not
        (or no longer) held read as 0."""
        out = np.zeros(int(n), np.complex64)
        with self._lock:
            lo, hi = max(start, self.oldest), min(start + n, self._end)
        if hi <= lo:
            return out
        a = lo
        while a < hi:
            pos = a % self.capacity
            m = min(self.capacity - pos, hi - a)
            b0 = pos // BLOCK
            b1 = (pos + m - 1) // BLOCK
            s = np.repeat(self._scale[b0:b1 + 1], BLOCK)[pos - b0 * BLOCK:pos - b0 * BLOCK + m]
            d = self._data[pos:pos + m]
            o = out[a - start:a - start + m]
            o.real = d[:, 0] * s
            o.imag = d[:, 1] * s
            a += m
        # A sample overwritten while copying is no longer valid.
        with self._lock:
            new_oldest = self.oldest
        if new_oldest > lo:
            out[:min(new_oldest, hi) - start] = 0
        return out

    # ── time ───────────────────────────────────────────────────────────
    def sample_at(self, utc: float) -> int | None:
        """Absolute index stamped with ``utc``, from the nearest anchor
        written at or before it (else the oldest anchor); None without one."""
        if not self._anchors:
            return None
        best = None
        for s, u in self._anchors:
            if u <= utc:
                best = (s, u)
            else:
                break
        if best is None:
            best = self._anchors[0]
        s, u = best
        return int(round(s + (utc - u) * self.sample_rate))


class EngineRingView:
    """The engine's existing complex64 ring seen through the same
    ``read`` / ``sample_at`` interface (FT8/FT4 periods, or a test)."""

    def __init__(self, engine):
        self.engine = engine

    @property
    def sample_rate(self) -> float:
        return float(self.engine.sample_rate)

    @property
    def abs_end(self) -> int:
        return int(self.engine._iq_abs_sample)

    @property
    def oldest(self) -> int:
        return self.abs_end - int(self.engine._iq_ring.shape[0])

    def available(self, start: int, n: int) -> bool:
        return start >= self.oldest and start + n <= self.abs_end

    def read(self, start: int, n: int) -> np.ndarray:
        from ..decode.msk144_detection import _read_ring
        e = self.engine
        lo = max(start, self.oldest)
        got = _read_ring(e._iq_ring, e._iq_ring_pos, e._iq_abs_sample, lo, start + n - lo)
        out = np.zeros(int(n), np.complex64)
        g = got[:, 0] if got.ndim == 2 else got
        out[lo - start:lo - start + g.size] = g
        return out

    def sample_at(self, utc: float) -> int | None:
        try:
            return int(self.engine.timebase.sample_at(utc))
        except Exception:
            return None


# ── USB audio at 12 kHz ──────────────────────────────────────────────────

#: Audio passband kept (Hz above the dial); WSJT-X decoders look at 200-5000.
AUDIO_LOW_HZ = 50.0
AUDIO_HIGH_HZ = 4950.0
_TRANSITION_HZ = 250.0
_STOP_DB = 70.0


@lru_cache(maxsize=8)
def _plan(sample_rate: int):
    """(up, down, taps, pad_out, stage1) for ``sample_rate`` -> 12 kHz.

    When the rate is an even multiple (>= 4x) of 12 kHz, a short first
    filter decimates to 24 kHz (it only has to stop what would fold onto the
    kept +-2.7 kHz) and the sharp filter runs at 24 kHz: ~7x less CPU at
    96 kHz.  ``stage1`` is then ``(factor, taps)``, else None.
    """
    g = gcd(AUDIO_FS, int(sample_rate))
    up, down = AUDIO_FS // g, int(sample_rate) // g
    half = (AUDIO_HIGH_HZ - AUDIO_LOW_HZ) / 2
    stage1 = None
    if up == 1 and down % 2 == 0 and down >= 4:
        f1 = down // 2
        mid = sample_rate / f1
        n1, b1 = kaiserord(_STOP_DB, (mid - 2 * (half + _TRANSITION_HZ)) / (sample_rate / 2))
        stage1 = (f1, firwin(n1 | 1, mid / 2 - half, fs=sample_rate, window=("kaiser", b1)))
        down, rate2 = 2, mid
    else:
        rate2 = sample_rate * up
    numtaps, beta = kaiserord(_STOP_DB, _TRANSITION_HZ / (rate2 / 2))
    numtaps |= 1
    taps = firwin(numtaps, half + _TRANSITION_HZ / 2, fs=rate2, window=("kaiser", beta))
    # Output samples of padding on each side, a multiple of ``up`` so the
    # input padding is a whole number of samples; covers both filters.
    in_per_out = sample_rate / AUDIO_FS
    span_in = numtaps / (2 * up) * (stage1[0] if stage1 else 1)
    if stage1:
        span_in += len(stage1[1]) / 2
    pad_out = ceil(span_in / in_per_out) + 2
    pad_out = ceil(pad_out / up) * up
    return up, down, taps, pad_out, stage1


def _rotator(n: int, cycles_per_sample: float, block: int = 4096) -> np.ndarray:
    """exp(2j*pi*c*k) for k < n as complex64, without a float64 array of n."""
    w = 2 * np.pi * cycles_per_sample
    nb = -(-n // block)
    base = np.exp(1j * w * np.arange(block)).astype(np.complex64)
    step = np.exp(1j * w * block * np.arange(nb)).astype(np.complex64)
    return (step[:, None] * base[None, :]).ravel()[:n]


def usb_audio(iq: np.ndarray, sample_rate: float, dial_hz: float, pad_out: int = 0) -> np.ndarray:
    """USB-demodulate complex baseband ``iq`` with the dial at ``dial_hz``
    (baseband Hz) to real 12 kHz audio; ``pad_out`` output samples are
    dropped from each end.  Keeps audio AUDIO_LOW_HZ..AUDIO_HIGH_HZ; signals
    below the dial do not fold in.  A complex tone of amplitude A at
    ``dial_hz + f`` gives a cosine of amplitude A at ``f``."""
    up, down, taps, _, stage1 = _plan(int(sample_rate))
    centre = (AUDIO_LOW_HZ + AUDIO_HIGH_HZ) / 2
    z = iq.astype(np.complex64, copy=False) * _rotator(iq.size, -(dial_hz + centre) / sample_rate)
    if stage1 is not None:
        z = resample_poly(z, 1, stage1[0], window=stage1[1])
    z12 = resample_poly(z, up, down, window=taps)
    a = (z12 * _rotator(z12.size, centre / AUDIO_FS)).real.astype(np.float32)
    if pad_out:
        a = a[pad_out:a.size - pad_out]
    return a


class BufferAudioSource:
    """Period audio for the decoder router, cut from a ring.

    ``ring`` is a :class:`HistoryRing` or :class:`EngineRingView`.  The
    candidate's ``key`` is the dial frequency (baseband Hz) its audio is cut
    at; :func:`candidate_at` picks one so candidates near each other share
    a dial and the cache.
    """

    def __init__(self, ring, cache_bytes: int = 64 << 20):
        self.ring = ring
        self.cache_bytes = int(cache_bytes)
        self._cache: OrderedDict[tuple, np.ndarray] = OrderedDict()
        self._cache_used = 0
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def __call__(self, candidate, period_start_utc: float):
        mode = _modes.get(candidate.mode)
        return self.audio(float(candidate.key), period_start_utc, mode.period_s)

    def audio(self, dial_hz: float, period_start_utc: float, period_s: float):
        """12 kHz float32 audio of one period, or None if not all held."""
        key = (round(dial_hz, 1), round(period_start_utc, 3), float(period_s))
        with self._lock:
            hit = self._cache.get(key)
            if hit is not None:
                self._cache.move_to_end(key)
                self.hits += 1
                return hit
        fs = self.ring.sample_rate
        s0 = self.ring.sample_at(period_start_utc)
        if s0 is None:
            return None
        n = int(round(period_s * fs))
        if not self.ring.available(s0, n):
            return None
        pad_out = _plan(int(fs))[3]
        pad_in = int(round(pad_out * fs / AUDIO_FS))
        iq = self.ring.read(s0 - pad_in, n + 2 * pad_in)
        a = usb_audio(iq, fs, dial_hz, pad_out=pad_out)
        want = int(round(period_s * AUDIO_FS))
        a = a[:want] if a.size >= want else np.concatenate([a, np.zeros(want - a.size, np.float32)])
        with self._lock:
            self.misses += 1
            if self.cache_bytes > 0 and a.nbytes <= self.cache_bytes:
                self._cache[key] = a
                self._cache_used += a.nbytes
                while self._cache_used > self.cache_bytes:
                    _, old = self._cache.popitem(last=False)
                    self._cache_used -= old.nbytes
        return a


#: Dials snap to this grid so nearby candidates share one cut.
DIAL_GRID_HZ = 500.0
#: Lowest audio frequency a candidate's tone 0 lands at.
DIAL_AUDIO_MIN_HZ = 1000.0


def candidate_at(mode: str, tone0_hz: float, score: float = 0.0):
    """A router :class:`~ws_skim.decode.decoder_router.Candidate` for a signal whose
    tone 0 is at baseband ``tone0_hz``: the dial snaps to a 500 Hz grid so
    tone 0 lands at 1000-1500 Hz audio."""
    from ..decode.decoder_router import Candidate
    dial = np.floor((tone0_hz - DIAL_AUDIO_MIN_HZ) / DIAL_GRID_HZ) * DIAL_GRID_HZ
    return Candidate(mode=_modes.get(mode).name, audio_hz=float(tone0_hz - dial),
                     score=float(score), key=float(dial))


# ── engine hooks ─────────────────────────────────────────────────────────

def configure_engine_history(engine, mode_names) -> "HistoryRing | None":
    """Allocate (or drop) ``engine._history`` for these modes.  Nothing is
    allocated unless an averaging mode is among them."""
    engine._history_modes = tuple(mode_names or ())
    secs = history_seconds(engine._history_modes)
    old = getattr(engine, "_history", None)
    if secs <= 0:
        engine._history = None
        return None
    fs = float(engine.sample_rate)
    if old is not None and old.sample_rate == fs and abs(old.seconds - secs) < BLOCK / fs:
        return old
    engine._history = HistoryRing(fs, secs, start_sample=int(getattr(engine, "_iq_abs_sample", 0)))
    log.info("Averaging history: %.0f s of IQ at %.0f kHz, %.0f MB",
             engine._history.seconds, fs / 1e3, engine._history.nbytes / 1e6)
    return engine._history


def engine_history_write(engine, iq, start_sample: int) -> None:
    """Radio-thread hook: copy one cleaned chunk into ``engine._history``."""
    hist = getattr(engine, "_history", None)
    if hist is None:
        return
    utc = None
    tb = getattr(engine, "timebase", None)
    try:
        if tb is not None and tb.is_anchored():
            utc = tb.utc_at(start_sample)
    except Exception:
        utc = None
    hist.write(iq, start_sample, utc)
