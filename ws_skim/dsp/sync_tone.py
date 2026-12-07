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
"""Single-period sync detectors for Q65, JT65 and JT4 (plan steps 6 and 8).

Q65 and JT65 each put a known on/off pattern of their tone-0 (sync) tone
across the period.  This module correlates that pattern against a
:class:`~ws_skim.dsp.spectrogram.PowerSpectrogram` at every frequency and
start time (DT).  The correlation does not depend on the submode (A–E /
A–C): those only change the data-tone spacing, which is passed to jt9
from the configured default.

The statistic at each frequency is a lag-curve SNR: the peak of the
sync/non-sync power ratio over DT, minus that ratio's mean at the other
lags, divided by its RMS.  A constant carrier is almost flat in DT and
scores low.  There is no drift or Doppler search: one period, one
start-time axis.  Thresholds are set from white-noise runs so a 48 kHz
span yields well under one false candidate per period.

JT4's sync is different: it is the least significant bit of the tone
number (data is the MSB), so every symbol sits in the even pair of tones
(0, 2) or the odd pair (1, 3) of its four, following a fixed pseudo-random
bit pattern.  :func:`_polarity_map` correlates that pattern with the
odd-minus-even pair balance at each frequency and start time, then the
same lag-curve SNR picks candidates.  The correlation is two-sided: WSJT-X
inverts the pattern for a few message types ("OOO", RO), and the sign of
the peak is ignored.  Unlike the tone-0 detectors, this one needs the
submode, because the pair spacing is the tone spacing.

Output candidates are hints for :class:`~ws_skim.decode.decoder_router.DecoderRouter`;
this module never decodes.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from ..decode import modes as _modes
from . import spectrogram as spg
from .spectrogram import TIME_OSR, PowerSpectrogram, normalize_frames

# 1-based in WSJT-X ``isync`` / ``genq65.f90``; 22 of 85 symbols, tone 0.
Q65_SYNC = (0, 8, 11, 12, 14, 21, 22, 25, 26, 32, 34, 37,
            45, 49, 54, 59, 61, 65, 68, 73, 75, 84)

# JT65 ``nprc`` (gen65.f90): 1 = sync tone 0, 0 = data at tone+2.
_JT65_NPRC = (
    1, 0, 0, 1, 1, 0, 0, 0, 1, 1, 1, 1, 1, 1, 0, 1, 0, 1, 0, 0,
    0, 1, 0, 1, 1, 0, 0, 1, 0, 0, 0, 1, 1, 1, 0, 0, 1, 1, 1, 1,
    0, 1, 1, 0, 1, 1, 1, 1, 0, 0, 0, 1, 1, 0, 1, 0, 1, 0, 1, 1,
    0, 0, 1, 1, 0, 1, 0, 1, 0, 1, 0, 0, 1, 0, 0, 0, 0, 0, 0, 1,
    1, 0, 0, 0, 0, 0, 0, 0, 1, 1, 0, 1, 0, 0, 1, 0, 1, 1, 0, 1,
    0, 1, 0, 1, 0, 0, 1, 1, 0, 0, 1, 0, 0, 1, 0, 0, 0, 0, 1, 1,
    1, 1, 1, 1, 1, 1,
)
JT65_SYNC = tuple(i for i, p in enumerate(_JT65_NPRC) if p)

# JT4 ``npr`` (jt4.f90): sync bit per symbol on the tone LSB.  gen4.f90 sends
# ``2*data + npr(2:)``, so symbol k (0-based) carries ``_JT4_NPR[k + 1]``.
_JT4_NPR = (
    0, 0, 0, 0, 1, 1, 0, 0, 0, 1, 1, 0, 1, 1, 0, 0, 1, 0, 1, 0, 0, 0, 0, 0, 0, 0, 1, 1, 0, 0,
    0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 1, 1, 0, 1, 1, 0, 1, 0, 1, 1, 1, 1, 1, 0, 1, 0, 0, 0,
    1, 0, 0, 1, 0, 0, 1, 1, 1, 1, 1, 0, 0, 0, 1, 0, 1, 0, 0, 0, 1, 1, 1, 1, 0, 1, 1, 0, 0, 1,
    0, 0, 0, 1, 1, 0, 1, 0, 1, 0, 1, 0, 1, 0, 1, 1, 1, 1, 1, 0, 1, 0, 1, 0, 1, 1, 0, 1, 0, 1,
    0, 1, 1, 1, 0, 0, 1, 0, 1, 1, 0, 1, 1, 1, 1, 0, 0, 0, 0, 1, 1, 0, 1, 1, 0, 0, 0, 1, 1, 1,
    0, 1, 1, 1, 0, 1, 1, 1, 0, 0, 1, 0, 0, 0, 1, 1, 0, 1, 1, 0, 0, 1, 0, 0, 0, 1, 1, 1, 1, 1,
    1, 0, 0, 1, 1, 0, 0, 0, 0, 1, 1, 0, 0, 0, 1, 0, 1, 1, 0, 1, 1, 1, 1, 0, 1, 0, 1,
)
JT4_SYNC_BITS = _JT4_NPR[1:207]


@dataclass(frozen=True)
class SyncToneSpec:
    """On/off sync-tone layout of one family + T/R period."""
    family: str
    period_s: float
    symbol_s: float
    n_symbols: int
    sync_symbols: tuple[int, ...]
    nominal_start_s: float
    dt_min_s: float = -2.5
    dt_max_s: float = 2.5
    #: Lag-curve SNR threshold, set from white-noise runs (see tests).
    threshold: float = 10.0
    exclude_hz: float = 20.0
    min_sync_fraction: float = 0.6
    #: JT4 only: sync bit (tone LSB) per symbol, and the tone spacing the
    #: submode uses.  Empty ``polarity`` means a plain tone-0 detector.
    polarity: tuple[int, ...] = ()
    spacing_hz: float = 0.0
    #: Mode-table name whose spectrogram level this spec reads.
    level_mode: str = ""

    @property
    def name(self) -> str:
        return f"{self.family}-{self.period_s:g}"

    @property
    def n_sync(self) -> int:
        return len(self.polarity) if self.polarity else len(self.sync_symbols)

    @property
    def nonsync_symbols(self) -> tuple[int, ...]:
        sync = set(self.sync_symbols)
        return tuple(i for i in range(self.n_symbols) if i not in sync)


def _spec(family: str, period_s: float, symbol_s: float, n_symbols: int,
          sync: tuple[int, ...], start: float, threshold: float) -> SyncToneSpec:
    return SyncToneSpec(family=family, period_s=period_s, symbol_s=symbol_s,
                        n_symbols=n_symbols, sync_symbols=sync,
                        nominal_start_s=start, threshold=threshold)


def _q65(period: int) -> SyncToneSpec:
    m = _modes.get(f"Q65-{period}A")
    # Slightly higher for longer periods: more DT lags raise the noise extreme.
    thr = {15: 9.3, 30: 10.2, 60: 14.0}[period]
    return _spec("Q65", float(period), 1.0 / m.baud, 85, Q65_SYNC,
                 m.nominal_start_s, thr)


def _jt65() -> SyncToneSpec:
    m = _modes.get("JT65A")
    return _spec("JT65", 60.0, 1.0 / m.baud, 126, JT65_SYNC, 1.0, 10.8)


def _jt4(letter: str) -> SyncToneSpec:
    m = _modes.get(f"JT4{letter}")
    # The tone pairs are one tone spacing apart, so wide submodes need a
    # wide exclusion: a shifted pair sees part of the same signal.
    return SyncToneSpec(family="JT4", period_s=60.0, symbol_s=1.0 / m.baud,
                        n_symbols=206, sync_symbols=(),
                        nominal_start_s=m.nominal_start_s,
                        threshold=JT4_THRESHOLD,
                        exclude_hz=max(20.0, 3.5 * m.tone_spacing_hz),
                        polarity=JT4_SYNC_BITS, spacing_hz=m.tone_spacing_hz,
                        level_mode="JT4A")


#: Lag-curve SNR threshold for JT4, set from white-noise runs at 48 kHz.
JT4_THRESHOLD = 8.5

SPECS: dict[tuple[str, float], SyncToneSpec] = {
    ("Q65", 15.0): _q65(15),
    ("Q65", 30.0): _q65(30),
    ("Q65", 60.0): _q65(60),
    ("JT65", 60.0): _jt65(),
    ("JT4", 60.0): _jt4("A"),
}

#: JT4 specs per submode letter (the pair spacing is the tone spacing).
JT4_SPECS: dict[str, SyncToneSpec] = {s: _jt4(s) for s in "ABCDEFG"}


def spec_for(mode: str | _modes.ModeSpec) -> SyncToneSpec:
    m = mode if isinstance(mode, _modes.ModeSpec) else _modes.get(mode)
    if m.family == "JT4":
        return JT4_SPECS[m.submode]
    try:
        return SPECS[m.family, m.period_s]
    except KeyError as e:
        raise KeyError(f"no sync-tone detector for {m.name}") from e


def supported(mode: str) -> bool:
    try:
        _modes.get(mode)
    except KeyError:
        return False
    m = _modes.get(mode)
    return (m.family, m.period_s) in SPECS


@dataclass(frozen=True, order=True)
class ToneCandidate:
    sort_key: float = field(repr=False, compare=True)
    freq_hz: float = field(compare=False)     # tone-0, in the spectrogram's frame
    dt_s: float = field(compare=False)        # start minus nominal start
    score: float = field(compare=False)       # baseline-normalised (noise ~ 1)
    family: str = field(compare=False, default="")
    period_s: float = field(compare=False, default=0.0)


@dataclass
class ToneSearchResult:
    sync: np.ndarray
    start_times_s: np.ndarray
    freqs_hz: np.ndarray
    baseline: float
    score: np.ndarray
    best_lag: np.ndarray
    candidates: list[ToneCandidate]
    spec: SyncToneSpec


#: Frequency bins handled at a time by the JT4 correlator (cache friendly).
_JT4_CHUNK = 2048


def _polarity_map(sg: PowerSpectrogram, spec: SyncToneSpec
                  ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """JT4 sync map: |correlation| of the tone-LSB pattern, per (lag, tone 0).

    For a candidate tone 0 at bin ``b`` and tone spacing ``n`` bins, each
    symbol's balance ``d = (odd - even) / (odd + even)`` compares the power
    in tones (1, 3) with tones (0, 2), taken from the frame that starts
    on that symbol.  The pattern ``s = +1`` (LSB 1) / ``-1`` (LSB 0) is
    summed against ``d`` over the 206 symbols at every start time.
    Returns ``(|corr|, start_times_s, freqs_hz)``; ``freqs_hz`` stops three
    spacings short of the top so all four tones are inside the spectrum.
    """
    S = sg.power
    n_frames, n_bins = S.shape
    n = int(round(spec.spacing_hz / sg.bin_hz))
    nb = n_bins - 3 * n
    if n < 1 or nb < 1:
        raise ValueError("spectrum too narrow for the JT4 tone spacing")
    j_lo = int(np.ceil((spec.nominal_start_s + spec.dt_min_s - sg.t0_s) / sg.hop_s))
    j_hi = int(np.floor((spec.nominal_start_s + spec.dt_max_s - sg.t0_s) / sg.hop_s))
    sym_fr = TIME_OSR * np.arange(len(spec.polarity), dtype=np.int64)
    sign = (2.0 * np.asarray(spec.polarity, np.float32) - 1.0)
    lags = np.arange(j_lo, j_hi + 1)
    inside = ((lags[:, None] + sym_fr[None, :] >= 0)
              & (lags[:, None] + sym_fr[None, :] < n_frames)).sum(axis=1)
    ok = inside >= int(np.ceil(spec.min_sync_fraction * len(sym_fr)))
    if not ok.any():
        raise ValueError("not enough data to hold a signal in the DT window")
    lags = lags[ok.argmax(): len(ok) - ok[::-1].argmax()]
    j0, n_lags = int(lags[0]), len(lags)

    tiny = np.finfo(np.float32).tiny
    corr = np.zeros((n_lags, nb), np.float32)
    n_in = np.zeros(n_lags, np.float32)
    for k, fr in enumerate(sym_fr):
        idx = j0 + int(fr)
        lo, hi = max(0, -idx), min(n_lags, n_frames - idx)
        if hi > lo:
            n_in[lo:hi] += 1
    for c0 in range(0, nb, _JT4_CHUNK):
        c1 = min(nb, c0 + _JT4_CHUNK)
        even = S[:, c0:c1] + S[:, c0 + 2 * n: c1 + 2 * n]
        odd = S[:, c0 + n: c1 + n] + S[:, c0 + 3 * n: c1 + 3 * n]
        d = (odd - even) / np.maximum(odd + even, tiny)
        acc = corr[:, c0:c1]
        for k, fr in enumerate(sym_fr):
            idx = j0 + int(fr)
            lo, hi = max(0, -idx), min(n_lags, n_frames - idx)
            if hi > lo:
                acc[lo:hi] += sign[k] * d[idx + lo: idx + hi]
    corr /= np.maximum(n_in[:, None], 1.0)
    start_times = sg.t0_s + (j0 + np.arange(n_lags)) * sg.hop_s
    return np.abs(corr), start_times, sg.freqs_hz[:nb]


def sync_map(sg: PowerSpectrogram, spec: SyncToneSpec
             ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Sync-tone ratio for every (start frame, frequency bin).

    Returns ``(sync, start_times_s, freqs_hz)``.  ``sync`` is mean power at
    the sync symbols over mean power at the other symbols.  Lags whose
    in-data share of sync symbols is below ``spec.min_sync_fraction`` are
    dropped, so a signal may run off either end of the data.  JT4 uses
    :func:`_polarity_map` instead.
    """
    if spec.polarity:
        return _polarity_map(sg, spec)
    S = sg.power
    n_frames, n_bins = S.shape
    j_lo = int(np.ceil((spec.nominal_start_s + spec.dt_min_s - sg.t0_s) / sg.hop_s))
    j_hi = int(np.floor((spec.nominal_start_s + spec.dt_max_s - sg.t0_s) / sg.hop_s))
    sync_fr = np.array([TIME_OSR * s for s in spec.sync_symbols], np.int64)
    ns_fr = np.array([TIME_OSR * s for s in spec.nonsync_symbols], np.int64)
    lags = np.arange(j_lo, j_hi + 1)
    inside = ((lags[:, None] + sync_fr[None, :] >= 0)
              & (lags[:, None] + sync_fr[None, :] < n_frames)).sum(axis=1)
    ok = inside >= int(np.ceil(spec.min_sync_fraction * len(sync_fr)))
    if not ok.any():
        raise ValueError("not enough data to hold a signal in the DT window")
    lags = lags[ok.argmax(): len(ok) - ok[::-1].argmax()]
    j0, n_lags = int(lags[0]), len(lags)

    t = np.zeros((n_lags, n_bins), np.float32)
    n_t = np.zeros(n_lags, np.float32)
    for fr in sync_fr:
        idx = j0 + int(fr)
        lo = max(0, -idx)
        hi = min(n_lags, n_frames - idx)
        if hi <= lo:
            continue
        t[lo:hi] += S[idx + lo: idx + hi]
        n_t[lo:hi] += 1
    u = np.zeros((n_lags, n_bins), np.float32)
    n_u = np.zeros(n_lags, np.float32)
    for fr in ns_fr:
        idx = j0 + int(fr)
        lo = max(0, -idx)
        hi = min(n_lags, n_frames - idx)
        if hi <= lo:
            continue
        u[lo:hi] += S[idx + lo: idx + hi]
        n_u[lo:hi] += 1
    t_mean = t / np.maximum(n_t[:, None], 1.0)
    u_mean = u / np.maximum(n_u[:, None], 1.0)
    sync = t_mean / np.maximum(u_mean, np.finfo(np.float32).tiny)
    start_times = sg.t0_s + (j0 + np.arange(n_lags)) * sg.hop_s
    return sync, start_times, sg.freqs_hz


def lag_snr(sync: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Lag-curve SNR and the lag of the peak, one value per frequency.

    For each frequency the peak ratio over DT is compared to the mean and
    RMS of the other lags (excluding ±2 around the peak), the same idea
    as WSJT-X / QMAP ``q65_sync``.
    """
    n_lags, n_freqs = sync.shape
    best = np.argmax(sync, axis=0)
    peak = sync[best, np.arange(n_freqs)]
    lag = np.arange(n_lags)[:, None]
    other = np.abs(lag - best[None, :]) > 2
    n = other.sum(axis=0)
    mean = (sync * other).sum(axis=0) / np.maximum(n, 1)
    var = ((sync - mean) ** 2 * other).sum(axis=0) / np.maximum(n - 1, 1)
    snr = (peak - mean) / np.maximum(np.sqrt(var), np.finfo(np.float32).tiny)
    return snr.astype(np.float32), best


def _pick(score: np.ndarray, best_lag: np.ndarray, start_times: np.ndarray,
          freqs: np.ndarray, bin_hz: float, spec: SyncToneSpec,
          threshold: float, max_candidates: int) -> list[ToneCandidate]:
    half = max(1, int(round(spec.exclude_hz / bin_hz)))
    order = np.argsort(score)[::-1]
    taken = np.zeros(score.size, dtype=bool)
    out: list[ToneCandidate] = []
    for i in order:
        s = float(score[i])
        if s < threshold or len(out) >= max_candidates:
            break
        if taken[max(0, i - half): i + half + 1].any():
            continue
        taken[i] = True
        dt = float(start_times[int(best_lag[i])] - spec.nominal_start_s)
        out.append(ToneCandidate(sort_key=-s, freq_hz=float(freqs[i]),
                                 dt_s=dt, score=s, family=spec.family,
                                 period_s=spec.period_s))
    return out


def search_spectrogram(sg: PowerSpectrogram, spec: SyncToneSpec, *,
                       threshold: float | None = None, max_candidates: int = 50,
                       freq_range_hz: tuple[float, float] | None = None
                       ) -> ToneSearchResult:
    """Candidates from an already-built (and preferably normalised) spectrogram."""
    if threshold is None:
        threshold = spec.threshold
    sync, start_times, freqs = sync_map(sg, spec)
    score, best_lag = lag_snr(sync)
    keep = np.ones(freqs.size, dtype=bool)
    if freq_range_hz is not None:
        keep &= (freqs >= freq_range_hz[0]) & (freqs <= freq_range_hz[1])
    score = np.where(keep, score, 0.0)
    cands = _pick(score, best_lag, start_times, freqs, sg.bin_hz,
                  spec, threshold, max_candidates)
    return ToneSearchResult(sync, start_times, freqs, 0.0, score, best_lag,
                            cands, spec)


def search(x: np.ndarray, fs: float, spec: SyncToneSpec, *, t0_s: float = 0.0,
           threshold: float | None = None, max_candidates: int = 50,
           freq_range_hz: tuple[float, float] | None = None,
           workers: int = 1) -> ToneSearchResult:
    """Build the spectrogram for ``spec`` and return its candidates."""
    mode = spec.level_mode or (f"{spec.family}-{int(spec.period_s)}A" if spec.family == "Q65"
                               else f"{spec.family}A")
    sg = normalize_frames(spg.compute(x, spg.level_for(mode, fs), t0_s, workers=workers))
    return search_spectrogram(sg, spec, threshold=threshold,
                              max_candidates=max_candidates,
                              freq_range_hz=freq_range_hz)


def detect(x: np.ndarray, fs: float, mode: str, **kwargs) -> list[ToneCandidate]:
    """Candidates for ``mode`` (table name, e.g. ``\"Q65-30A\"``)."""
    return search(x, fs, spec_for(mode), **kwargs).candidates
