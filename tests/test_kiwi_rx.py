# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""Every enabled KiwiSDR slot gets its own decoder and Band Activity pane."""
from __future__ import annotations

import os
import queue
import sys
import threading
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ws_skim.sources import kiwi_rx  # noqa: E402
from ws_skim.sources.kiwi_slots import KiwiSlotPlan  # noqa: E402
from ws_skim.sources.kiwi_source import BANDWIDTH_HZ  # noqa: E402
from ws_skim.wsjtx.wsjtx_udp import source_tag  # noqa: E402

FS = 48000


class FakeKiwi:
    """A slot source the decoder can drain.  stop() must not be called by kiwi_rx."""

    def __init__(self, freq_mhz: float):
        self.center_freq_mhz = float(freq_mhz)
        self.center_freq_mhz_actual = float(freq_mhz)
        self.sample_rate = FS
        self.bandwidth_hz = BANDWIDTH_HZ
        self.sample_queue: queue.Queue = queue.Queue()
        self.stop_calls = 0

    def stop(self) -> None:
        self.stop_calls += 1

    def retune(self, freq_mhz: float) -> None:
        self.center_freq_mhz = float(freq_mhz)
        self.center_freq_mhz_actual = float(freq_mhz)


def _plan(*freqs: float) -> KiwiSlotPlan:
    plan = KiwiSlotPlan()
    for i, freq in enumerate(freqs):
        assert plan.set_freq_mhz(i, freq)
        plan.set_enabled(i, True)
    return plan


def _main(plan: KiwiSlotPlan, srcs: dict):
    from ws_skim.engine import Engine
    primary = plan.primary_index()
    freq = srcs[primary].center_freq_mhz
    eng = Engine(center_freq_mhz=freq, calling_freq_mhz=freq, sample_rate=FS)
    eng.source_mode = "kiwi"
    eng.mode = "FT8"
    eng.period_modes = ("FT8",)
    eng.blanker = None
    eng._kiwi_plan = plan
    eng._kiwi_sources = srcs
    eng.reporter = None
    return eng


def _stop(main) -> None:
    kiwi_rx.stop_all(main)
    try:
        main.stop_background_workers(timeout_s=5)
    except Exception:
        pass


def test_slot_ids_are_kiwi1_to_kiwi8_and_do_not_collide_with_tuner2():
    assert kiwi_rx.source_name(0) == "kiwi1"
    assert kiwi_rx.source_name(1) == "kiwi2"
    assert kiwi_rx.rx_id_for(0) == 10
    assert kiwi_rx.rx_id_for(1) == 11
    assert kiwi_rx.rx_id_for(0) not in (1, 2)
    assert source_tag("kiwi") == "KIWI1"
    assert source_tag("kiwi1") == "KIWI1"
    assert source_tag("kiwi2") == "KIWI2"
    assert source_tag("kiwi8") == "KIWI8"
    assert source_tag("KiwiSDR") == "KIWI1"
    assert source_tag("sdrconnect2") == "RSP2"


def test_reconcile_decodes_every_enabled_slot_and_leaves_the_kiwi_running():
    plan = _plan(7.074, 10.136, 14.074)
    srcs = {i: FakeKiwi(f) for i, f in enumerate((7.074, 10.136, 14.074))}
    main = _main(plan, srcs)
    try:
        kiwi_rx.reconcile_engines(main)
        assert main.bandwidth_hz == BANDWIDTH_HZ
        assert main.rx_source == "kiwi1"
        assert main.calling_freq_mhz == pytest.approx(7.074)
        assert set(main._kiwi_rx) == {1, 2}
        assert main._kiwi_rx[1].running and main._kiwi_rx[2].running
        assert main._kiwi_rx[1].calling_freq_mhz == pytest.approx(10.136)
        assert main._kiwi_rx[2].calling_freq_mhz == pytest.approx(14.074)
        assert main._kiwi_rx[1].engine.rx_id == 11
        assert main._kiwi_rx[1].source_tag == "kiwi2"
        assert main._kiwi_rx[2].source_tag == "kiwi3"
        views = kiwi_rx.slot_views(main)
        assert [i for i, _e, f in views] == [0, 1, 2]
        assert [round(f, 3) for _i, _e, f in views] == [7.074, 10.136, 14.074]
        # The first enabled slot stays on the main engine.
        assert views[0][1] is main

        srcs[1].retune(10.140)
        kiwi_rx.reconcile_engines(main)
        assert main._kiwi_rx[1].calling_freq_mhz == pytest.approx(10.140)

        # Drop 40 m: 30 m becomes the main pane, 20 m stays an extra decoder.
        plan.set_enabled(0, False)
        kiwi_rx.reconcile_engines(main)
        assert 1 not in main._kiwi_rx
        assert set(main._kiwi_rx) == {2}
        assert main.rx_source == "kiwi2"
        assert main.calling_freq_mhz == pytest.approx(10.140)
        assert [i for i, _e, _f in kiwi_rx.slot_views(main)] == [1, 2]
    finally:
        _stop(main)
    assert all(s.stop_calls == 0 for s in srcs.values())


def test_drain_tags_decodes_with_the_slot_band_and_does_not_stop_the_source():
    plan = _plan(7.074, 14.074)
    srcs = {0: FakeKiwi(7.074), 1: FakeKiwi(14.074)}
    main = _main(plan, srcs)
    contexts = []

    class Rpt:
        def set_receiver_context(self, source, center_hz, bandwidth_hz):
            contexts.append((source, center_hz, bandwidth_hz))

    main.reporter = Rpt()
    try:
        kiwi_rx.reconcile_engines(main)
        slot = main._kiwi_rx[1]
        rec = {"decoded": True, "message": "CQ K1ABC FN42", "radio_khz": 14075.2}
        slot.engine._decode_queue.put(rec)
        got = []
        n = kiwi_rx.drain_decodes(main, lambda r, f: got.append((r, f)))
        assert n == 1
        tagged, freq = got[0]
        assert tagged["rx"] == 11
        assert tagged["source"] == "kiwi2"
        assert freq == pytest.approx(14.074)
        assert tagged["message"] == "CQ K1ABC FN42"
        assert contexts[-1] == ("kiwi2", 14_074_000, BANDWIDTH_HZ)
    finally:
        _stop(main)
    assert srcs[0].stop_calls == 0 and srcs[1].stop_calls == 0


@pytest.fixture
def qapp():
    from PyQt5 import QtWidgets
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)


def test_band_activity_shows_one_pane_per_enabled_slot(qapp, monkeypatch):
    from PyQt5 import QtWidgets
    import ws_skim.gui.visualizer as vis
    from ws_skim.gui import band_activity_window as ba

    settings = type("S", (), {
        "value": lambda self, key, default=None, type=None: default,
        "setValue": lambda self, key, value: None,
    })()
    monkeypatch.setattr(vis, "_SETTINGS", settings)

    plan = _plan(7.074, 10.136, 14.074)
    srcs = {i: FakeKiwi(f) for i, f in enumerate((7.074, 10.136, 14.074))}
    main = _main(plan, srcs)
    action = QtWidgets.QAction("Band Activity", qapp, checkable=True)
    win = ba.build_window(main, action)
    try:
        kiwi_rx.reconcile_engines(main)
        ba.tick(main, win)
        assert win._ba_label is not None and "40m" in win._ba_label
        assert "7.074" in win._ba_label
        panes = [p for p in win._ba_kiwi_panes if not p._ba_box.isHidden()]
        assert len(panes) == 2
        labels = [p._ba_label for p in panes]
        assert any("30m" in (x or "") and "10.136" in (x or "") for x in labels)
        assert any("20m" in (x or "") and "14.074" in (x or "") for x in labels)
        assert panes[0]._ba_rx == 11 and panes[1]._ba_rx == 12
        # A 20 m decode is stored on the 20 m pane, not the 40 m one.
        ba.note_decode_record(win, {
            "rx": 12, "mode": "MSK144", "decoded": True,
            "timestamp": 1_700_000_010.0,
            "radio_khz": 14_075.0, "message": "CQ K1ABC FN42",
        })
        assert win._ba_store.counts().get("MSK144", 0) == 0
        assert panes[1]._ba_store.counts().get("MSK144", 0) == 1

        # Leave KiwiSDR: the extra panes hide and the main label drops.
        main.source_mode = "radio"
        ba.tick(main, win)
        assert win._ba_label is None
        assert all(p._ba_box.isHidden() for p in win._ba_kiwi_panes)
    finally:
        win._ba_timer.stop()
        win.hide()
        _stop(main)


def test_two_threads_reconciling_build_one_decoder_per_slot(monkeypatch):
    """The radio thread reconciles every loop and the Kiwi window does it from
    the GUI thread.  Both used to build a decoder for a newly enabled slot;
    the pair split its samples, so 17 m and 10 m never decoded."""
    plan = _plan(7.074, 18.1036)
    srcs = {0: FakeKiwi(7.074), 1: FakeKiwi(18.1036)}
    main = _main(plan, srcs)
    built = []
    real_init = kiwi_rx.KiwiSlotReceiver.__init__

    def slow_init(self, *a, **kw):
        built.append(self)
        time.sleep(0.15)                  # both callers are inside by now
        real_init(self, *a, **kw)

    monkeypatch.setattr(kiwi_rx.KiwiSlotReceiver, "__init__", slow_init)
    try:
        threads = [threading.Thread(target=kiwi_rx.reconcile_engines, args=(main,))
                   for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        assert len(built) == 1
        assert set(main._kiwi_rx) == {1}
    finally:
        _stop(main)
