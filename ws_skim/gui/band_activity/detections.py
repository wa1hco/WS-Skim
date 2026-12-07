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
"""Band Activity detections: decode and IQ-record conversion and the time-windowed store.
"""

from __future__ import annotations
import math
import time
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
from .settings import DEFAULT_MINUTES
from .modes import MODE_ORDER, MODE_SPAN_S, MODE_WIDTH_HZ
log = logging.getLogger(__name__)


#: Share of the period a marker fills (a small gap between periods).
MARK_FILL = 0.86


@dataclass
class Detection:
    mode: str
    t0: float              # UTC seconds, top/bottom of the marker
    t1: float
    f_lo_mhz: float
    f_hi_mhz: float
    freq_mhz: float        # reported frequency (FT8/FT4 tone 0, MSK144 centre)
    when: float            # UTC of the period start (MSK144: the ping)
    call: str = ""
    grid: str = ""
    snr_db: int | None = None
    message: str = ""

    @property
    def f_mid_mhz(self) -> float:
        return 0.5 * (self.f_lo_mhz + self.f_hi_mhz)

    def tooltip(self) -> str:
        hms = time.strftime("%H:%M:%S", time.gmtime(self.when))
        snr = f"{self.snr_db:+d} dB" if self.snr_db is not None else "SNR ?"
        lines = [f"{self.call or '?'}   {self.grid or 'no grid'}",
                 f"{self.mode}   {snr}",
                 f"{hms} UTC   {self.freq_mhz:.6f} MHz"]
        if self.message:
            lines.append(self.message)
        return "\n".join(lines)


def _call_and_grid(message: str) -> tuple[str, str]:
    from ..ft8_window import call_from_message
    call = call_from_message(message)
    grid = ""
    try:
        from ...decode.decode_filter import parse_message
        p = parse_message(message or "")
        if p is not None and p.grid:
            grid = p.grid
    except Exception:
        log.debug('%s: ignored error', '_call_and_grid', exc_info=True)
    return call, grid


def _period_marker(start: float, period_s: float) -> tuple[float, float]:
    pad = period_s * (1.0 - MARK_FILL) / 2.0
    return start + pad, start + period_s - pad


def detection_from_decode(d) -> Detection:
    """One FT8/FT4 ``ft8_decode.Decode`` (already through the filter)."""
    mode = str(d.mode)
    period = MODE_SPAN_S.get(mode, 15.0)
    start = math.floor(float(d.period_start_utc) / period + 1e-9) * period
    t0, t1 = _period_marker(start, period)
    rf = float(d.rf_hz)
    call, grid = _call_and_grid(d.message)
    return Detection(mode, t0, t1, rf / 1e6, (rf + MODE_WIDTH_HZ.get(mode, 50.0)) / 1e6,
                     rf / 1e6, start, call, grid, int(d.snr_db), str(d.message))


def record_time(rec: dict, now: float | None = None) -> float:
    """UTC seconds of a decode-queue record (period time + ``t_sec``)."""
    now = time.time() if now is None else float(now)
    ts = rec.get("timestamp")
    base = None
    if ts:
        try:
            base = datetime.strptime(str(ts), "%Y-%m-%d_%H:%M:%S").replace(
                tzinfo=timezone.utc).timestamp()
        except ValueError:
            base = None
    if base is None and rec.get("utc_time"):
        try:
            h, m, s = (int(x) for x in str(rec["utc_time"]).split(":"))
            day = datetime.fromtimestamp(now, tz=timezone.utc).replace(
                hour=0, minute=0, second=0, microsecond=0).timestamp()
            base = day + h * 3600 + m * 60 + s
            if base > now + 600:                  # just before midnight UTC
                base -= 86400
        except (TypeError, ValueError):
            base = None
    if base is None:
        return now
    if rec.get("mode") == "MSK144":
        try:
            base += float(rec.get("t_sec") or 0.0)
        except (TypeError, ValueError):
            pass
    return base


#: Modes whose decodes come from the averaging hook, as decode-queue records.
AVERAGED_MODES = ("Q65", "JT65", "JT4")


def _averaged_detection(rec: dict, now: float | None) -> Detection | None:
    """A Q65 / JT65 / JT4 decode-queue record: a marker for its period, as wide as
    its submode (the record's ``sub_mode`` and ``tr_period``)."""
    if rec.get("rejected") or not (rec.get("decoded") or rec.get("outcome") == "decoded"):
        return None
    mode = str(rec["mode"])
    try:
        f = float(rec["radio_khz"]) / 1000.0
    except (KeyError, TypeError, ValueError):
        return None
    period = MODE_SPAN_S[mode]
    width = MODE_WIDTH_HZ[mode]
    try:
        from ...decode import modes as _m
        if rec.get("tr_period"):
            period = float(rec["tr_period"])
        if rec.get("sub_mode"):
            if mode == "Q65":
                width = _m.get(f"Q65-{int(period)}{rec['sub_mode']}").bandwidth_hz
            else:                                  # JT65 or JT4
                width = _m.get(f"{mode}{rec['sub_mode']}").bandwidth_hz
    except (KeyError, TypeError, ValueError):
        pass
    start = record_time(rec, now)
    t0, t1 = _period_marker(start, period)
    msg = str(rec.get("message") or "")
    call, grid = _call_and_grid(msg)
    snr = rec.get("jt9_snr")
    try:
        snr = int(snr) if snr is not None else None
    except (TypeError, ValueError):
        snr = None
    return Detection(mode, t0, t1, f, f + width / 1e6, f, start, call, grid, snr, msg)


def detection_from_record(rec: dict, now: float | None = None) -> Detection | None:
    """An MSK144, Q65, JT65 or JT4 decode-queue record; None for anything else.

    FT8/FT4 records are skipped here: they arrive from ``PeriodResult``.
    """
    if isinstance(rec, dict) and rec.get("mode") in AVERAGED_MODES:
        return _averaged_detection(rec, now)
    if not isinstance(rec, dict) or rec.get("mode", "MSK144") != "MSK144":
        return None
    if rec.get("rejected") or not (rec.get("decoded") or rec.get("outcome") == "decoded"):
        return None
    try:
        f = float(rec["radio_khz"]) / 1000.0
    except (KeyError, TypeError, ValueError):
        return None
    t = record_time(rec, now)
    half = MODE_SPAN_S["MSK144"] / 2.0
    hw = MODE_WIDTH_HZ["MSK144"] / 2e6
    msg = str(rec.get("message") or "")
    call, grid = _call_and_grid(msg)
    snr = rec.get("jt9_snr")
    try:
        snr = int(snr) if snr is not None else None
    except (TypeError, ValueError):
        snr = None
    return Detection("MSK144", t - half, t + half, f - hw, f + hw, f, t,
                     call, grid, snr, msg)


class DetectionStore:
    """Decodes of every mode for the history span."""

    def __init__(self, span_s: float = DEFAULT_MINUTES * 60.0):
        self.span_s = float(span_s)
        self.items: list[Detection] = []
        self._periods: dict[tuple, list[Detection]] = {}
        self.version = 0

    def set_span(self, span_s: float) -> None:
        self.span_s = float(span_s)
        self.trim()

    def add_period_result(self, res) -> bool:
        """Record an FT8/FT4 period's kept decodes (``res.rejected`` never)."""
        if res is None or not getattr(res, "decoded", False):
            return False
        decodes = list(getattr(res, "decodes", []) or [])
        mode = str(res.mode)
        key = (mode, round(float(res.period_start_utc), 3))
        dets = [detection_from_decode(d) for d in decodes]
        old = self._periods.get(key)
        if old is not None and len(old) == len(dets):
            return False
        if old:
            ids = {id(x) for x in old}
            self.items = [x for x in self.items if id(x) not in ids]
        self._periods[key] = dets
        self.items.extend(dets)
        self.version += 1
        return True

    def add(self, det: Detection | None) -> bool:
        if det is None:
            return False
        self.items.append(det)
        self.version += 1
        return True

    def newest(self) -> float | None:
        return max((d.t1 for d in self.items), default=None)

    def trim(self, now: float | None = None) -> None:
        ref = now if now is not None else self.newest()
        if ref is None:
            return
        keep_from = ref - self.span_s
        n = len(self.items)
        self.items = [d for d in self.items if d.t1 >= keep_from]
        self._periods = {k: v for k, v in self._periods.items()
                         if k[1] >= keep_from - 60.0}
        if len(self.items) != n:
            self.version += 1

    def nearest(self, f_mhz: float, t: float, f_tol_mhz: float, t_tol_s: float):
        best, best_d = None, None
        for d in self.items:
            if not (d.t0 - t_tol_s <= t <= d.t1 + t_tol_s):
                continue
            if not (d.f_lo_mhz - f_tol_mhz <= f_mhz <= d.f_hi_mhz + f_tol_mhz):
                continue
            dist = abs(f_mhz - d.f_mid_mhz) / max(f_tol_mhz, 1e-9) \
                + abs(t - 0.5 * (d.t0 + d.t1)) / max(t_tol_s, 1e-9) * 1e-3
            if best_d is None or dist < best_d:
                best, best_d = d, dist
        return best

    def counts(self) -> dict[str, int]:
        out = {m: 0 for m in MODE_ORDER}
        for d in self.items:
            out[d.mode] = out.get(d.mode, 0) + 1
        return out
