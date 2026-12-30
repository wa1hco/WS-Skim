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
"""Stateful polyphase rational resampler for complex IQ blocks.

Shared by the SDR Manager slice source, which brings a slice delivered at
another rate to exactly 48 or 96 kHz with seamless block edges.
"""
from __future__ import annotations

import numpy as np


class PolyphaseResampler:
    """Stateful rational resampler (up/down) for complex64 blocks.

    The prototype low-pass ``taps`` runs at ``in_rate * up``.  Output
    sample ``n`` sits at up-sampled position ``n * down``; only the needed
    polyphase branch is evaluated, so the cost is ``len(taps)/up`` MACs per
    output sample.  Block boundaries are seamless (input history is kept).
    """

    def __init__(self, up: int, down: int, taps: np.ndarray):
        self.up = int(up)
        self.down = int(down)
        h = np.asarray(taps, dtype=np.float64)
        h = h * (self.up / h.sum())                 # unity DC gain overall
        T = -(-len(h) // self.up)                   # taps per phase
        h = np.concatenate([h, np.zeros(T * self.up - len(h))])
        # hp[p, m] = h[p + m*up]
        self._hp = h.reshape(T, self.up).T.astype(np.float32).copy()
        self.T = T
        self._m = np.arange(T)
        self._buf = np.zeros(T - 1, dtype=np.complex64)
        self._b0 = -(T - 1)       # global input index of _buf[0]
        self._n = 0               # next global output index
        self.delay_in_samples = (len(taps) - 1) / 2.0 / self.up

    def process(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.complex64).ravel()
        buf = np.concatenate([self._buf, x]) if len(self._buf) else x
        last = self._b0 + len(buf) - 1               # last global input index
        n_last = (last * self.up + self.up - 1) // self.down
        if n_last < self._n:
            self._buf = buf
            return np.zeros(0, dtype=np.complex64)
        n = np.arange(self._n, n_last + 1, dtype=np.int64)
        pos = n * self.down
        i0 = pos // self.up
        p = pos % self.up
        if self.up == 1:
            # Integer decimation: strided windows, one dot product each.
            from numpy.lib.stride_tricks import sliding_window_view
            start = int(i0[0] - self._b0) - (self.T - 1)
            W = sliding_window_view(buf, self.T)[start::self.down][:len(n)]
            hr = self._hp[0][::-1].astype(np.complex64)
            y = W @ hr
        else:
            idx = (i0 - self._b0)[:, None] - self._m[None, :]
            X = buf[idx]
            H = self._hp[p]
            y = np.einsum("ij,ij->i", X.real, H) + 1j * np.einsum("ij,ij->i", X.imag, H)
        self._n = int(n_last + 1)
        # Keep only what the next output needs.
        nxt = (self._n * self.down) // self.up - (self.T - 1)
        keep_from = max(0, nxt - self._b0)
        self._buf = buf[keep_from:].copy()
        self._b0 += keep_from
        return y.astype(np.complex64)


def _kaiser_lowpass(fs: float, f_pass: float, f_stop: float, atten_db: float = 75.0):
    from scipy.signal import firwin, kaiserord
    width = max(f_stop - f_pass, 1.0) / (fs / 2.0)
    numtaps, beta = kaiserord(atten_db, width)
    numtaps = max(numtaps | 1, 7)
    return firwin(numtaps, (f_pass + f_stop) / 2.0, fs=fs, window=("kaiser", beta))

