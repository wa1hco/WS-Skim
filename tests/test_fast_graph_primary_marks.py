"""Fast Graph circles when MSK144 runs on its own (no FT8/FT4).

The overlay used to draw only the alongside decoder's detections, so with
Mode -> MSK144 the Fast Graph showed no circles although decodes were arriving.
"""
from __future__ import annotations

import os
import sys
from types import SimpleNamespace

import pytest

from ws_skim.gui import fast_graph_marks as fgm


@pytest.fixture
def qapp_offscreen():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt5 import QtWidgets
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)


def _eng(**kw):
    base = dict(mode="MSK144", period_modes=(), source_mode="radio",
                calling_freq_mhz=50.260, _ch_snr_boundary=9, _jt9_markers=[],
                _detect_freq_min_khz=-24.5, _detect_freq_span_khz=48.0)
    base.update(kw)
    return SimpleNamespace(**base)


def _m(i, **kw):
    d = {"id": i, "t": 1.0, "freq_khz": 0.0, "boundary": 9, "outcome": "launched",
         "decoded": False}
    d.update(kw)
    return d


def test_primary_view_only_when_msk144_runs_alone():
    assert fgm.primary_view(_eng()) is None             # not created unless asked
    assert fgm.primary_view(_eng(), create=True) is not None
    assert fgm.primary_view(_eng(mode="FT8", period_modes=("FT8",)), create=True) is None
    assert fgm.primary_view(_eng(source_mode="wav"), create=True) is None
    assert fgm.primary_view(_eng(source_mode="idle"), create=True) is None


def test_markers_survive_the_engine_clearing_its_list_at_the_period_boundary():
    eng = _eng()
    pv = fgm.primary_view(eng, create=True)
    first = _m(1, t=2.0, freq_khz=-10.0)
    eng._jt9_markers.append(first)
    pv = fgm.primary_view(eng)
    assert [m["id"] for m in pv.markers(9)] == [1]
    eng._jt9_markers.clear()                            # a new 15 s period
    eng._ch_snr_boundary = 10
    eng._jt9_markers.append(_m(2, boundary=10))
    pv = fgm.primary_view(eng)
    assert [m["id"] for m in pv.markers(10)] == [2]
    assert [m["id"] for m in pv.markers(9)] == [1]      # previous pane keeps it
    first["outcome"] = "decoded"                         # result written into the same dict
    assert pv.markers(9)[0]["outcome"] == "decoded"
    eng._ch_snr_boundary = 12                            # two periods on: forgotten
    assert fgm.primary_view(eng).log == {}


def test_a_band_change_drops_markers_measured_from_the_old_calling_frequency():
    eng = _eng(_jt9_markers=[_m(1)])
    pv = fgm.primary_view(eng, create=True)
    assert len(pv.log) == 1
    eng.calling_freq_mhz = 144.150
    eng._jt9_markers = []
    pv = fgm.primary_view(eng)
    assert pv.log == {} and pv.msk_mhz == 144.150


def test_span_is_the_channels_the_detector_searches():
    pv = fgm.primary_view(_eng(), create=True)
    lo, hi = pv.span_mhz()
    assert lo == pytest.approx(50.260 - 0.024) and hi == pytest.approx(50.260 + 0.023)


def test_overlay_draws_primary_detections_at_true_rf(qapp_offscreen):
    import pyqtgraph as pg
    eng = _eng(realtime_plot=pg.PlotWidget(), spectrogram_plot=pg.PlotWidget(),
               _jt9_markers=[_m(1, t=2.0, freq_khz=-10.0, outcome="decoded", decoded=True),
                             _m(2, t=3.0, freq_khz=4.0, outcome="no_decode"),
                             _m(3, t=5.0, freq_khz=1.0)])
    fgm.update(eng, 50.236, 50.284)
    marks = eng._fg_marks
    assert len(marks.cur.decoded.data) == 1 and len(marks.cur.nodec.data) == 1
    assert len(marks.cur.running.data) == 1
    assert marks.cur.decoded.data["y"][0] == pytest.approx(50.250)
    eng.mode, eng.period_modes = "FT8", ("FT8",)        # FT8 on: no companion, no primary
    fgm.update(eng, 50.236, 50.284)
    assert not marks.cur.decoded.isVisible()
