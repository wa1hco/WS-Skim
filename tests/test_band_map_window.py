"""Band Map basemap path and window smoke tests."""
from __future__ import annotations

import os
import sys

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5 import QtCore, QtWidgets  # noqa: E402

from ws_skim.gui import band_map_window as bmw  # noqa: E402
from ws_skim.output import geo  # noqa: E402

_APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)


def _hide_overrides(monkeypatch, tmp_path):
    monkeypatch.delenv("WS_SKIM_BASEMAP", raising=False)
    monkeypatch.delenv("MAP144_BASEMAP", raising=False)
    monkeypatch.setattr(bmw, "_LOCAL_BASEMAP", str(tmp_path / "shapes.json"))
    monkeypatch.setattr(
        bmw, "_basemap_default_candidates",
        lambda: [str(tmp_path / "gridtracker" / "shapes.json")],
    )


def test_basemap_path_uses_bundled_without_env_or_gridtracker(monkeypatch, tmp_path):
    _hide_overrides(monkeypatch, tmp_path)
    path = bmw.basemap_path()
    assert path == bmw._BUNDLED_BASEMAP
    assert path == geo.bundled_basemap_path()
    lons, lats = geo.load_basemap(path)
    assert np.isfinite(lons).sum() > 100
    assert np.isfinite(lats).sum() > 100


def test_basemap_path_prefers_local_shapes(monkeypatch, tmp_path):
    _hide_overrides(monkeypatch, tmp_path)
    local = tmp_path / "shapes.json"
    local.write_text('{"type":"LineString","coordinates":[[0,0],[1,1]]}', encoding="utf-8")
    monkeypatch.setattr(bmw, "_LOCAL_BASEMAP", str(local))
    assert bmw.basemap_path() == str(local)


def test_basemap_path_prefers_env(monkeypatch, tmp_path):
    _hide_overrides(monkeypatch, tmp_path)
    override = tmp_path / "custom.geojson"
    override.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("WS_SKIM_BASEMAP", str(override))
    assert bmw.basemap_path() == str(override)


def test_band_map_window_draws_bundled_outlines_without_adif(monkeypatch, tmp_path):
    """Fresh install: no ADIF, no GridTracker, outlines still load and paint."""
    from ws_skim import user_paths

    _hide_overrides(monkeypatch, tmp_path)
    monkeypatch.setattr(bmw, "_ADIF_GLOBS", [str(tmp_path / "none*.adi")])
    monkeypatch.setattr(bmw, "_QRZ_CACHE_PATH", str(tmp_path / "qrz_grid_cache.json"))
    monkeypatch.setattr(bmw, "_PSKR_PATH", str(tmp_path / "pskr_spots.jsonl"))
    monkeypatch.setattr(bmw, "_DECODES_PATH", str(tmp_path / "decodes.jsonl"))

    settings = QtCore.QSettings(str(tmp_path / "settings.ini"), QtCore.QSettings.IniFormat)
    settings.setValue("reporting_mygrid", "FN42")
    monkeypatch.setattr(user_paths, "SETTINGS", settings)

    parent = type("Parent", (), {"_app_closing": False})()
    action = QtWidgets.QAction("Band Map", _APP)
    action.setCheckable(True)
    win = bmw.setup_band_map_window(parent, action)
    # Keep the PlotWidget off the screen and skip paints.  Loading the
    # bundled world outline and then pumping the event loop (show, or
    # deleteLater plus processEvents) can SIGSEGV Qt's offscreen path
    # on the Linux Python 3.12 CI runner.
    win.setAttribute(QtCore.Qt.WA_DontShowOnScreen, True)
    win.setUpdatesEnabled(False)
    win._bm_plot.setUpdatesEnabled(False)
    try:
        assert win._bm_base_lon.size > 100
        assert np.isfinite(win._bm_base_lon).sum() > 100
        # _band_map_tick returns before redraw when the window is hidden.
        bmw._band_map_redraw(win, 0.0)
        assert win._bm_base_drawn is True
        xs, ys = win._bm_basemap.getData()
        assert xs is not None and len(xs) > 100
    finally:
        win._bm_timer.stop()
        win._bm_basemap.setData([], [])
        win._bm_plot.setParent(None)
        win.close()
