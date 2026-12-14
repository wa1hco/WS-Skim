# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""Decoders for every enabled KiwiSDR slot, not just the first.

Runtime already opens one :class:`~ws_skim.sources.kiwi_source.KiwiSDRSource` per
enabled slot.  The first enabled slot stays on the main engine (and the
first Band Activity pane).  Each other enabled slot gets a bare
:class:`~ws_skim.engine.Engine` and a drain thread, the same pattern as
Tuner 2, with decodes tagged so the roster, Band Activity, WSJT-X UDP
(``SKIM-KIWI2-…`` and so on) and PSKReporter use that slot's frequency.

The slot's IQ client stays owned by runtime: starting or stopping a
receiver here does not close the Kiwi channel.
"""
from __future__ import annotations

import logging
import queue
import threading
import time

import numpy as np

from . import rates
from .kiwi_slots import dial_near
from .kiwi_source import BANDWIDTH_HZ

log = logging.getLogger(__name__)

#: Receiver ids 1 and 2 are the main engine and RSPduo Tuner 2.
RX_ID_BASE = 10


def source_name(index: int) -> str:
    """``kiwi1`` … ``kiwi8`` → WSJT-X ids ``SKIM-KIWI1-…``."""
    return f"kiwi{int(index) + 1}"


def rx_id_for(index: int) -> int:
    return RX_ID_BASE + int(index)


class _Hidden:
    """Stand-in for GUI windows a bare Engine checks with ``isVisible()``."""

    def isVisible(self) -> bool:            # noqa: N802 (Qt name)
        return False


_HIDDEN = _Hidden()


class KiwiSlotReceiver:
    """A bare Engine draining an already-started KiwiSDR slot."""

    def __init__(self, main, source, index: int):
        from ..engine import Engine
        self.main = main
        self.source = source
        self.index = int(index)
        self.source_tag = source_name(self.index)
        self.rx_id = rx_id_for(self.index)
        freq = _source_freq(source)
        rate = int(getattr(source, "sample_rate", None)
                   or getattr(main, "sample_rate", rates.BASE_RATE)
                   or rates.BASE_RATE)
        eng = Engine(center_freq_mhz=freq, calling_freq_mhz=dial_near(freq), sample_rate=rate)
        eng.source_mode = "kiwi"
        eng.log_name = f"kiwi slot {self.index + 1}"
        eng.rx_id = self.rx_id
        eng.rx_source = self.source_tag
        eng.bandwidth_hz = int(getattr(source, "bandwidth_hz", BANDWIDTH_HZ)
                               or BANDWIDTH_HZ)
        eng._fast_graph_win = _HIDDEN
        eng._detect_win = _HIDDEN
        eng._sync_detect_win = _HIDDEN
        if hasattr(main, "_ft8_jt9"):
            eng._ft8_jt9 = main._ft8_jt9
        wfs = getattr(main, "_kiwi_band_wfs", None) or {}
        eng._band_wf = wfs.get(self.index)
        self.engine = eng
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.errors = 0
        self.last_error = ""
        self.sync_modes()

    @property
    def calling_freq_mhz(self) -> float:
        return float(self.engine.calling_freq_mhz)

    def sync_modes(self) -> None:
        """Follow the main window's Mode menu and noise blanker."""
        from ..decode.ft8_engine import is_period_mode
        from .receivers import mode_state
        eng = self.engine
        mode, pmodes = mode_state(self.main)
        if mode_state(eng) != (mode, pmodes):
            try:
                if pmodes:
                    eng.set_period_modes(pmodes)
                elif not is_period_mode(mode):
                    eng.set_mode(mode)
            except ValueError as exc:
                log.warning("[kiwi slot %d] mode %s: %s", self.index + 1, mode, exc)
        b1 = getattr(getattr(self.main, "blanker", None), "name", None)
        b2 = getattr(getattr(eng, "blanker", None), "name", None)
        if b1 and b1 != b2:
            eng.set_blanker(b1)

    def retune(self, freq_mhz: float) -> None:
        """Follow a slot the runtime has already retuned.  Does not touch the Kiwi."""
        eng = self.engine
        f = float(freq_mhz)
        if abs(f - eng.center_freq_mhz) < 1e-9:
            return
        eng.calling_freq_mhz = dial_near(f)
        eng.center_freq_mhz = f
        eng._rebuild_channelizer_state()
        log.info("[kiwi slot %d] band → %.4f MHz", self.index + 1, f)

    def attach(self, source) -> None:
        """Use a replacement client after runtime restarts this slot."""
        if source is self.source:
            return
        self.stop()
        self.source = source
        self.start()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        name = f"kiwi-slot-{self.index + 1}-drain"
        self._thread = threading.Thread(target=self._drain, name=name, daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Stop this decoder.  Leaves the Kiwi channel running."""
        self._stop.set()
        t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout)
        self._thread = None
        try:
            self.engine.stop_background_workers(timeout_s=timeout)
        except Exception:
            log.debug("%s: ignored error", "stop", exc_info=True)

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def feed(self, samples, timestamp_int=0, timestamp_frac=0, rate=None) -> None:
        if rate and int(rate) != int(self.engine.sample_rate):
            self.engine.set_sample_rate(int(rate))
        src = self.source
        if src is not None:
            self.engine.center_freq_mhz = _source_freq(src)
            self.engine.calling_freq_mhz = dial_near(self.engine.center_freq_mhz)
            bw = getattr(src, "bandwidth_hz", None)
            if bw:
                self.engine.bandwidth_hz = int(bw)
        self.engine.process_iq_data(np.asarray(samples, dtype=np.complex64),
                                    timestamp_int, timestamp_frac)

    def _drain(self) -> None:
        q = getattr(self.source, "sample_queue", None)
        if q is None:
            return
        while not self._stop.is_set():
            try:
                pkt = q.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self.feed(pkt.samples, pkt.timestamp_int, pkt.timestamp_frac,
                          getattr(pkt, "rate", None))
            except Exception as exc:
                self.errors += 1
                self.last_error = f"{type(exc).__name__}: {exc}"
                if self.errors <= 3 or self.errors % 100 == 0:
                    log.exception("[kiwi slot %d] process error #%d",
                                  self.index + 1, self.errors)
                time.sleep(0.05)


def _source_freq(source) -> float:
    return float(getattr(source, "center_freq_mhz_actual", None)
                 or getattr(source, "center_freq_mhz", 0.0) or 0.0)


def _apply_primary(main, src, index: int) -> None:
    if src is None:
        if getattr(main, "source_mode", "") == "kiwi":
            main.bandwidth_hz = None
        return
    bw = int(getattr(src, "bandwidth_hz", BANDWIDTH_HZ) or BANDWIDTH_HZ)
    main.bandwidth_hz = bw
    main.rx_source = source_name(index)
    freq = _source_freq(src)
    if freq:
        from .receiver_context import follow_receiver
        # Not once another receiver has been picked: its band must stay.
        follow_receiver(main, "kiwi", center_freq_mhz=freq,
                        calling_freq_mhz=dial_near(freq))


#: One reconcile at a time: two callers that both find a slot without a
#: decoder would each build one, and both would drain the slot's samples.
_LOCK = threading.RLock()


def reconcile_engines(main) -> None:
    """Start, stop and retune per-slot decoders (any thread, one at a time)."""
    with _LOCK:
        _reconcile_engines(main)


def _reconcile_engines(main) -> None:
    plan = getattr(main, "_kiwi_plan", None)
    srcs = dict(getattr(main, "_kiwi_sources", None) or {})
    enabled = set(plan.enabled_indices()) if plan is not None else set()
    srcs = {i: s for i, s in srcs.items() if i in enabled}
    primary = plan.primary_index() if plan is not None else None
    _apply_primary(main, srcs.get(primary) if primary is not None else None,
                   primary if primary is not None else 0)
    rx = getattr(main, "_kiwi_rx", None)
    if rx is None:
        rx = {}
        main._kiwi_rx = rx
    want = {i for i in srcs if i != primary}
    for i in list(rx):
        if i not in want:
            dropped = rx.pop(i)
            dropped.stop()
            _drop_context(main, source_name(i))
    for i in sorted(want):
        src = srcs[i]
        existing = rx.get(i)
        if existing is None:
            try:
                slot = KiwiSlotReceiver(main, src, i)
                slot.start()
            except Exception:
                log.exception("[kiwi slot %d] could not start decoder", i + 1)
                continue
            rx[i] = slot
            log.info("[kiwi slot %d] decoding %.4f MHz", i + 1, _source_freq(src))
            continue
        existing.attach(src)
        existing.sync_modes()
        existing.retune(_source_freq(src))


def stop_all(main) -> None:
    with _LOCK:
        _stop_all(main)


def _stop_all(main) -> None:
    rx = getattr(main, "_kiwi_rx", None)
    main._kiwi_rx = {}
    if rx:
        for i, slot in list(rx.items()):
            slot.stop()
            _drop_context(main, source_name(i))
    if getattr(main, "source_mode", "") == "kiwi":
        main.bandwidth_hz = None


def _drop_context(main, source: str) -> None:
    rpt = getattr(main, "reporter", None)
    if rpt is not None and hasattr(rpt, "set_receiver_context"):
        rpt.set_receiver_context(source, None, None)


def slot_views(main) -> list[tuple[int, object, float]]:
    """``(index, engine, freq_mhz)`` for every enabled slot, primary first."""
    plan = getattr(main, "_kiwi_plan", None)
    srcs = dict(getattr(main, "_kiwi_sources", None) or {})
    if plan is None:
        return []
    enabled = set(plan.enabled_indices())
    srcs = {i: s for i, s in srcs.items() if i in enabled}
    primary = plan.primary_index()
    out: list[tuple[int, object, float]] = []
    if primary is not None and primary in srcs:
        out.append((primary, main, _source_freq(srcs[primary])))
    rx = getattr(main, "_kiwi_rx", None) or {}
    for i in sorted(rx):
        if i not in enabled or i == primary:
            continue
        slot = rx[i]
        out.append((i, slot.engine, float(slot.engine.center_freq_mhz)))
    return out


def tag_record(rec: dict, rx: KiwiSlotReceiver) -> dict:
    rec = dict(rec)
    rec["rx"] = rx.rx_id
    rec["source"] = rx.source_tag
    rec.setdefault("calling_mhz", rx.calling_freq_mhz)
    return rec


def drain_decodes(main, handle) -> int:
    """Hand extra-slot queued decodes to ``handle(rec, calling_mhz)`` (GUI)."""
    rx = getattr(main, "_kiwi_rx", None) or {}
    if not rx:
        return 0
    n = 0
    rpt = getattr(main, "reporter", None)
    for i, slot in list(rx.items()):
        eng = slot.engine
        if rpt is not None and hasattr(rpt, "set_receiver_context"):
            bw = int(getattr(eng, "bandwidth_hz", None) or BANDWIDTH_HZ)
            rpt.set_receiver_context(
                slot.source_tag, int(round(eng.center_freq_mhz * 1e6)), bw)
        q = getattr(eng, "_decode_queue", None)
        if q is None:
            continue
        while True:
            try:
                rec = q.get_nowait()
            except queue.Empty:
                break
            if not isinstance(rec, dict) or rec.get("clear"):
                continue
            handle(tag_record(rec, slot), slot.calling_freq_mhz)
            n += 1
    return n
