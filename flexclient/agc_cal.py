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
"""Set the receive level of WS Skim's OWN slice for WSJT-X: AGC off, and the
level adjusted until WSJT-X's input meter reads about 20 dB on the noise.

Why
---
On Dec 6, 2026 the WSJT-X fed by WS Skim's slice read every FT8 signal on a
busy 40 m band about 7-9 dB weaker than WS Skim's own decoder and missed most
signals below about -17 dB.  The slice had a high AGC-T with the AGC acting;
with AGC-T 25 the gap was about 1 dB.  A knee search ("turn AGC-T down until
the level starts to drop") landed at AGC-T 50 and was still clearly worse
than 25, so it is the wrong method for FT8.

How (the FlexRadio community method for FT8, which Jeff set up by hand)
-----------------------------------------------------------------------
* ``slice set <our slice> agc_mode=off``: the AGC is not working at all
  (FlexRadio: "when the AGC is off ... you're adding a fixed amount of gain";
  Steve N5AC: "The only time I run with AGC off is for digital modes").
  Nothing then raises the noise between the signals or pushes weak ones down.
* With the AGC off the AGC-T slider is a fixed gain.  In the SmartSDR API that
  gain is ``agc_off_level`` (0-100) while the AGC is off; ``agc_threshold``
  is the AGC-on setting (the Flex slider shows whichever applies).  Both are
  set to the same number in one command, so the slider reads right either way.
* The level is moved until the quiet moments of the DAX audio (the gap at the
  end of each 15 s FT8 period; the lowest-power second of a 16 s capture) read
  ``TARGET_METER_DB`` = 20 dB on WSJT-X's input meter, within +/-3 dB.
  WSJT-X's meter is 10*log10 of the mean square of the 16-bit sample values
  (lib/symspec.f90: ``pxdb = 10*log10(sq/(k-k0))``, ``sq`` the sum of the
  squares of ``id2``; the peak mark is ``20*log10(max|x|)``), so the float
  audio (full scale 1.0) is multiplied by 32768 first.
* Headroom: if the strongest samples of the busy part come within 3 dB of
  full scale (peak above -3 dBFS), the level is lowered a little, never below
  ``MIN_NOISE_DB`` on the noise.  Both levels are logged.
* If the audio cannot be measured, or the level cannot be brought into range,
  the slice stays AGC off at level ``FALLBACK_LEVEL`` (20).

Only ``slice set <our slice> agc_mode=off`` and ``slice set <our slice>
agc_off_level=N agc_threshold=N`` are ever sent, only for the slice WS Skim
created (``OwnedPan`` checks it against a non-empty radio snapshot).  The pan
IQ is taken before the AGC, so the level has to come from the slice's DAX
audio (ws_skim/agc_audio.py).
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple

import numpy as np

log = logging.getLogger("flexclient.agc_cal")

# ── parameters (see the module docstring) ────────────────────────────────────
#: Noise (quiet-moment) level wanted on WSJT-X's input meter, and how far off
#: is acceptable (dB).
TARGET_METER_DB = 20.0
TOLERANCE_DB = 3.0
#: Strongest sample allowed in the busy part, dBFS (16-bit full scale = 0).
PEAK_LIMIT_DBFS = -3.0
#: Lowering the level for headroom never takes the noise below this (dB on the
#: meter): under it the 16-bit rounding noise starts to matter.
MIN_NOISE_DB = 10.0
#: Level used first, and when the audio cannot be measured (Jeff's setting).
FALLBACK_LEVEL = 20
START_LEVEL = FALLBACK_LEVEL
MIN_LEVEL = 0
MAX_LEVEL = 100
#: First guess of the audio change per level point (dB); learned as it goes.
DEFAULT_SLOPE_DB = 0.5
SLOPE_RANGE_DB = (0.1, 3.0)
#: Largest move per step (level points) and most measurements for one search.
MAX_STEP = 30
MAX_MEASUREMENTS = 9
#: Audio rate, capture length (more than one 15 s FT8 period, so it holds the
#: quiet gap) and the block size the power is averaged in.
AUDIO_RATE = 12_000
CAPTURE_S = 16.0
BLOCK_S = 0.5
QUIET_BLOCKS = 2                 # the quiet / busy window is 2 blocks = 1 s
#: Seconds thrown away after each change, before measuring.
SETTLE_S = 0.5
#: 16-bit full scale (the float audio is 1.0 = this).
FULL_SCALE = 32768.0

STATUS_RUNNING = "Setting the receive level for WSJT-X…"


def clamp_level(v) -> int:
    return int(max(MIN_LEVEL, min(MAX_LEVEL, round(float(v)))))


# ── the levels, as WSJT-X's meter reads them ─────────────────────────────────

@dataclass
class Levels:
    """What one capture read, in WSJT-X meter terms."""
    noise_db: float        # lowest-power second (the gap between periods)
    busy_db: float         # highest-power second
    peak_dbfs: float       # strongest single sample, dB re 16-bit full scale


def meter_db(samples: np.ndarray) -> Optional[float]:
    """WSJT-X's input meter for ``samples`` (float, full scale 1.0):
    10*log10 of the mean square of the 16-bit values.  None for silence."""
    x = np.asarray(samples, dtype=np.float64).ravel() * FULL_SCALE
    if x.size == 0:
        return None
    ms = float(np.mean(x * x))
    if not np.isfinite(ms) or ms <= 0.0:
        return None
    return 10.0 * math.log10(ms)


def measure_levels(samples: np.ndarray, rate: int = AUDIO_RATE,
                   block_s: float = BLOCK_S, window_blocks: int = QUIET_BLOCKS
                   ) -> Optional[Levels]:
    """Noise (quietest second), busy (loudest second) and peak of a capture.
    None when it is silent or too short for two windows."""
    x = np.asarray(samples, dtype=np.float64).ravel()
    nb = max(1, int(round(block_s * rate)))
    nblocks = x.size // nb
    if nblocks < window_blocks + 1:
        return None
    peak = float(np.max(np.abs(x)))
    if not np.isfinite(peak) or peak <= 0.0:
        return None
    ms = np.mean((x[: nblocks * nb].reshape(nblocks, nb) * FULL_SCALE) ** 2, axis=1)
    k = np.ones(window_blocks) / window_blocks
    win = np.convolve(ms, k, mode="valid")           # power of each sliding window
    lo, hi = float(np.min(win)), float(np.max(win))
    if lo <= 0.0:
        return None
    return Levels(10.0 * math.log10(lo), 10.0 * math.log10(hi), 20.0 * math.log10(peak))


# ── the search ───────────────────────────────────────────────────────────────

class CalibrationCancelled(Exception):
    """A band change, a new slice or shutdown stopped the search."""


class _Refused(Exception):
    pass


@dataclass
class CalResult:
    level: int
    measured: bool                      # False: the fallback level was used
    levels: Optional[Levels] = None     # the last reading, at ``level``
    headroom_lowered: bool = False
    reason: str = ""
    steps: List[Tuple[int, Optional[Levels]]] = field(default_factory=list)

    def summary(self) -> str:
        if not self.measured:
            return f"AGC off, level {self.level} (fallback: {self.reason})"
        lv = self.levels
        extra = ""
        if self.headroom_lowered:
            extra = "; lowered for headroom"
        if self.reason:
            extra += f"; {self.reason}"
        return (f"AGC off, level {self.level}; noise {lv.noise_db:.1f} dB, busy "
                f"{lv.busy_db:.1f} dB, peak {lv.peak_dbfs:.1f} dBFS on WSJT-X's meter scale"
                f"{extra}")


def find_level(set_level: Callable[[int], bool],
               measure: Callable[[], Optional[Levels]], *,
               target: float = TARGET_METER_DB, tol: float = TOLERANCE_DB,
               peak_limit: float = PEAK_LIMIT_DBFS, min_noise: float = MIN_NOISE_DB,
               start: int = START_LEVEL, fallback: int = FALLBACK_LEVEL,
               max_measurements: int = MAX_MEASUREMENTS,
               cancelled: Callable[[], bool] = lambda: False) -> CalResult:
    """Move the (AGC-off) level until the noise reads ``target`` dB +/- ``tol``,
    then lower it if the busy peaks leave no headroom.

    ``set_level(n)`` applies a level (False: refused, e.g. not our slice);
    ``measure()`` returns the levels over a fresh capture (None: no usable
    audio).  The final level is always applied before returning (the fallback
    when nothing could be measured).  Raises ``CalibrationCancelled`` when
    ``cancelled()`` turns true (nothing more is set then)."""
    steps: List[Tuple[int, Optional[Levels]]] = []

    def check():
        if cancelled():
            raise CalibrationCancelled()

    def apply(n: int):
        check()
        if not set_level(clamp_level(n)):
            raise _Refused()

    def take(n: int) -> Optional[Levels]:
        apply(n)
        check()
        lv = measure()
        steps.append((clamp_level(n), lv))
        return lv

    def fall_back(reason: str) -> CalResult:
        n = clamp_level(fallback)
        check()
        set_level(n)
        res = CalResult(n, False, None, False, reason, steps)
        log.warning("WS Skim slice receive level: %s; steps %s", res.summary(), _fmt(steps))
        return res

    try:
        n = clamp_level(start)
        slope = DEFAULT_SLOPE_DB
        prev: Optional[Tuple[int, Levels]] = None
        lv = None
        count = 0
        while True:
            lv = take(n)
            count += 1
            if lv is None:
                return fall_back("no audio from the slice to measure")
            err = target - lv.noise_db
            if abs(err) <= tol:
                break
            if prev is not None and prev[0] != n:
                s = (lv.noise_db - prev[1].noise_db) / (n - prev[0])
                if SLOPE_RANGE_DB[0] <= s <= SLOPE_RANGE_DB[1]:
                    slope = s
            step = int(round(err / slope))
            step = max(-MAX_STEP, min(MAX_STEP, step))
            if step == 0:
                step = 1 if err > 0 else -1
            new = clamp_level(n + step)
            if new == n or count >= max_measurements:
                return fall_back(f"could not bring the noise to {target:.0f} dB "
                                 f"(read {lv.noise_db:.1f} dB at level {n})")
            prev = (n, lv)
            n = new

        # Headroom: lower the level while the strongest samples are too close
        # to full scale, as far as the noise allows.
        lowered = False
        reason = ""
        while lv.peak_dbfs > peak_limit and count < max_measurements + 3:
            excess = lv.peak_dbfs - peak_limit + 1.0
            if lv.noise_db - excess < min_noise:
                excess = lv.noise_db - min_noise
                if excess < 1.0:
                    reason = (f"peaks reach {lv.peak_dbfs:.1f} dBFS but the noise cannot "
                              f"go lower")
                    break
            drop = max(1, int(math.ceil(excess / slope)))
            new = clamp_level(n - drop)
            if new == n:
                reason = f"peaks reach {lv.peak_dbfs:.1f} dBFS at the lowest level"
                break
            prev = (n, lv)
            lv2 = take(new)
            count += 1
            if lv2 is None:
                apply(n)                  # keep the in-range level
                reason = "audio stopped while checking the headroom"
                break
            if new != prev[0]:
                s = (prev[1].noise_db - lv2.noise_db) / (prev[0] - new)
                if SLOPE_RANGE_DB[0] <= s <= SLOPE_RANGE_DB[1]:
                    slope = s
            n, lv = new, lv2
            lowered = True
        res = CalResult(n, True, lv, lowered, reason, steps)
        check()
        set_level(n)                      # the level of the last reading, for certain
        if reason:
            log.warning("WS Skim slice receive level: %s", res.summary())
        log.info("WS Skim slice receive level: %s; steps %s", res.summary(), _fmt(steps))
        return res
    except _Refused:
        log.warning("Receive level setting stopped: the radio or the own-slice check "
                    "refused a change")
        return CalResult(clamp_level(fallback), False, None, False,
                         "WS Skim's slice could not be changed", steps)


def _fmt(steps) -> str:
    return ", ".join(
        f"{a}:—" if lv is None else f"{a}:{lv.noise_db:.1f}/{lv.busy_db:.1f}/{lv.peak_dbfs:.1f}"
        for a, lv in steps) + "  (level:noise/busy dB/peak dBFS)"


def make_measure(read: Callable[[float], Optional[np.ndarray]], *,
                 rate: int = AUDIO_RATE, settle_s: float = SETTLE_S,
                 capture_s: float = CAPTURE_S) -> Callable[[], Optional[Levels]]:
    """``measure()`` for ``find_level`` from an audio reader.

    ``read(seconds)`` returns the next ``seconds`` of mono audio (full scale
    1.0) at ``rate``, starting from the moment it is called (older audio is
    thrown away); None when there is no audio.  One capture is longer than
    an FT8 period, so it always holds the quiet gap between two periods."""
    def measure() -> Optional[Levels]:
        if settle_s > 0 and read(settle_s) is None:   # drop what the last change left
            return None
        x = read(capture_s)
        if x is None:
            return None
        return measure_levels(x, rate)
    return measure


# ── slice settings: log and watch ────────────────────────────────────────────

#: Slice status keys worth logging for WSJT-X.
SLICE_SETTING_KEYS = ("agc_mode", "agc_threshold", "agc_off_level", "filter_lo",
                      "filter_hi", "dax", "audio_level", "mode", "rxant")


def describe_slice(settings: dict) -> str:
    s = settings
    return (f"agc_mode={s.get('agc_mode', '?')} agc_threshold={s.get('agc_threshold', '?')} "
            f"agc_off_level={s.get('agc_off_level', '?')} "
            f"filter={s.get('filter_lo', '?')}..{s.get('filter_hi', '?')} Hz "
            f"dax={s.get('dax', '?')} audio_level={s.get('audio_level', '?')} "
            f"mode={s.get('mode', '?')} rxant={s.get('rxant', '?')}")
