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
"""On-page Updates section and download/install hand-off.

Matches the WS Hub launcher Updates section: Check now (check-only, never
auto-installs), recent releases list with hover release notes, Install this
update for a selected newer release, and Go back to install an older release.
The GitHub/checksum/installer logic lives in ws_skim.update_check.
"""
from __future__ import annotations

import logging

from PyQt5 import QtCore, QtWidgets

from .. import update_check as uc
from ..buildinfo import display_version
from ..user_paths import SETTINGS
from .ws_style import BODY_PT, LEVEL_ERR, LEVEL_WARN, VALUE, ui_font

log = logging.getLogger(__name__)

#: Delay before the automatic check, so startup is not slowed.
STARTUP_CHECK_DELAY_MS = 15_000
_AUTO_KEY = "updates/auto_check"
_MAX_VISIBLE_ROWS = 4


def _installed_label() -> str:
    """WS Skim v0.1.4-test.35, from the same helper the window title uses."""
    return f"WS Skim v{display_version()}"


def _current_display_tag() -> str:
    tag = uc.installed_tag()
    if tag:
        return tag
    ver = display_version()
    return ver if ver.lower().startswith("v") else f"v{ver}"


class _CheckReleasesThread(QtCore.QThread):
    done = QtCore.pyqtSignal(object, object, str)  # Release | None, list[ReleaseRow], error

    def __init__(self, current_fallback: str = "", parent=None):
        super().__init__(parent)
        self._fallback = current_fallback

    def run(self):
        try:
            update, rows = uc.check_releases(current_fallback=self._fallback)
            self.done.emit(update, rows, "")
        except Exception as e:                  # offline, rate-limited, ...
            self.done.emit(None, [], str(e) or e.__class__.__name__)


class _DownloadThread(QtCore.QThread):
    progress = QtCore.pyqtSignal(int, int)
    done = QtCore.pyqtSignal(object, str)      # Path | None, error text

    def __init__(self, release, parent=None):
        super().__init__(parent)
        self._release = release
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            path = uc.download(self._release, progress=self.progress.emit,
                               cancelled=lambda: self._cancel)
            self.done.emit(path, "")
        except uc.Cancelled:
            self.done.emit(None, "cancelled")
        except Exception as e:
            self.done.emit(None, str(e) or e.__class__.__name__)


def _auto_check_enabled() -> bool:
    v = SETTINGS.value(_AUTO_KEY, True)
    return str(v).lower() not in ("false", "0", "no")


def setup_update_check(self, _help_menu=None) -> None:
    """Schedule the automatic startup check (check-only, never auto-installs).

    Updates live in the Updates section on the main window, not under Help.
    """
    if uc.installed_tag() and _auto_check_enabled():
        QtCore.QTimer.singleShot(
            STARTUP_CHECK_DELAY_MS,
            lambda: start_update_check(self, manual=False),
        )


def _relation_summary(row: uc.ReleaseRow | None) -> str:
    if row is None:
        return "Click Check now to look for updates on GitHub."
    if row.relation == "this copy":
        return "This is the copy already on this PC."
    if row.relation == "available":
        return "This update is newer than the copy on this PC. Hover a row to read what changed."
    if row.relation == "older":
        return "This is an older copy. Hover a row to read what changed."
    return "Hover a row to read what changed."


def _list_height_for(lst: QtWidgets.QListWidget, count: int) -> int:
    """Generous fixed height so rows and the summary below never crowd."""
    visible = max(1, min(_MAX_VISIBLE_ROWS, count))
    fm = lst.fontMetrics()
    row_h = max(24, fm.height() + 8)
    frame = lst.frameWidth() * 2
    return visible * row_h + frame + 8


def _set_updates_status(win, text: str, tone: str = "muted") -> None:
    lbl = getattr(win, "_updates_status_label", None)
    if lbl is None:
        return
    lbl.setText(text)
    lbl.setVisible(bool(text))
    color = {
        "warn": LEVEL_WARN,
        "err": LEVEL_ERR,
        "muted": VALUE,
    }.get(tone, VALUE)
    lbl.setStyleSheet(f"color: {color};")


def _set_header_update_mark(win, tag: str | None) -> None:
    win._available_update_tag = tag or ""
    mark = getattr(win, "_update_mark_label", None)
    if mark is not None:
        mark.setVisible(bool(tag))
        if tag:
            mark.setToolTip(
                f"WS Skim {tag} is available. Nothing is installed until you choose it."
            )
    from .status_panel import update_banner
    update_banner(win)


def _selected_row(win) -> uc.ReleaseRow | None:
    rows = getattr(win, "_updates_rows", None) or []
    lst = getattr(win, "_updates_list", None)
    if lst is None or not rows:
        return None
    idx = lst.currentRow()
    if 0 <= idx < len(rows):
        return rows[idx]
    return None


def _rollback_target(win) -> uc.ReleaseRow | None:
    """The selected older release, or the newest older release in the list."""
    sel = _selected_row(win)
    if sel is not None and sel.relation == "older" and sel.release is not None:
        return sel
    for row in getattr(win, "_updates_rows", None) or []:
        if row.relation == "older" and row.release is not None:
            return row
    return None


def sync_updates_selection(win) -> None:
    """Update the helper line and button states for the currently selected row."""
    row = _selected_row(win)
    summary = getattr(win, "_updates_summary_label", None)
    if summary is not None:
        summary.setText(_relation_summary(row))

    busy = getattr(win, "_update_thread", None) is not None
    check_btn = getattr(win, "_updates_check_btn", None)
    install_btn = getattr(win, "_updates_install_btn", None)
    back_btn = getattr(win, "_updates_back_btn", None)

    if check_btn is not None:
        check_btn.setEnabled(not busy)

    can_install = bool(row is not None and row.relation == "available" and row.release is not None)
    if install_btn is not None:
        install_btn.setVisible(can_install)
        install_btn.setEnabled(can_install and not busy)

    target = _rollback_target(win)
    if back_btn is not None:
        back_btn.setEnabled(target is not None and not busy)
        if target is not None:
            back_btn.setToolTip(
                f"Go back to {target.tag}. WS Skim will confirm before closing and installing."
            )
        else:
            back_btn.setToolTip("No older release is listed yet. Click Check now first.")


def apply_release_rows(
    win,
    rows: list[uc.ReleaseRow],
    update: uc.Release | None = None,
    *,
    error: str = "",
) -> None:
    """Populate the Updates section widgets from a completed release check."""
    lst = getattr(win, "_updates_list", None)
    prev_tag = (_selected_row(win).tag if _selected_row(win) is not None else "")
    win._updates_rows = list(rows)
    win._available_update = update

    if error:
        _set_updates_status(win, f"Could not check for updates: {error}", tone="err")
        sync_updates_selection(win)
        return

    if lst is not None:
        lst.blockSignals(True)
        lst.clear()
        for row in rows:
            item = QtWidgets.QListWidgetItem(row.line())
            item.setToolTip(row.notes_tooltip())
            lst.addItem(item)
        if rows:
            pick = 0
            if prev_tag:
                for i, r in enumerate(rows):
                    if r.tag == prev_tag:
                        pick = i
                        break
            else:
                for i, r in enumerate(rows):
                    if r.relation == "available":
                        pick = i
                        break
                else:
                    for i, r in enumerate(rows):
                        if r.relation == "this copy":
                            pick = i
                            break
            lst.setCurrentRow(pick)
        lst.setFixedHeight(_list_height_for(lst, len(rows)))
        lst.blockSignals(False)

    if update is not None:
        _set_updates_status(win, "An update is available.", tone="warn")
        _set_header_update_mark(win, update.tag)
    elif rows:
        _set_updates_status(win, "Up to date.", tone="muted")
        _set_header_update_mark(win, None)
    else:
        _set_updates_status(win, "No releases found for this platform.", tone="muted")
        _set_header_update_mark(win, None)

    sync_updates_selection(win)


def seed_updates_panel(win) -> None:
    """Show the currently installed version before the first GitHub check."""
    tag = _current_display_tag()
    row = uc.ReleaseRow(tag=tag, date="", relation="this copy")
    lst = getattr(win, "_updates_list", None)
    win._updates_rows = [row]
    win._available_update = None
    if lst is not None:
        lst.blockSignals(True)
        lst.clear()
        item = QtWidgets.QListWidgetItem(row.line())
        item.setToolTip(f"{tag}\n\nClick Check now to load recent releases and notes from GitHub.")
        lst.addItem(item)
        lst.setCurrentRow(0)
        lst.setFixedHeight(_list_height_for(lst, 1))
        lst.blockSignals(False)
    _set_updates_status(win, "", tone="muted")
    _set_header_update_mark(win, None)
    sync_updates_selection(win)


def start_update_check(win, *, manual: bool = True) -> None:
    """Check GitHub for recent releases in a background thread (check-only)."""
    if getattr(win, "_update_thread", None) is not None:
        return
    _set_updates_status(win, "Checking for updates…", tone="muted")
    t = _CheckReleasesThread(current_fallback=_current_display_tag(), parent=win)
    win._update_thread = t
    sync_updates_selection(win)

    def finished(update, rows, err):
        win._update_thread = None
        if err:
            log.info("update check failed: %s", err)
            if manual:
                apply_release_rows(win, getattr(win, "_updates_rows", []), None, error=err)
            else:
                _set_updates_status(win, "", tone="muted")
                sync_updates_selection(win)
            return
        apply_release_rows(win, rows, update)

    t.done.connect(finished)
    t.finished.connect(t.deleteLater)
    t.start()


def install_selected_update(win) -> None:
    """Install the selected newer release."""
    row = _selected_row(win)
    if row is None or row.relation != "available" or row.release is None:
        return
    _begin_install(win, row.release)


def install_rollback(win) -> None:
    """Go back to the selected older release (or the newest older release)."""
    target = _rollback_target(win)
    if target is None or target.release is None:
        return
    _begin_install(win, target.release)


def _begin_install(win, release: uc.Release) -> None:
    if not uc.installed_tag():
        QtWidgets.QMessageBox.information(
            win, "WS Skim update",
            "This copy of WS Skim was not installed from a release, so it "
            "does not update itself.\n\nReleases are at\n" + uc.RELEASES_PAGE,
        )
        return
    _download_and_install(win, release)


def _download_and_install(win, release: uc.Release) -> None:
    if getattr(win, "_update_download", None) is not None:
        return
    dlg = QtWidgets.QProgressDialog(
        f"Downloading WS Skim {release.tag}…", "Cancel", 0, 100, win)
    dlg.setWindowTitle("WS Skim update")
    dlg.setWindowModality(QtCore.Qt.WindowModal)
    dlg.setMinimumDuration(0)
    dlg.setAutoClose(False)
    dlg.setAutoReset(False)
    t = _DownloadThread(release, win)
    win._update_download = t
    cancelled = {"v": False}

    def on_progress(done, total):
        if total > 0 and not cancelled["v"]:
            dlg.setValue(min(100, int(done * 100 / total)))

    def on_cancel():
        cancelled["v"] = True
        t.cancel()

    def finished(path, err):
        win._update_download = None
        # hide(), not close(): QProgressDialog.closeEvent emits canceled().
        dlg.canceled.disconnect(on_cancel)
        dlg.hide()
        dlg.deleteLater()
        if cancelled["v"]:
            return
        if err or path is None:
            QtWidgets.QMessageBox.warning(
                win, "WS Skim update",
                f"The update could not be downloaded.\n\n{err}\n\n"
                f"You can download it yourself from\n{uc.RELEASES_PAGE}")
            return
        _hand_off(win, release, path)

    t.progress.connect(on_progress)
    t.done.connect(finished)
    t.finished.connect(t.deleteLater)
    dlg.canceled.connect(on_cancel)
    t.start()
    dlg.show()


def _hand_off(win, release, path) -> None:
    ok = QtWidgets.QMessageBox.question(
        win, "WS Skim update",
        f"WS Skim will close, install {release.tag}, and start again.\n"
        "This takes a minute or two. Your settings are kept.",
        QtWidgets.QMessageBox.Ok | QtWidgets.QMessageBox.Cancel,
        QtWidgets.QMessageBox.Ok)
    if ok != QtWidgets.QMessageBox.Ok:
        return
    try:
        uc.start_install(path)
    except Exception as e:
        log.exception("could not start the installer")
        QtWidgets.QMessageBox.warning(
            win, "WS Skim update",
            f"The installer could not be started.\n\n{e}\n\n"
            f"It was downloaded to\n{path}")
        return
    log.info("update: handed off to installer %s; quitting", path)
    win.close()
    QtWidgets.QApplication.quit()


def build_updates_section(win) -> QtWidgets.QGroupBox:
    """Create the Updates QGroupBox for the main window."""
    group = QtWidgets.QGroupBox("Updates")
    group.setObjectName("updatesGroup")
    group.setToolTip(
        "Check GitHub for new releases, install an update, or go back to an "
        "earlier copy. Nothing is installed until you choose it."
    )
    lay = QtWidgets.QVBoxLayout(group)
    lay.setContentsMargins(10, 12, 10, 10)
    lay.setSpacing(8)

    status = QtWidgets.QLabel("")
    status.setFont(ui_font(BODY_PT))
    status.setWordWrap(True)
    status.setVisible(False)
    status.setToolTip("Update status. Nothing is installed until you choose it.")
    lay.addWidget(status)

    lst = QtWidgets.QListWidget()
    lst.setFont(ui_font(BODY_PT))
    lst.setToolTip("Hover a row to read what changed.")
    lst.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
    lst.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
    lst.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
    lst.currentRowChanged.connect(lambda _row: sync_updates_selection(win))
    lay.addWidget(lst)

    lay.addSpacing(2)

    summary = QtWidgets.QLabel("Click Check now to look for updates on GitHub.")
    summary.setProperty("role", "summary")
    summary.setFont(ui_font(BODY_PT))
    summary.setWordWrap(True)
    lay.addWidget(summary)

    btn_row = QtWidgets.QHBoxLayout()
    btn_row.setSpacing(8)
    btn_row.setContentsMargins(0, 2, 0, 0)

    check_btn = QtWidgets.QPushButton("Check now")
    check_btn.setFont(ui_font(BODY_PT))
    check_btn.setToolTip("Look at GitHub now. This does not install anything.")
    check_btn.clicked.connect(lambda _checked=False: start_update_check(win, manual=True))
    btn_row.addWidget(check_btn)

    install_btn = QtWidgets.QPushButton("Install this update")
    install_btn.setFont(ui_font(BODY_PT))
    install_btn.setToolTip("Install the update you selected. You can go back afterwards.")
    install_btn.clicked.connect(lambda _checked=False: install_selected_update(win))
    install_btn.setVisible(False)
    btn_row.addWidget(install_btn)

    back_btn = QtWidgets.QPushButton("Go back")
    back_btn.setFont(ui_font(BODY_PT))
    back_btn.setToolTip("Return to an earlier release from the list.")
    back_btn.clicked.connect(lambda _checked=False: install_rollback(win))
    back_btn.setEnabled(False)
    btn_row.addWidget(back_btn)

    btn_row.addStretch(1)
    lay.addLayout(btn_row)

    win._updates_group = group
    win._updates_status_label = status
    win._updates_list = lst
    win._updates_summary_label = summary
    win._updates_check_btn = check_btn
    win._updates_install_btn = install_btn
    win._updates_back_btn = back_btn

    seed_updates_panel(win)
    return group
