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
"""Free-floating panel window that remembers its geometry and keeps its View menu action in step.
"""

from PyQt5 import QtWidgets, QtCore


class _PanelWindow(QtWidgets.QWidget):
    """Free-floating display panel that hides instead of closing.

    Constructed with Qt parent=None so the window manager does NOT mark it as
    WM_TRANSIENT_FOR the main window.  On X11/Linux some WMs send
    WM_DELETE_WINDOW to transient children during a move, which Qt converts to
    a closeEvent and causes the panel to hide spontaneously when dragged.
    The visualizer reference is kept in _parent_win for _app_closing only.
    """

    def __init__(self, title, view_action, parent, geo_key=None):
        super().__init__(None, QtCore.Qt.Window)   # top-level — no WM transient
        self._parent_win  = parent                 # for _app_closing check only
        self.setWindowTitle(title)
        self._view_action = view_action
        self._geo_key = geo_key
        # True while a mode switch (not the operator) has the panel hidden.
        self._hidden_by_mode = False

    def closeEvent(self, event):
        self._hidden_by_mode = False             # the operator closed it
        if getattr(self._parent_win, '_app_closing', False):
            event.accept()
            return
        try:
            self._save_geometry()
        except Exception:
            pass  # never block the hide on a settings-write failure
        event.ignore()
        self.hide()
        # Menu sync handled by hideEvent below — fires on every path
        # (X button, programmatic hide(), WM events) so the View-menu
        # checkbox cannot drift out of sync with actual visibility.

    def hideEvent(self, event):
        super().hideEvent(event)
        if self._view_action is not None and self._view_action.isChecked():
            self._view_action.setChecked(False)

    def showEvent(self, event):
        super().showEvent(event)
        self._hidden_by_mode = False
        if self._view_action is not None and not self._view_action.isChecked():
            self._view_action.setChecked(True)

    def _save_geometry(self):
        if self._geo_key is not None:
            from .visualizer import _SETTINGS
            _SETTINGS.setValue(self._geo_key, self.saveGeometry())
