# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""Settings, log and recordings locations outside the program folder.

Linux uses the XDG directories (``~/.config/ws-skim`` and
``~/.local/state/ws-skim`` when unset) for settings and logs, and a
visible folder (``~/WS-Skim/recordings``) for captures and decode
recordings. Windows uses ``%APPDATA%\\WS-Skim`` and
``%LOCALAPPDATA%\\WS-Skim`` for settings and logs; recordings stay
in the program folder (``MSK144``) as before.

Reinstalling, updating or removing the program does not touch these
user folders.

A one-time migration copies older in-tree logs (``MSK144/logs``) and
existing Qt / ``~/.config/map144`` settings into the new places, and
on Linux moves recordings out of the program folder.
"""

from __future__ import annotations

import errno
import os
import shutil
import sys
from pathlib import Path

APP_DIR_NAME = "ws-skim"
WIN_APP_DIR_NAME = "WS-Skim"
SETTINGS_FILENAME = "settings.ini"
# Visible-to-the-operator recordings folder on Linux (not a hidden XDG path).
VISIBLE_RECORDINGS_ROOT = "WS-Skim"
VISIBLE_RECORDINGS_SUBDIR = "recordings"
_RECORDINGS_NOTICE_STAMP = "recordings_location_noted"
# Subfolders of the old in-tree MSK144/ directory that hold recordings.
_RECORDING_SUBDIRS = (
    "detections",
    "captures",
    "analysis",
    "diagnostics",
    "simulations",
)

# Qt org/app used before this path change.
_LEGACY_QT_ORG = "RadioIQ"
_LEGACY_QT_APP = "RadioIQVisualizer"
_LEGACY_MAP144_CONFIG = "map144"

_migrated = False
_recordings_notice: str | None = None


def program_root(start: Path | None = None) -> Path:
    """The folder that contains ``ws_skim.py`` and ``scripts/``."""
    p = Path(start or __file__).resolve()
    candidates = [p, *p.parents]
    for cand in candidates:
        if (cand / "ws_skim.py").is_file() and (cand / "scripts").is_dir():
            return cand
    return Path(__file__).resolve().parents[1]


def config_dir() -> Path:
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / WIN_APP_DIR_NAME
    xdg = (os.environ.get("XDG_CONFIG_HOME") or "").strip()
    if xdg:
        return Path(xdg) / APP_DIR_NAME
    return Path.home() / ".config" / APP_DIR_NAME


def state_dir() -> Path:
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / WIN_APP_DIR_NAME
    xdg = (os.environ.get("XDG_STATE_HOME") or "").strip()
    if xdg:
        return Path(xdg) / APP_DIR_NAME
    return Path.home() / ".local" / "state" / APP_DIR_NAME


def log_dir() -> Path:
    return state_dir() / "logs"


def settings_file() -> Path:
    return config_dir() / SETTINGS_FILENAME


def recordings_dir() -> Path:
    """Where captures, decode WAVs and related recordings are saved.

    On Linux the default is the visible folder ``~/WS-Skim/recordings``,
    which File → Captures → Browse Captures Folder opens (the
    ``captures`` subfolder).  If ``XDG_DATA_HOME`` is set (tests and
    custom layouts), recordings go under that tree instead.  Windows
    keeps the existing program-folder location ``MSK144``.
    """
    if sys.platform.startswith("win"):
        return program_root() / "MSK144"
    xdg = (os.environ.get("XDG_DATA_HOME") or "").strip()
    if xdg:
        return Path(xdg) / APP_DIR_NAME / VISIBLE_RECORDINGS_SUBDIR
    return Path.home() / VISIBLE_RECORDINGS_ROOT / VISIBLE_RECORDINGS_SUBDIR


def captures_dir() -> Path:
    return recordings_dir() / "captures"


def detections_dir() -> Path:
    return recordings_dir() / "detections"


def analysis_dir() -> Path:
    return recordings_dir() / "analysis"


def diagnostics_dir() -> Path:
    return recordings_dir() / "diagnostics"


def simulations_dir() -> Path:
    return recordings_dir() / "simulations"


def screenshots_dir() -> Path:
    """View → Screenshots output.

    Linux: under the recordings folder. Windows: the existing
    ``docs/figures`` location in the program folder (used by the slide
    deck).
    """
    if sys.platform.startswith("win"):
        return program_root() / "docs" / "figures"
    return recordings_dir() / "screenshots"


def recordings_notice() -> str | None:
    """One-time status-bar text, or None if there is nothing to show."""
    return _recordings_notice


def take_recordings_notice() -> str | None:
    """Return and clear the one-time recordings notice."""
    global _recordings_notice
    msg = _recordings_notice
    _recordings_notice = None
    return msg


def _legacy_qt_conf() -> Path | None:
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        ini = Path(base) / _LEGACY_QT_ORG / f"{_LEGACY_QT_APP}.ini"
        return ini if ini.is_file() else None
    xdg = (os.environ.get("XDG_CONFIG_HOME") or "").strip()
    cfg = Path(xdg) if xdg else Path.home() / ".config"
    conf = cfg / _LEGACY_QT_ORG / f"{_LEGACY_QT_APP}.conf"
    return conf if conf.is_file() else None


def _legacy_map144_config() -> Path | None:
    if sys.platform.startswith("win"):
        return None
    xdg = (os.environ.get("XDG_CONFIG_HOME") or "").strip()
    cfg = Path(xdg) if xdg else Path.home() / ".config"
    old = cfg / _LEGACY_MAP144_CONFIG
    return old if old.is_dir() else None


def _copy_file(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        return
    shutil.copy2(src, dest)


def _copy_tree_files(src: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        target = dest / item.name
        if item.is_dir():
            _copy_tree_files(item, target)
        elif not target.exists():
            shutil.copy2(item, target)


def _migrate_qt_keys(dest: Path) -> None:
    """Copy keys from the old RadioIQ QSettings store if dest is empty."""
    try:
        from PyQt5 import QtCore
    except ImportError:
        return
    if dest.is_file() and dest.stat().st_size > 0:
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    old = QtCore.QSettings(_LEGACY_QT_ORG, _LEGACY_QT_APP)
    keys = old.allKeys()
    if not keys:
        return
    new = QtCore.QSettings(str(dest), QtCore.QSettings.IniFormat)
    if new.allKeys():
        return
    for key in keys:
        new.setValue(key, old.value(key))
    new.sync()


def migrate_user_data(root: Path | None = None) -> None:
    """Copy older settings and logs into the new locations once.

    On Linux, recordings in the program folder (``MSK144/detections``,
    ``captures``, and the other recording subfolders) are moved to
    ``recordings_dir()``.  If a move is not possible (for example it
    would cross filesystems), the files are copied and the originals
    are left in place with a short note.  Never overwrites a file that
    already exists in the new place, and never deletes a source file
    unless it was moved successfully.

    Idempotent.
    """
    global _migrated
    if _migrated:
        return
    _migrated = True
    cfg = config_dir()
    logs = log_dir()
    cfg.mkdir(parents=True, exist_ok=True)
    logs.mkdir(parents=True, exist_ok=True)

    dest = settings_file()
    legacy_conf = _legacy_qt_conf()
    if legacy_conf is not None and not dest.exists():
        _copy_file(legacy_conf, dest)
    if not dest.exists() or dest.stat().st_size == 0:
        _migrate_qt_keys(dest)

    old_map = _legacy_map144_config()
    if old_map is not None:
        _copy_tree_files(old_map, cfg)

    tree = program_root(root)
    old_logs = tree / "MSK144" / "logs"
    if old_logs.is_dir():
        for item in old_logs.iterdir():
            if item.is_file() and not (logs / item.name).exists():
                shutil.copy2(item, logs / item.name)

    result = _migrate_linux_recordings(tree)
    _maybe_set_recordings_notice(result)


def _same_path(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return os.path.normpath(str(a)) == os.path.normpath(str(b))


def _relocate_file(src: Path, dest: Path) -> tuple[int, int, bool]:
    """Move one file, or copy and leave the source if a move is not possible.

    Returns (n_moved, n_copied, left_behind).  Never overwrites dest, and
    never deletes src unless the move succeeded.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        return (0, 0, True)
    try:
        shutil.move(str(src), str(dest))
        return (1, 0, False)
    except OSError:
        try:
            shutil.copy2(src, dest)
            return (0, 1, True)
        except OSError:
            if dest.exists():
                try:
                    if not src.exists() or dest.stat().st_size != src.stat().st_size:
                        dest.unlink()
                except OSError:
                    pass
            return (0, 0, True)


def _relocate_dir(src: Path, dest: Path) -> tuple[int, int, bool]:
    """Move a directory tree, merging into dest if it already exists."""
    if not dest.exists():
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
            n = sum(1 for p in dest.rglob("*") if p.is_file())
            return (n, 0, False)
        except OSError as exc:
            if getattr(exc, "errno", None) not in (errno.EXDEV, errno.EPERM, errno.EACCES) and not isinstance(exc, shutil.Error):
                # Still try a copy for other move failures (e.g. some FS types).
                pass
    dest.mkdir(parents=True, exist_ok=True)
    moved = copied = 0
    left = False
    for item in list(src.iterdir()):
        m, c, l = _relocate_item(item, dest / item.name)
        moved += m
        copied += c
        left = left or l
    if not left and src.is_dir() and not any(src.iterdir()):
        try:
            src.rmdir()
        except OSError:
            pass
    return (moved, copied, left)


def _relocate_item(src: Path, dest: Path) -> tuple[int, int, bool]:
    if src.is_dir():
        return _relocate_dir(src, dest)
    if src.is_file():
        return _relocate_file(src, dest)
    return (0, 0, True)


def _rewrite_saved_paths(old_root: Path, new_root: Path) -> None:
    """Point settings at the new folder when the file was relocated."""
    path = settings_file()
    if not path.is_file():
        return
    try:
        old_resolved = old_root.resolve()
    except OSError:
        old_resolved = old_root
    text = path.read_text(encoding="utf-8")
    out: list[str] = []
    changed = False
    for line in text.splitlines(keepends=True):
        stripped = line.lstrip()
        if "=" not in line or stripped.startswith((";", "#", "[")):
            out.append(line)
            continue
        key, _, val = line.partition("=")
        raw = val.strip()
        if not raw:
            out.append(line)
            continue
        candidate = Path(raw)
        try:
            rel = candidate.resolve().relative_to(old_resolved)
        except (ValueError, OSError):
            out.append(line)
            continue
        new_path = new_root / rel
        if new_path.exists():
            nl = "\n" if line.endswith("\n") else ""
            out.append(f"{key}={new_path}{nl}")
            changed = True
        else:
            out.append(line)
    if changed:
        path.write_text("".join(out), encoding="utf-8")


def _migrate_linux_recordings(tree: Path) -> tuple[int, int, bool]:
    """Move in-tree Linux recordings into recordings_dir().

    Returns (n_moved, n_copied, left_behind).  Windows is left alone.
    """
    if sys.platform.startswith("win"):
        return (0, 0, False)
    src_root = tree / "MSK144"
    dest_root = recordings_dir()
    if not src_root.is_dir() or _same_path(src_root, dest_root):
        return (0, 0, False)
    moved = copied = 0
    left = False
    for name in _RECORDING_SUBDIRS:
        src = src_root / name
        if not src.exists():
            continue
        m, c, l = _relocate_item(src, dest_root / name)
        moved += m
        copied += c
        left = left or l
    if moved or copied:
        _rewrite_saved_paths(src_root, dest_root)
    if copied and left:
        note = src_root / "WHERE RECORDINGS WENT.txt"
        if not note.exists():
            note.write_text(
                "WS Skim now saves recordings in:\n"
                f"  {dest_root}\n\n"
                "A copy of the earlier files was left here because they "
                "could not be moved.\n",
                encoding="utf-8",
            )
    return (moved, copied, left)


def _maybe_set_recordings_notice(result: tuple[int, int, bool]) -> None:
    """One-time status-bar note with the recordings folder, Linux only."""
    global _recordings_notice
    if sys.platform.startswith("win"):
        return
    stamp = config_dir() / _RECORDINGS_NOTICE_STAMP
    if stamp.is_file():
        return
    dest = recordings_dir()
    stamp.parent.mkdir(parents=True, exist_ok=True)
    moved, copied, left = result
    if copied and left:
        _recordings_notice = (
            f"Recordings copied to {dest}. The earlier copies are still "
            "in the program folder."
        )
    elif moved:
        _recordings_notice = f"Recordings moved to {dest}."
    else:
        _recordings_notice = f"Recordings are saved in {dest}."
    try:
        stamp.write_text(str(dest) + "\n", encoding="utf-8")
    except OSError:
        pass


def qsettings():
    """Qt settings stored in the user config directory."""
    migrate_user_data()
    from PyQt5 import QtCore
    path = settings_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    return QtCore.QSettings(str(path), QtCore.QSettings.IniFormat)


class LazySettings:
    """QSettings stand-in that opens the store on first use.

    Modules bind ``_SETTINGS`` at import time; deferring the real
    QSettings until first use lets the one-time migration run first and
    keeps importing this module free of Qt.
    """

    def __init__(self):
        self._inner = None

    def _get(self):
        if self._inner is None:
            self._inner = qsettings()
        return self._inner

    def value(self, *args, **kwargs):
        return self._get().value(*args, **kwargs)

    def setValue(self, *args, **kwargs):
        return self._get().setValue(*args, **kwargs)

    def sync(self):
        return self._get().sync()

    def fileName(self):
        return self._get().fileName()


#: The app-wide settings store (shared by the main window and analysis windows).
SETTINGS = LazySettings()


def redirect_missing_console() -> None:
    """Give pythonw.exe (no console) somewhere to write.

    Under pythonw ``sys.stdout``/``sys.stderr`` are None, so print(),
    logging's StreamHandler and faulthandler would fail.  Send them to
    ``console.log`` in the log folder instead.
    """
    if sys.stdout is not None and sys.stderr is not None:
        return
    logs = log_dir()
    logs.mkdir(parents=True, exist_ok=True)
    stream = open(logs / "console.log", "a", buffering=1, encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream


# For tests: allow a second migration after they change HOME / XDG.
def _reset_migration_flag() -> None:
    global _migrated, _recordings_notice
    _migrated = False
    _recordings_notice = None
