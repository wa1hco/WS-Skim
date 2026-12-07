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
"""Per-period hook: detect Q65 / JT65 / JT4 and send them to the decoder router.

Called once per IQ chunk from the radio thread, next to the FT8 / FT4
dispatcher.  Cheap no-op unless the engine lists averaging
modes: ``eng.average_menu`` (the Mode menu's Q65-15 / Q65-30 / Q65-60 /
JT65 / JT4, with the operator's submode or the band default) or an explicit list of table
names in ``eng.average_modes`` (``\"Q65-60A\"``, ``\"JT65B\"``, ``\"JT4F\"``, …).  Both are
empty by default, so FT8, FT4 and MSK144 behave exactly as before.

When the list is set, this hook:

1. Turns on the 11-minute history ring (:func:`configure_engine_history`).
2. Once a T/R period has ended plus :data:`TAIL_S`, reads that period of
   wideband IQ from the ring (the engine is the buffer's source).
3. Runs the single-period sync-tone detector.
4. Hands candidates to :class:`~ws_skim.decode.decoder_router.DecoderRouter`,
   which cuts 12 kHz audio from the same ring.

Work after the copy out of the ring runs on one background thread so the
radio thread is not blocked.  If that thread is still busy when the next
period is due, the new period is skipped and logged.

Results land on ``eng._average_results[mode]`` as a list of
:class:`~ws_skim.decode.decoder_router.RouterDecode` (and ``eng._average_result``
is the most recent), and every decode goes out the way FT8 / FT4 / MSK144
decodes do (:mod:`ws_skim.decode.average_output`: decode panel, Roster, Band
Activity, Band Map, WSJT-X UDP).  Each finished period is also counted
on ``eng._average_count_log`` for the status panel (detections offered
to the decoder, and messages decoded).
"""
from __future__ import annotations

import logging
import math
import threading
import time
from dataclasses import dataclass


from ..gui import average_menu as _menu
from . import average_output
from ..dsp import history_ring as hr
from . import modes as _modes
from ..dsp import sync_tone as st
from .decoder_router import DecoderRouter, RouterDecode

log = logging.getLogger(__name__)

#: Seconds of IQ kept before / after the period (DT search and a late start).
HEAD_S = 2.0
TAIL_S = 2.0
#: Skip a period when less than this share of it is in the history ring.
MIN_REAL_FRACTION = 0.6


#: Keep about an hour of 15 s periods (and longer for 60 s modes).
_COUNT_KEEP = 240


@dataclass(frozen=True)
class ModeCounts:
    """Last-period and running counts for one averaging mode."""
    mode: str
    last_found: int | None = None
    last_decoded: int | None = None
    found: int = 0
    decoded: int = 0
    periods: int = 0


def counts(eng) -> list[ModeCounts]:
    """Per enabled averaging mode: detections offered to the decoder
    (``found``) and messages it returned (``decoded``), for the last
    period and as a running total.  ``last_*`` are None until that mode
    has finished a period."""
    log = getattr(eng, "_average_count_log", None) or {}
    out = []
    for mode in enabled_average_modes(eng):
        entries = log.get(mode) or []
        last = entries[-1] if entries else None
        out.append(ModeCounts(
            mode,
            None if last is None else last[1],
            None if last is None else last[2],
            sum(e[1] for e in entries),
            sum(e[2] for e in entries),
            len(entries),
        ))
    return out


def enabled_average_modes(eng) -> tuple[str, ...]:
    """Averaging modes ``eng`` should detect; empty unless the Mode menu's
    ``average_menu`` (resolved with the operator's submode choice, or the
    band default if none is set) or ``average_modes`` is set."""
    out = []
    seen = set()
    menu = getattr(eng, "average_menu", ()) or ()
    if menu:
        raws = _menu.resolve(menu, getattr(eng, "calling_freq_mhz", None),
                             getattr(eng, "average_submodes", None))
    else:
        raws = getattr(eng, "average_modes", ()) or ()
    for raw in raws:
        try:
            m = _modes.get(raw)
        except KeyError:
            continue
        if m.can_average and st.supported(m.name) and m.name not in seen:
            out.append(m.name)
            seen.add(m.name)
    return tuple(out)


def _groups(names: tuple[str, ...]) -> list[tuple[st.SyncToneSpec, str, list[str]]]:
    """One detector per (family, period); names share the same timing.

    The first name in each group is the submode passed to jt9.
    """
    buckets: dict[tuple[str, float], list[str]] = {}
    for name in names:
        m = _modes.get(name)
        buckets.setdefault((m.family, m.period_s), []).append(name)
    return [(st.spec_for(names[0]), names[0], names)
            for names in buckets.values()]


def maybe_dispatch_averaging(eng) -> None:
    """Radio-thread entry: enable the history ring and dispatch due periods."""
    names = enabled_average_modes(eng)
    hr.configure_engine_history(eng, names)
    if not names:
        return
    tb = getattr(eng, "timebase", None)
    if tb is None or not tb.is_anchored():
        return
    if getattr(eng, "_background_stopping", False):
        return
    hist = getattr(eng, "_history", None)
    if hist is None:
        return

    due: list[tuple[str, st.SyncToneSpec, float]] = []
    last = _state(eng, "_average_last_k")
    now = tb.utc_at(eng._iq_abs_sample)
    for spec, mode, _ in _groups(names):
        period = spec.period_s
        k = math.floor((now - TAIL_S) / period) - 1
        prev = last.get(spec.name, -1)
        if k <= prev:
            continue
        if prev >= 0 and k > prev + 1:
            log.info("[avg] %s: %d period(s) not searched (decoder behind)",
                     mode, k - prev - 1)
        last[spec.name] = k
        due.append((mode, spec, k * period))
    if not due:
        return
    if getattr(eng, "_average_busy", False):
        for mode, spec, p0 in due:
            log.info("[avg] %s period %s: skipped, previous still running",
                     mode, _hms(p0, spec.period_s))
        return

    jobs = []
    for mode, spec, p0 in due:
        iq, t0_s, frac = _period_iq(hist, p0, spec.period_s)
        if iq is None:
            log.info("[avg] %s period %s: skipped, not enough IQ in the history ring",
                     mode, _hms(p0, spec.period_s))
            continue
        jobs.append((mode, spec, p0, iq, t0_s, frac))
    if not jobs:
        return
    eng._average_busy = True
    threading.Thread(target=_work, args=(eng, jobs), daemon=True,
                     name="skim-average").start()


def _work(eng, jobs) -> None:
    try:
        router = _router(eng)
        src = hr.BufferAudioSource(eng._history)
        for mode, spec, p0, iq, t0_s, frac in jobs:
            t = time.perf_counter()
            try:
                cands = st.search(iq, float(eng.sample_rate), spec, t0_s=t0_s, max_candidates=20).candidates
            except ValueError as e:
                log.info("[avg] %s period %s: search failed (%s)", mode, _hms(p0, spec.period_s), e)
                continue
            rcands = [hr.candidate_at(mode, c.freq_hz, c.score) for c in cands]
            decodes: list[RouterDecode] = []
            if rcands:
                decodes = router.decode_period(rcands, src, p0)
            detect_s = time.perf_counter() - t
            _publish(eng, mode, decodes, cands, p0, detect_s, frac)
            try:
                average_output.publish(eng, decodes)
            except Exception:
                log.exception("[avg] %s period %s: could not report decodes",
                              mode, _hms(p0, spec.period_s))
            log.info("[avg] %s period %s: %d candidates, %d decodes, "
                     "%.2f s, data %.0f%%",
                     mode, _hms(p0, spec.period_s), len(cands), len(decodes),
                     detect_s, 100 * frac)
    except Exception:
        log.exception("[avg] background search failed")
    finally:
        eng._average_busy = False


def _period_iq(hist, p0: float, period_s: float):
    """Wideband IQ for ``[p0 - HEAD, p0 + period + TAIL)``, or ``(None, …)``."""
    fs = hist.sample_rate
    t_lo, t_hi = p0 - HEAD_S, p0 + period_s + TAIL_S
    s0 = hist.sample_at(t_lo)
    s1 = hist.sample_at(t_hi)
    if s0 is None or s1 is None:
        return None, 0.0, 0.0
    # Clip to what the ring still holds; require most of the period itself.
    lo, hi = max(s0, hist.oldest), min(s1, hist.abs_end)
    if hi <= lo:
        return None, 0.0, 0.0
    p0_s = hist.sample_at(p0)
    p1_s = hist.sample_at(p0 + period_s)
    if p0_s is None or p1_s is None:
        return None, 0.0, 0.0
    have = max(0, min(hi, p1_s) - max(lo, p0_s))
    frac = have / max(1, p1_s - p0_s)
    if frac < MIN_REAL_FRACTION:
        return None, 0.0, frac
    iq = hist.read(lo, hi - lo)
    t0_s = (lo - p0_s) / fs
    return iq, t0_s, frac


def _router(eng) -> DecoderRouter:
    r = getattr(eng, "_average_router", None)
    if r is None:
        r = eng._average_router = DecoderRouter()
    return r


def _publish(eng, mode, decodes, cands, p0, detect_s, frac) -> None:
    rec = {"mode": mode, "period_start_utc": p0, "candidates": cands,
           "decodes": decodes, "detect_s": detect_s, "data_fraction": frac}
    results = _state(eng, "_average_results")
    results[mode] = rec
    eng._average_result = rec
    entries = _state(eng, "_average_count_log").setdefault(mode, [])
    entries.append((p0, len(cands), len(decodes)))
    if len(entries) > _COUNT_KEEP:
        del entries[:-_COUNT_KEEP]


def _state(eng, name: str) -> dict:
    d = getattr(eng, name, None)
    if d is None:
        d = {}
        setattr(eng, name, d)
    return d


def _hms(p0: float, period_s: float) -> str:
    t = time.gmtime(p0)
    s = time.strftime("%H:%M:%S", t)
    if period_s < 60:
        return s
    return time.strftime("%H:%M", t)


# Imported by tests that build candidates without the hook.
__all__ = ["maybe_dispatch_averaging", "enabled_average_modes",
           "HEAD_S", "TAIL_S"]
