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
"""Shared multi-resolution power spectrogram (plan step 5).

Each level is a short-time Fourier transform one symbol long, with a
¼-symbol hop and 2× zero-padding, the same grid WSJT-X ``sync8`` and
:mod:`ws_skim.dsp.costas_search` use.  Only the levels the enabled modes need
are computed; they are built for one period and then dropped.

| Level | Symbol (approx.) | Modes |
|---|---|---|
| L0 | 48 ms | FT4 |
| L1 | 0.15–0.16 s | FT8, Q65-15 |
| L2 | 0.23–0.37 s | JT4, JT65, Q65-30 |
| L3 | 0.6 s | Q65-60 |

Modes that share a level name can still have a slightly different exact
symbol length (FT8 is 0.16 s, Q65-15 is 0.15 s), so the pyramid keys
levels by the integer samples-per-symbol at the current rate and only
shares a transform when those match.

:func:`costas_search.spectrogram` stays the FT8 / FT4 path in the live
engine.  :func:`matches_costas` checks that a pyramid level built for
those modes is the same grid, so they can read L0 / L1 later without a
behaviour change.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.fft import fft, fftshift, rfft

from ..decode import modes as _modes

#: Bins per tone spacing (zero-pad ×2) and hops per symbol.
FREQ_OSR = 2
TIME_OSR = 4

_LEVEL_BOUND_S = (("L0", 0.08), ("L1", 0.18), ("L2", 0.45), ("L3", 1e9))


def level_name(mode: str | _modes.ModeSpec) -> str:
    """L0…L3 for this mode, from its symbol length."""
    m = mode if isinstance(mode, _modes.ModeSpec) else _modes.get(mode)
    s = 1.0 / m.baud
    for name, hi in _LEVEL_BOUND_S:
        if s <= hi:
            return name
    return "L3"


@dataclass(frozen=True)
class Level:
    """One STFT grid at a given sample rate."""
    key: str                  # level name plus samples-per-symbol
    name: str                 # L0…L3
    sample_rate: float
    nsym: int                 # window length (one symbol, samples)
    hop: int
    nfft: int

    @property
    def symbol_s(self) -> float:
        return self.nsym / self.sample_rate

    @property
    def hop_s(self) -> float:
        return self.hop / self.sample_rate

    @property
    def bin_hz(self) -> float:
        return self.sample_rate / self.nfft


def level_for(mode: str | _modes.ModeSpec, sample_rate: float) -> Level:
    """The STFT grid for ``mode`` at ``sample_rate``.

    Samples per symbol are rounded to a multiple of :data:`TIME_OSR`.  For
    Q65 at 12 / 48 / 96 kHz the rounding is exact; for JT65 / JT4 it is
    within a few milliseconds over a whole period, well inside one hop.
    """
    m = mode if isinstance(mode, _modes.ModeSpec) else _modes.get(mode)
    fs = float(sample_rate)
    nsym = int(round((1.0 / m.baud) * fs))
    nsym = max(TIME_OSR, nsym - nsym % TIME_OSR)
    name = level_name(m)
    return Level(key=f"{name}:{nsym}", name=name, sample_rate=fs,
                 nsym=nsym, hop=nsym // TIME_OSR, nfft=FREQ_OSR * nsym)


@dataclass(frozen=True)
class PowerSpectrogram:
    """Power (``|X|^2``) of one level: frames × frequency bins."""
    power: np.ndarray         # (n_frames, n_bins) float32
    freqs_hz: np.ndarray      # bin centre frequencies
    hop_s: float
    bin_hz: float
    t0_s: float               # time of frame 0 start relative to the period start
    level: Level


def compute(x: np.ndarray, level: Level, t0_s: float = 0.0,
            workers: int = 1) -> PowerSpectrogram:
    """Power spectrogram of ``x`` on ``level``'s grid.

    Complex input uses the full FFT, ``fftshift``-ed so bins run from
    ``-fs/2`` upward (a tone ``exp(+j 2π f t)`` lands at ``+f``).  Real
    input uses ``rfft`` (0 … fs/2).  The power is unnormalised: detectors
    use ratios, so the FFT scale cancels.
    """
    x = np.asarray(x)
    nsym, hop, nfft = level.nsym, level.hop, level.nfft
    n_frames = (len(x) - nsym) // hop + 1
    if n_frames < 1:
        raise ValueError("input shorter than one symbol")
    idx = np.arange(nsym)[None, :] + hop * np.arange(n_frames)[:, None]
    frames = x[idx]
    kw = dict(n=nfft, axis=1, workers=workers)
    if np.iscomplexobj(x):
        X = fftshift(fft(frames.astype(np.complex64), **kw), axes=1)
        freqs = np.fft.fftshift(np.fft.fftfreq(nfft, d=1.0 / level.sample_rate))
    else:
        X = rfft(frames.astype(np.float32), **kw)
        freqs = np.fft.rfftfreq(nfft, d=1.0 / level.sample_rate)
    power = (np.square(X.real, dtype=np.float32) +
             np.square(X.imag, dtype=np.float32))
    return PowerSpectrogram(power=power, freqs_hz=freqs.astype(np.float64),
                            hop_s=level.hop_s, bin_hz=level.bin_hz,
                            t0_s=t0_s, level=level)


def normalize_frames(sg: PowerSpectrogram) -> PowerSpectrogram:
    """Divide each time frame by its median power across frequency.

    A short broadband burst otherwise dominates a sync sum; after this it
    weighs like any other frame.  Narrow signals leave the median at the
    noise level.  In place; returns ``sg``.
    """
    med = np.median(sg.power, axis=1, keepdims=True)
    np.divide(sg.power, np.maximum(med, np.finfo(np.float32).tiny), out=sg.power)
    return sg


class SpectrogramPyramid:
    """The STFT levels needed by a set of modes, computed once per period."""

    def __init__(self, sample_rate: float, mode_names):
        self.sample_rate = float(sample_rate)
        levels = {}
        self._mode_key: dict[str, str] = {}
        for name in mode_names:
            lv = level_for(name, self.sample_rate)
            levels[lv.key] = lv
            self._mode_key[_modes.get(name).name] = lv.key
        self.levels = levels

    def keys_for(self, mode: str) -> str:
        return self._mode_key[_modes.get(mode).name]

    def compute(self, x: np.ndarray, t0_s: float = 0.0, workers: int = 1
                ) -> dict[str, PowerSpectrogram]:
        """Power spectrograms keyed by level key (and also by mode name)."""
        by_key = {k: compute(x, lv, t0_s, workers=workers)
                  for k, lv in self.levels.items()}
        out = dict(by_key)
        for name, key in self._mode_key.items():
            out[name] = by_key[key]
        return out


def matches_costas(mode: str, sample_rate: float) -> bool:
    """True when this rate gives the same STFT grid :mod:`costas_search` uses."""
    if mode not in ("FT8", "FT4"):
        return False
    from . import costas_search as cs
    lv = level_for(mode, sample_rate)
    nsym = int(round(cs.MODES[mode].symbol_s * sample_rate))
    return lv.nsym == nsym and nsym % TIME_OSR == 0
