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
"""Band Activity: drag a Kiwi pane to retune the KiwiSDR.
"""

from __future__ import annotations
from PyQt5 import QtCore


#: Pixels the mouse must settle after a drag before the Kiwi is retuned.
DRAG_SETTLE_MS = 350


#: A view this much wider or narrower than the slot is a zoom, not a drag.
ZOOM_TOLERANCE = 0.02


KIWI_PLOT_TIP = ("Drag the waterfall left or right to move this KiwiSDR slot: the Kiwi retunes "
                 "and the centre frequency in the KiwiSDR window follows.  The "
                 "slot always shows the Kiwi's full 12 kHz.  The mouse wheel zooms "
                 "the view only.")


def kiwi_drag_target(view_x0: float, view_x1: float, f0: float, f1: float):
    """New slot centre (MHz) for a drag that left the view at ``view_x0…x1``,
    or None when nothing moved or the view was zoomed."""
    width = f1 - f0
    if width <= 0:
        return None
    if abs((view_x1 - view_x0) - width) > ZOOM_TOLERANCE * width:
        return None
    new_c = (view_x0 + view_x1) / 2.0
    if abs(new_c - (f0 + f1) / 2.0) < 0.00005:          # under 50 Hz
        return None
    return round(new_c, 4)


def _app_of(pane):
    """The WS Skim main object behind a pane (the window holds it as ``_ba_eng``)."""
    win = getattr(pane, "_ba_win", pane)
    return getattr(win, "_ba_eng", None)


def _kiwi_drag_settle(pane) -> None:
    idx = getattr(pane, "_ba_kiwi_index", None)
    app = _app_of(pane)
    if idx is None or app is None:
        return
    span = pane._ba_wf.span_mhz()
    if span is None:
        return
    x0, x1 = pane._ba_plot.getViewBox().viewRange()[0]
    target = kiwi_drag_target(x0, x1, span[0], span[1])
    if target is None:
        return
    from ..source_windows.kiwi import retune_kiwi_slot
    if retune_kiwi_slot(app, idx, target):
        pane._ba_x_key = None                    # fit the new 12 kHz next redraw


def _hook_kiwi_drag(pane) -> None:
    """Dragging a Kiwi pane sideways retunes its slot once the mouse settles."""
    if getattr(pane, "_ba_drag_timer", None) is not None:
        return
    timer = QtCore.QTimer()
    timer.setSingleShot(True)
    timer.setInterval(DRAG_SETTLE_MS)
    timer.timeout.connect(lambda: _kiwi_drag_settle(pane))
    pane._ba_drag_timer = timer
    vb = pane._ba_plot.getViewBox()
    vb.sigRangeChangedManually.connect(lambda *_a: timer.start())
