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
"""Send detector candidates to jt9, with a short average for the misses.

One :class:`DecoderRouter` call handles one T/R period:

1. **Single period.**  Every candidate's 12 kHz audio for the period is
   written as a WAV named for the period's UTC start the way WSJT-X names
   them (:func:`wav_name`) and decoded
   by jt9 with the mode's flags from :mod:`ws_skim.decode.modes`.
2. **Short average.**  Candidates that failed and whose mode averages
   (Q65, JT65, JT4) get one more jt9 run over the last :attr:`avg_periods`
   *same-parity* periods (the period plus the ones 2, 4, 6, 8 periods back),
   oldest first, with the averaging bit (16) set in ``-d``.  jt9 keeps the
   average across the files of one run and reads each file's T/R sequence
   from its name, so the run is stateless: nothing carries over between
   calls.  All failed JT65 / JT4 candidates are averaged (a few seconds of
   CPU each); for Q65 only the best :attr:`q65_average_max` failed
   candidates by score (a failing 5-file Q65-60 run costs 10-13 s).
3. Each message is reported once, at its newest decode: per (mode family,
   message) only the newest period is kept, and a message already reported
   for that period or a later one is dropped.

Runs go through a thread pool of at most half the CPU cores.

Audio comes from the caller: ``audio_for(candidate, period_start_utc)``
returns that candidate's period as float 12 kHz samples, aligned so sample 0
is the period start, or ``None`` when that period is not in the history.
The router never looks at the radio or the GUI.

Measured on the fork's jt9 (step 1, 2026-11-27): averaging 5 periods buys
about 1 dB for Q65 without callsign knowledge, 3.6 dB for JT65A and 2.4 dB
for JT4A.  Longer averages and Q65-120/300 are left to a WSJT-X instance
working a sked.

This module is not wired into the live engine yet; FT8 / FT4 / MSK144
decoding is unchanged.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import tempfile
import wave
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Sequence

import numpy as np

from . import modes as _modes

log = logging.getLogger(__name__)

AUDIO_FS = _modes.AUDIO_FS
#: Periods in one short average (the current one included).
AVG_PERIODS = 5
#: Failed Q65 candidates averaged per period, best score first.
Q65_AVERAGE_MAX = 2
#: Fewest same-parity periods worth an averaging run.
MIN_AVG_PERIODS = 2
JT9_DEPTH = 3
#: Wall-clock limit per jt9 run.  A failing 5-file Q65-60 run took 13 s.
JT9_TIMEOUT_S = 60.0
WAV_RMS = 1000.0
#: Messages remembered (with the newest period reported) so a decode found
#: again by the next period's average, which re-reads older files, is not
#: reported a second time.
SEEN_KEYS = 4096

# jt9 decode line: UTC (HHMM or HHMMSS), SNR, DT, audio Hz, mode char(s), rest.
_LINE_RE = re.compile(
    r"^\s*(?P<utc>[\d*]{4,6})\s+(?P<snr>-?\d+)\s+(?P<dt>-?\d+(?:\.\d+)?)\s+(?P<af>\d+)"
    r"\s+(?P<mc>\S+)\s(?P<rest>.*)$")
_FINISHED_RE = re.compile(r"^\s*<DecodeFinished>")
_Q65_FLAG_RE = re.compile(r"^q(?P<ap>\d)(?P<n>\d*)$")
_JT4_FLAG_RE = re.compile(r"^f(?P<n>\d*)$")
_AP_FLAG_RE = re.compile(r"^a(?P<ap>\d)$")


@dataclass(frozen=True)
class Candidate:
    """One detected signal to decode.

    ``audio_hz`` is the detector's tone-0 (sync tone) estimate in the 12 kHz
    audio the caller hands over; ``score`` ranks candidates for the capped
    Q65 averaging.  ``key`` is free for the caller (e.g. an RF frequency or
    channel id) and is passed back to ``audio_for`` unchanged.
    """
    mode: str
    audio_hz: float
    score: float = 0.0
    key: object = None


@dataclass(frozen=True)
class RouterDecode:
    mode: str                  # table name of the candidate ("Q65-60A")
    family: str
    period_start_utc: float
    snr_db: int
    dt_s: float
    audio_hz: int
    message: str
    averaged: bool = False
    n_avg: int = 1             # periods jt9 reports in the average (1 = single)
    ap: int = 0                # a-priori type jt9 used (0 = none)
    candidate: Candidate | None = field(default=None, compare=False)

    @property
    def message_key(self) -> tuple:
        return (self.family, self.message)


AudioProvider = Callable[[Candidate, float], "np.ndarray | None"]


# ── WAV naming and writing ──────────────────────────────────────────────


def wav_name(period_start_utc: float, period_s: float) -> str:
    """WSJT-X's own name for a period WAV: ``YYMMDD_HHMM.wav`` for 60 s
    periods, ``YYMMDD_HHMMSS.wav`` for shorter ones (UTC of the period start).

    jt9 takes each file's UTC, and so its T/R sequence, from this name.  The
    form matters: JT65 picks same-sequence periods by ``mod(nutc, 2)``, which
    is the minute only for ``HHMM``; Q65 and JT4 convert either form
    (``jt9_input_validation.f90`` ``adjust_wav_nutc``).
    """
    t = datetime.fromtimestamp(round(period_start_utc), tz=timezone.utc)
    return t.strftime("%y%m%d_%H%M" if period_s >= 60 else "%y%m%d_%H%M%S") + ".wav"


def write_wav(path: Path, audio: np.ndarray, scale: float) -> None:
    pcm = np.clip(np.round(np.asarray(audio, dtype=np.float64) * scale),
                  -32767, 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(AUDIO_FS)
        w.writeframes(pcm.tobytes())


def common_scale(clips: Sequence[np.ndarray]) -> float:
    """One gain for every file of a run, so the average sees the periods at
    their true relative levels."""
    sq = [float(np.mean(np.square(c, dtype=np.float64))) for c in clips if c.size]
    rms = float(np.sqrt(np.mean(sq))) if sq else 0.0
    return WAV_RMS / rms if rms > 0 else 0.0


def fit_period(audio: np.ndarray, mode: _modes.ModeSpec) -> np.ndarray:
    """Trim or zero-pad to one period of samples."""
    n = int(round(mode.period_s * AUDIO_FS))
    a = np.asarray(audio, dtype=np.float32).ravel()
    if a.size >= n:
        return a[:n]
    return np.concatenate([a, np.zeros(n - a.size, np.float32)])


# ── jt9 command and output ───────────────────────────────────────────────


def jt9_command(jt9: str, mode: _modes.ModeSpec, audio_hz: float, files: Sequence[Path],
                workdir: Path, depth: int = JT9_DEPTH, average: bool = False,
                tolerance_hz: int | None = None) -> list[str]:
    tol = mode.default_tolerance_hz if tolerance_hz is None else int(tolerance_hz)
    d = depth | _modes.JT9_AVERAGE_BIT if average else depth & ~_modes.JT9_AVERAGE_BIT
    return [jt9, *mode.jt9_mode_args(), "-d", str(d),
            "-f", str(int(round(audio_hz))), "-F", str(tol),
            "-c", "b", "-x", "b",
            "-a", str(workdir), "-t", str(workdir), *[str(f) for f in files]]


def _flags(tokens: list[str]) -> tuple[int, int | None]:
    """(a-priori type, averaged-period count or None) from trailing flags."""
    ap, n = 0, None
    for tok in tokens:
        m = _Q65_FLAG_RE.match(tok)
        if m:
            ap = int(m["ap"])
            n = int(m["n"]) if m["n"] else 1
            continue
        m = _JT4_FLAG_RE.match(tok)
        if m:
            n = int(m["n"]) if m["n"] else 1
            continue
        m = _AP_FLAG_RE.match(tok)
        if m:
            ap = int(m["ap"])
    return ap, n


def parse_jt9_output(stdout: str) -> list[list[tuple[int, float, int, str, int, int | None]]]:
    """Decodes per input file: one list per ``<DecodeFinished>`` block, in
    file order.  Each decode is ``(snr, dt, audio_hz, message, ap, n_avg)``;
    ``n_avg`` is None when jt9 printed no count.  Lines with an empty
    message (JT4 / JT65 sync-only reports) are dropped."""
    blocks: list[list] = [[]]
    for line in stdout.splitlines():
        if _FINISHED_RE.match(line):
            blocks.append([])
            continue
        m = _LINE_RE.match(line)
        if not m:
            continue
        parts = re.split(r"\s{2,}", m["rest"].strip())
        msg = " ".join(parts[0].split()) if parts and parts[0] else ""
        if not msg:
            continue
        ap, n = _flags(" ".join(parts[1:]).split())
        blocks[-1].append((int(m["snr"]), float(m["dt"]), int(m["af"]), msg, ap, n))
    if not blocks[-1] and len(blocks) > 1:
        blocks.pop()
    return blocks


class Jt9Runner:
    """Runs one jt9 command over a set of period WAVs."""

    def __init__(self, jt9_path: str | None = None, timeout_s: float = JT9_TIMEOUT_S):
        if jt9_path is None:
            from .msk144_detection import find_jt9
            jt9_path = find_jt9() or "jt9"
        self.jt9_path = jt9_path
        self.timeout_s = timeout_s

    def run(self, mode: _modes.ModeSpec, audio_hz: float,
            periods: Sequence[tuple[float, np.ndarray]], depth: int, average: bool,
            tolerance_hz: int | None = None):
        """Decode ``periods`` (``(period_start_utc, audio)``, oldest first).
        Returns ``parse_jt9_output`` blocks, one per period."""
        with tempfile.TemporaryDirectory(prefix="skim_router_") as tmp:
            tmpd = Path(tmp)
            clips = [fit_period(a, mode) for _, a in periods]
            scale = common_scale(clips)
            files = []
            for (p0, _), clip in zip(periods, clips):
                f = tmpd / wav_name(p0, mode.period_s)
                write_wav(f, clip, scale)
                files.append(f)
            cmd = jt9_command(self.jt9_path, mode, audio_hz, files, tmpd,
                              depth=depth, average=average, tolerance_hz=tolerance_hz)
            try:
                out = subprocess.run(cmd, capture_output=True, text=True,
                                     timeout=self.timeout_s, cwd=tmp).stdout
            except (OSError, subprocess.TimeoutExpired) as e:
                log.warning("jt9 %s failed: %s", mode.name, e)
                return []
        return parse_jt9_output(out)


def default_workers() -> int:
    """Half the CPU cores, at least one."""
    return max(1, (os.cpu_count() or 2) // 2)


class DecoderRouter:
    """Decode a period's candidates with jt9, then a short average for misses."""

    def __init__(self, runner: Jt9Runner | None = None, *, jt9_path: str | None = None,
                 workers: int | None = None, avg_periods: int = AVG_PERIODS,
                 q65_average_max: int = Q65_AVERAGE_MAX, depth: int = JT9_DEPTH,
                 average: bool = True):
        self.runner = runner if runner is not None else Jt9Runner(jt9_path)
        self.workers = max(1, min(int(workers or default_workers()), default_workers()))
        self.avg_periods = int(avg_periods)
        self.q65_average_max = int(q65_average_max)
        self.depth = int(depth)
        self.average = bool(average)
        self._seen: OrderedDict[tuple, int] = OrderedDict()   # message -> newest period reported

    # The previous same-parity period starts, oldest first, ending at p0.
    def average_period_starts(self, mode: _modes.ModeSpec, period_start_utc: float) -> list[float]:
        step = 2 * mode.period_s if mode.alternating else mode.period_s
        return [period_start_utc - k * step for k in range(self.avg_periods - 1, -1, -1)]

    def choose_for_average(self, failed: Iterable[Candidate]) -> list[Candidate]:
        """All failed JT65 / JT4 candidates, plus the best failed Q65 ones."""
        out, q65 = [], []
        for c in failed:
            m = _modes.get(c.mode)
            if not m.can_average:
                continue
            (q65 if m.family == "Q65" else out).append(c)
        q65.sort(key=lambda c: c.score, reverse=True)
        return out + q65[: self.q65_average_max]

    def decode_period(self, candidates: Sequence[Candidate], audio_for: AudioProvider,
                      period_start_utc: float) -> list[RouterDecode]:
        if not candidates:
            return []
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            singles = list(pool.map(lambda c: self._single(c, audio_for, period_start_utc),
                                    candidates))
            results = [d for ds in singles for d in ds]
            failed = [c for c, ds in zip(candidates, singles) if not ds]
            todo = self.choose_for_average(failed) if self.average else []
            for ds in pool.map(lambda c: self._averaged(c, audio_for, period_start_utc), todo):
                results.extend(ds)
        return self._new_only(results)

    def _single(self, c: Candidate, audio_for: AudioProvider, p0: float) -> list[RouterDecode]:
        mode = _modes.get(c.mode)
        audio = audio_for(c, p0)
        if audio is None:
            return []
        blocks = self.runner.run(mode, c.audio_hz, [(p0, audio)], self.depth, average=False)
        return [self._decode(c, mode, p0, d, averaged=False)
                for blk in blocks[:1] for d in blk]

    def _averaged(self, c: Candidate, audio_for: AudioProvider, p0: float) -> list[RouterDecode]:
        mode = _modes.get(c.mode)
        periods = []
        for p in self.average_period_starts(mode, p0):
            a = audio_for(c, p)
            if a is not None:
                periods.append((p, a))
        if len(periods) < MIN_AVG_PERIODS:
            return []
        blocks = self.runner.run(mode, c.audio_hz, periods, self.depth, average=True)
        out = []
        for i, ((p, _), blk) in enumerate(zip(periods, blocks)):
            out.extend(self._decode(c, mode, p, d, averaged=True, files=i + 1) for d in blk)
        return out

    @staticmethod
    def _decode(c: Candidate, mode: _modes.ModeSpec, p: float, d, averaged: bool,
                files: int = 1) -> RouterDecode:
        snr, dt, af, msg, ap, n = d
        if n is None:          # JT65 prints no count: the files read so far
            n = files
        return RouterDecode(mode=mode.name, family=mode.family, period_start_utc=p,
                            snr_db=snr, dt_s=dt, audio_hz=af, message=msg,
                            averaged=averaged and n > 1, n_avg=n, ap=ap, candidate=c)

    def _new_only(self, results: list[RouterDecode]) -> list[RouterDecode]:
        """Each message once, at its newest decode.

        Per (mode family, message) only the newest period is kept; a decode
        is reported only if that message has not already been reported for
        this period or a later one.  Between equal periods a single-period
        decode beats an averaged one, then the higher SNR wins."""
        best: dict[tuple, RouterDecode] = {}
        for r in results:
            k = r.message_key
            b = best.get(k)
            if b is None or (r.period_start_utc, not r.averaged, r.snr_db) > \
                    (b.period_start_utc, not b.averaged, b.snr_db):
                best[k] = r
        out = []
        for k, r in best.items():
            last = self._seen.get(k)
            if last is not None and last >= round(r.period_start_utc):
                continue
            self._seen[k] = round(r.period_start_utc)
            self._seen.move_to_end(k)
            out.append(r)
        out.sort(key=lambda r: (r.period_start_utc, r.family, r.message))
        while len(self._seen) > SEEN_KEYS:
            self._seen.popitem(last=False)
        return out

    def forget(self) -> None:
        """Drop remembered result keys (e.g. after a band change)."""
        self._seen.clear()


__all__ = ["Candidate", "RouterDecode", "DecoderRouter", "Jt9Runner", "wav_name",
           "jt9_command", "parse_jt9_output", "default_workers"]
