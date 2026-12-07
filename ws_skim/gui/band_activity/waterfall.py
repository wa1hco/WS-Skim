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
"""Band Activity waterfall: spectrum history buffer, resampling and the image item.
"""

from __future__ import annotations
import math
import threading
import numpy as np
import pyqtgraph as pg
from PyQt5 import QtCore, QtGui
from .settings import DEFAULT_MINUTES, DEFAULT_NOISE_SHADE, clamp_noise_shade


# White (noise) → pale blue-grey → steel blue → navy (strongest).
WATERFALL_CMAP = pg.ColorMap(
    np.array([0.0, 0.3, 0.65, 1.0]),
    np.array([[255, 255, 255, 255],
              [205, 215, 230, 255],
              [80, 110, 165, 255],
              [15, 25, 70, 255]], dtype=np.ubyte),
)


#: Colour scale: the noise floor (a low percentile) sits at the Noise
#: slider's shade of the scale (0 = white, 1 = navy), then the scale
#: runs RANGE_DB above that so signals still stand out.
LEVEL_RANGE_DB = 40.0


#: Share of columns at each edge left out of the floor estimate: the roll-off
#: at the edge of a Kiwi's 12 kHz passband is 20 to 30 dB below its noise
#: and used to drag the floor down and the noise up into near-white.
LEVEL_EDGE_SKIP = 0.125


#: At most this many frequency columns (adjacent FFT bins averaged).
MAX_COLUMNS = 1024


#: At most this many rows; rows are at least MIN_ROW_S apart.
MAX_ROWS = 1200


MIN_ROW_S = 0.5


FILL_DB = -200.0


class BandWaterfall:
    """Scrolling, column-reduced spectrogram shared by the radio thread
    (:meth:`push`) and the GUI (:meth:`snapshot`)."""

    def __init__(self, span_s: float = DEFAULT_MINUTES * 60.0,
                 max_columns: int = MAX_COLUMNS, max_rows: int = MAX_ROWS):
        self._lock = threading.Lock()
        self.max_columns = int(max_columns)
        self.max_rows = int(max_rows)
        #: Set by the window: True only while it is shown with Waterfall on.
        self.wanted = False
        self.version = 0
        self._geom = None
        self.set_span(span_s)

    # Geometry ---------------------------------------------------------------
    def set_span(self, span_s: float) -> None:
        """Change the history length, keeping the rows already recorded."""
        with self._lock:
            old = self._rows_locked()
            self.span_s = float(span_s)
            self.row_s = max(MIN_ROW_S, self.span_s / self.max_rows)
            self.n_rows = max(2, int(math.ceil(self.span_s / self.row_s)))
            self._reset_locked(self._geom)
            if old is not None and self.buf is not None:
                self._regrid_locked(*old)

    def _rows_locked(self):
        """``(rows oldest first, row_s, t_last)`` or None."""
        if getattr(self, "buf", None) is None or not getattr(self, "n", 0):
            return None
        idx = (self.head - self.n + np.arange(self.n)) % self.n_rows
        return self.buf[idx].copy(), self.row_s, self.t_last

    def _regrid_locked(self, rows, old_row_s: float, t_last: float) -> None:
        """Put old rows onto the new row spacing (newest row stays newest)."""
        if rows.shape[1] != self.n_cols:
            return
        n_old = rows.shape[0]
        old_start = t_last - (n_old - 1) * old_row_s       # start time of rows[0]
        n_new = min(self.n_rows,
                    int((t_last - old_start) / self.row_s) + 1)
        for j in range(n_new):
            t = t_last - (n_new - 1 - j) * self.row_s
            lo = int(math.floor((t - old_start) / old_row_s + 1e-9))
            hi = int(math.floor((t + self.row_s - old_start) / old_row_s - 1e-9))
            lo, hi = max(0, lo), min(n_old - 1, max(lo, hi))
            seg = rows[lo:hi + 1]
            real = seg[(seg > FILL_DB + 1.0).any(axis=1)] if seg.size else seg
            self.buf[j] = real.max(axis=0) if real.shape[0] else FILL_DB
        self.head = n_new % self.n_rows
        self.n = n_new
        self.t_last = float(t_last)
        self.version += 1

    def _reset_locked(self, geom) -> None:
        self._geom = geom                     # (n_bins, center_mhz, fs)
        self.buf = None
        self.head = 0                         # next row to write
        self.n = 0
        self.t_last = None                    # start time of the newest row
        self._acc = None
        self._acc_n = 0
        self._acc_t0 = None
        self.version += 1
        if geom is not None:
            n_bins = geom[0]
            self.factor = max(1, int(math.ceil(n_bins / self.max_columns)))
            self.n_cols = n_bins // self.factor
            self.buf = np.full((self.n_rows, self.n_cols), FILL_DB, dtype=np.float32)

    def clear(self) -> None:
        with self._lock:
            self._reset_locked(self._geom)

    # Radio thread -----------------------------------------------------------
    def push(self, magnitude, t: float, center_mhz: float, fs: float) -> None:
        """Add one fftshifted FFT magnitude spectrum taken at UTC ``t``."""
        mag = np.asarray(magnitude, dtype=np.float32).reshape(-1)
        geom = (int(mag.shape[0]), round(float(center_mhz), 9), float(fs))
        with self._lock:
            if geom != self._geom:
                self._reset_locked(geom)
            if self._acc_t0 is None or t < self._acc_t0:
                self._acc = np.zeros(mag.shape[0], dtype=np.float64)
                self._acc_n = 0
                self._acc_t0 = float(t)
            self._acc += mag.astype(np.float64) ** 2
            self._acc_n += 1
            if t - self._acc_t0 >= self.row_s:
                self._finish_row_locked()

    def _finish_row_locked(self) -> None:
        p = self._acc / max(1, self._acc_n)
        f = self.factor
        p = p[: self.n_cols * f].reshape(self.n_cols, f).mean(axis=1)
        row = (10.0 * np.log10(p + 1e-20)).astype(np.float32)
        t_row = self._acc_t0
        self._acc = np.zeros_like(self._acc)
        self._acc_n = 0
        self._acc_t0 = None
        if self.t_last is not None:
            k = int(round((t_row - self.t_last) / self.row_s))
            if k <= 0 or k > 4 * self.n_rows:      # time went back or far ahead
                self._reset_locked(self._geom)
            else:
                for _ in range(min(k - 1, self.n_rows)):   # a gap: blank rows
                    self.buf[self.head] = FILL_DB
                    self.head = (self.head + 1) % self.n_rows
                    self.n = min(self.n + 1, self.n_rows)
                t_row = self.t_last + k * self.row_s       # keep rows evenly spaced
        self.buf[self.head] = row
        self.head = (self.head + 1) % self.n_rows
        self.n = min(self.n + 1, self.n_rows)
        self.t_last = float(t_row)
        self.version += 1

    # GUI --------------------------------------------------------------------
    def snapshot(self):
        """``(rows, t0, t1, f0_mhz, f1_mhz)`` with rows oldest first, or None.

        ``rows`` is ``(n, n_cols)`` dB; row ``i`` covers
        ``t0 + i*row_s … t0 + (i+1)*row_s``; columns span ``f0…f1`` MHz.
        """
        with self._lock:
            if self.buf is None or self.n == 0 or self._geom is None:
                return None
            n = self.n
            idx = (self.head - n + np.arange(n)) % self.n_rows
            rows = self.buf[idx].copy()
            t1 = self.t_last + self.row_s
            t0 = t1 - n * self.row_s
            n_bins, center, fs = self._geom
            df = fs / n_bins
            f0 = center * 1e6 - fs / 2.0 - df / 2.0
            f1 = f0 + self.n_cols * self.factor * df
        return rows, t0, t1, f0 / 1e6, f1 / 1e6

    def span_mhz(self):
        with self._lock:
            if self._geom is None:
                return None
            _n, center, fs = self._geom
            return center - fs / 2e6, center + fs / 2e6


def resample_image(image: np.ndarray, out_x: int, out_y: int,
                   fill: float = FILL_DB) -> np.ndarray:
    """Resize a 2-D array to ``(out_x, out_y)``.

    Area-averages when shrinking (so a 0/1 row pattern becomes mid-grey, not
    thick streaks) and interpolates when stretching.  Gap rows at
    :data:`FILL_DB` are left out of the average so they do not pull
    neighbours to white.
    """
    img = np.asarray(image, dtype=np.float32)
    if img.ndim != 2:
        raise ValueError("resample_image expects a 2-D array")
    out_x = max(1, int(out_x))
    out_y = max(1, int(out_y))
    if img.shape == (out_x, out_y):
        return img
    out = img
    if out_x != out.shape[0]:
        out = _resample_axis(out, out_x, axis=0, fill=fill)
    if out_y != out.shape[1]:
        out = _resample_axis(out, out_y, axis=1, fill=fill)
    return np.ascontiguousarray(out, dtype=np.float32)


def _resample_axis(a: np.ndarray, out_n: int, axis: int,
                   fill: float = FILL_DB) -> np.ndarray:
    a = np.moveaxis(np.asarray(a, dtype=np.float64), axis, -1)
    n = a.shape[-1]
    if out_n == n:
        return np.moveaxis(a, -1, axis)
    real = a > (fill + 1.0)
    if out_n < n:
        weights = real.astype(np.float64)
        values = np.where(real, a, 0.0)
        zeros = np.zeros(a.shape[:-1] + (1,), dtype=np.float64)
        c_v = np.concatenate([zeros, np.cumsum(values, axis=-1)], axis=-1)
        c_w = np.concatenate([zeros, np.cumsum(weights, axis=-1)], axis=-1)
        edges = np.linspace(0.0, n, out_n + 1)

        def _at(c, x):
            x = np.clip(x, 0.0, n)
            i0 = np.floor(x).astype(np.intp)
            frac = x - i0
            i1 = np.minimum(i0 + 1, n)
            return np.take(c, i0, axis=-1) * (1.0 - frac) + np.take(c, i1, axis=-1) * frac

        integ = _at(c_v, edges[1:]) - _at(c_v, edges[:-1])
        cov = _at(c_w, edges[1:]) - _at(c_w, edges[:-1])
        out = np.full_like(integ, fill)
        np.divide(integ, cov, out=out, where=cov > 1e-12)
    else:
        xp = np.linspace(0.0, n - 1.0, out_n)
        i0 = np.floor(xp).astype(np.intp)
        frac = xp - i0
        i1 = np.minimum(i0 + 1, n - 1)
        g0, g1 = np.take(a, i0, axis=-1), np.take(a, i1, axis=-1)
        r0, r1 = np.take(real, i0, axis=-1), np.take(real, i1, axis=-1)
        out = np.where(
            r0 & r1, g0 * (1.0 - frac) + g1 * frac,
            np.where(r0, g0, np.where(r1, g1, fill)),
        )
    return np.moveaxis(out, -1, axis)


class WaterfallImageItem(pg.ImageItem):
    """ImageItem that resamples to the screen so a resize does not streak.

    Qt paints with nearest-neighbour scaling, so each waterfall row becomes a
    thick horizontal band when the pane is taller than the number of rows,
    and rows are skipped when it is shorter.  This item area-averages when
    shrinking and interpolates when stretching, then paints with a smooth
    transform for any leftover fraction of a pixel.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._resample_key = None

    def _device_size(self):
        if self.image is None:
            return None
        shape = (self.image.shape[:2] if self.axisOrder == "col-major"
                 else self.image.shape[:2][::-1])
        origin = self.mapToDevice(QtCore.QPointF(0, 0))
        x = self.mapToDevice(QtCore.QPointF(shape[0], 0))
        y = self.mapToDevice(QtCore.QPointF(0, shape[1]))
        if origin is None or x is None or y is None:
            return None
        w = max(1, int(round(QtCore.QLineF(origin, x).length())))
        h = max(1, int(round(QtCore.QLineF(origin, y).length())))
        return (min(w, 16384), min(h, 16384))

    def viewTransformChanged(self):
        super().viewTransformChanged()
        key = self._device_size()
        if key != self._resample_key:
            self._renderRequired = True
            self.update()

    def render(self):
        key = self._device_size()
        src = self.image
        if src is None or src.ndim != 2 or key is None:
            self._resample_key = key
            return super().render()
        out_w, out_h = key
        target = (out_w, out_h) if self.axisOrder == "col-major" else (out_h, out_w)
        if src.shape != target:
            resampled = resample_image(src, target[0], target[1])
        else:
            resampled = src
        self._resample_key = key
        self.image = resampled
        try:
            super().render()
        finally:
            self.image = src

    def paint(self, painter, *args):
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
        super().paint(painter, *args)


def color_levels(rows: np.ndarray, shade: float | None = None) -> tuple[float, float]:
    """Colour-scale ends: the noise floor at ``shade`` of the scale … +RANGE_DB.

    ``shade`` is the Noise slider (0 = white, 1 = navy).  The default is
    :data:`DEFAULT_NOISE_SHADE`, a pale blue-grey.
    """
    shade = clamp_noise_shade(DEFAULT_NOISE_SHADE if shade is None else shade)
    sample = rows[:: max(1, rows.shape[0] // 64)]
    n_cols = sample.shape[-1] if sample.ndim > 1 else 0
    skip = int(n_cols * LEVEL_EDGE_SKIP)
    if n_cols >= 32 and skip:
        sample = sample[:, skip:n_cols - skip]
    sample = sample[sample > FILL_DB + 1.0]
    if sample.size == 0:
        return (-130.0, -100.0)
    lo = float(np.percentile(sample, 30)) - shade * LEVEL_RANGE_DB
    return lo, lo + LEVEL_RANGE_DB


def push_spectrum(eng, magnitude, t: float) -> None:
    """Radio-thread entry point (processing.py), only called while wanted."""
    wf = getattr(eng, "_band_wf", None)
    if wf is None:
        return
    from ...dsp.waterfall import occupied_spectrum
    row, fs = occupied_spectrum(
        magnitude,
        float(getattr(eng, "sample_rate", 48000.0)),
        getattr(eng, "bandwidth_hz", None),
    )
    wf.push(row, t, float(getattr(eng, "center_freq_mhz", 0.0)), fs)
