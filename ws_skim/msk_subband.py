# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""MSK144's own 48 kHz slice cut out of a 96 kHz IQ stream.

The MSK144 detector, channelizer, matched filters and displays are built
for 48 kHz IQ.  On a 96 kHz receiver (FT8 and FT4 use the whole width)
MSK144 gets a 48 kHz slice centred on its segment instead of the full
stream, so it searches only its own ~44 kHz and the code after this point
is unchanged:

1. complex mix by ``-shift_hz`` (the slice centre lands on DC; phase is
   carried from block to block, so a block boundary is invisible),
2. anti-alias low-pass (equiripple FIR, :data:`NUM_TAPS` taps at 96 kHz:
   flat to within :data:`PASSBAND_HZ`, at least 90 dB down from
   :data:`STOPBAND_HZ`), filter state carried from block to block,
3. keep every second sample (the even/odd phase is carried too, so odd
   block lengths are fine).

Signals between 21.5 and 24 kHz from the slice centre may carry aliases of
24-26.5 kHz energy; those are the edge channels the MSK144 detector
already skips (``channel_plan.NYQUIST_EDGE_CHANNEL_SKIP``).

The filter delays the slice by :attr:`SliceDecimator.delay_s`
(0.49 ms); callers subtract it from the block's wall time so MSK144 decode
times line up with FT8/FT4 on the same receiver.
"""
from __future__ import annotations

import numpy as np
from scipy.signal import lfilter, remez

#: Input rate (the wide receiver) and output rate (what MSK144 runs at).
IN_RATE = 96_000
OUT_RATE = 48_000
DECIMATE = IN_RATE // OUT_RATE
#: Equiripple low-pass at 96 kHz: passband edge, stopband edge, length.
PASSBAND_HZ = 21_500.0
STOPBAND_HZ = 26_500.0
NUM_TAPS = 95
#: Half the slice the MSK144 detector actually uses (kHz from the slice
#: centre); the pan layout keeps this much inside the receiver's band.
SLICE_HALF_KHZ = 22.0


def design_slice_filter(fs: float = IN_RATE, numtaps: int = NUM_TAPS) -> np.ndarray:
    """Anti-alias low-pass taps for the decimate-by-2 (float64, odd length)."""
    return remez(int(numtaps), [0.0, PASSBAND_HZ, STOPBAND_HZ, fs / 2.0],
                 [1.0, 0.0], weight=[1.0, 10.0], fs=float(fs))


_TAPS = design_slice_filter()


class SliceDecimator:
    """Stateful shift + low-pass + decimate-by-2 (96 kHz → 48 kHz).

    ``process`` takes complex IQ shaped ``(N,)`` or ``(N, 2)`` (dual-pol)
    and returns the slice at half the rate, same shape convention.  Feeding
    a stream in any block sizes gives the same output as one long call.
    """

    def __init__(self, shift_hz: float = 0.0, in_rate: int = IN_RATE,
                 taps: np.ndarray | None = None):
        self.in_rate = int(in_rate)
        self.out_rate = self.in_rate // DECIMATE
        self.taps = np.asarray(_TAPS if taps is None else taps, dtype=np.float64)
        self.shift_hz = float(shift_hz)
        self._phase = 0.0           # mixer phase (radians) of the next input sample
        self._zi = None             # FIR state, shape (ntaps-1, channels)
        self._skip = 0              # index in the next block of its first output sample
        self.samples_in = 0
        self.samples_out = 0

    @property
    def delay_s(self) -> float:
        """Group delay of the low-pass, seconds."""
        return (len(self.taps) - 1) / 2.0 / self.in_rate

    def set_shift(self, shift_hz: float) -> None:
        """Move the slice centre; the mixer phase stays continuous."""
        self.shift_hz = float(shift_hz)

    def reset(self) -> None:
        self._phase = 0.0
        self._zi = None
        self._skip = 0
        self.samples_in = 0
        self.samples_out = 0

    def process(self, iq) -> np.ndarray:
        x = np.asarray(iq)
        one_d = x.ndim == 1
        x2 = x.reshape(-1, 1) if one_d else x
        n, ch = x2.shape
        if n == 0:
            return np.zeros((0,) if one_d else (0, ch), dtype=np.complex64)
        step = -2.0 * np.pi * self.shift_hz / self.in_rate
        ph = self._phase + step * np.arange(n, dtype=np.float64)
        lo = np.exp(1j * ph)
        self._phase = float(np.mod(self._phase + step * n, 2.0 * np.pi))
        mixed = x2.astype(np.complex128) * lo[:, None]
        if self._zi is None or self._zi.shape[1] != ch:
            self._zi = np.zeros((len(self.taps) - 1, ch), dtype=np.complex128)
        y, self._zi = lfilter(self.taps, 1.0, mixed, axis=0, zi=self._zi)
        out = y[self._skip::DECIMATE].astype(np.complex64)
        self._skip = (self._skip - n) % DECIMATE
        self.samples_in += n
        self.samples_out += out.shape[0]
        return out[:, 0].copy() if one_d else out
