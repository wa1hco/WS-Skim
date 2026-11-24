# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""User settings and log locations, plus one-time migration."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

from ws_skim import user_paths


@pytest.fixture
def isolated_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    if sys.platform.startswith("win"):
        monkeypatch.setenv("APPDATA", str(home / "AppData" / "Roaming"))
        monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData" / "Local"))
    else:
        monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
        monkeypatch.setenv("XDG_STATE_HOME", str(home / ".local" / "state"))
        monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    user_paths._reset_migration_flag()
    return home


def test_linux_defaults(isolated_home):
    if sys.platform.startswith("win"):
        pytest.skip("Linux path layout")
    assert user_paths.config_dir() == isolated_home / ".config" / "ws-skim"
    assert user_paths.log_dir() == isolated_home / ".local" / "state" / "ws-skim" / "logs"
    rec = isolated_home / "WS-Skim" / "recordings"
    assert user_paths.recordings_dir() == rec
    assert user_paths.captures_dir() == rec / "captures"
    assert user_paths.detections_dir() == rec / "detections"
    assert user_paths.screenshots_dir() == rec / "screenshots"


def test_windows_defaults(isolated_home):
    if not sys.platform.startswith("win"):
        pytest.skip("Windows path layout")
    assert user_paths.config_dir() == isolated_home / "AppData" / "Roaming" / "WS-Skim"
    assert user_paths.log_dir() == isolated_home / "AppData" / "Local" / "WS-Skim" / "logs"
    # Windows recordings stay in the program folder.
    assert user_paths.recordings_dir() == user_paths.program_root() / "MSK144"


def test_migrates_in_tree_logs_and_legacy_settings(isolated_home, tmp_path, monkeypatch):
    root = tmp_path / "program"
    (root / "MSK144" / "logs").mkdir(parents=True)
    (root / "MSK144" / "logs" / "map144_old.log").write_text("kept-log\n")
    (root / "ws_skim.py").write_text("# program\n")
    (root / "scripts").mkdir()
    monkeypatch.setattr(user_paths, "program_root", lambda start=None: root)

    if sys.platform.startswith("win"):
        legacy = isolated_home / "AppData" / "Roaming" / "RadioIQ"
        legacy.mkdir(parents=True)
        (legacy / "RadioIQVisualizer.ini").write_text("[General]\nmin_level=-80\n")
    else:
        legacy = isolated_home / ".config" / "RadioIQ"
        legacy.mkdir(parents=True)
        (legacy / "RadioIQVisualizer.conf").write_text("[General]\nmin_level=-80\n")
        old_map = isolated_home / ".config" / "map144"
        old_map.mkdir()
        (old_map / "sdrangel_layout.conf").write_text("layout\n")

    user_paths.migrate_user_data(root)

    assert (user_paths.log_dir() / "map144_old.log").read_text() == "kept-log\n"
    settings = user_paths.settings_file()
    assert settings.is_file()
    assert "min_level=-80" in settings.read_text()
    if not sys.platform.startswith("win"):
        assert (user_paths.config_dir() / "sdrangel_layout.conf").read_text() == "layout\n"

    # Second run does not overwrite a newer settings file.
    settings.write_text("[General]\nmin_level=-50\n")
    user_paths._reset_migration_flag()
    user_paths.migrate_user_data(root)
    assert "min_level=-50" in settings.read_text()


def test_redirect_missing_console(isolated_home, monkeypatch):
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    user_paths.redirect_missing_console()
    try:
        print("hello from pythonw", flush=True)
        assert sys.stderr is sys.stdout
        assert "hello from pythonw" in (user_paths.log_dir() / "console.log").read_text()
    finally:
        sys.stdout.close()


def test_redirect_leaves_real_console_alone(isolated_home):
    before = (sys.stdout, sys.stderr)
    user_paths.redirect_missing_console()
    assert (sys.stdout, sys.stderr) == before
    assert not (user_paths.log_dir() / "console.log").exists()


def test_jt9_dialog_does_not_block_headless(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from ws_skim.jt9_guide import JT9_MISSING_HTML, show_jt9_missing_dialog
    show_jt9_missing_dialog()  # must return immediately
    assert "wsjt.sourceforge.io" in JT9_MISSING_HTML
    assert "MAP144_" not in JT9_MISSING_HTML


def test_linux_honours_xdg_data_home(isolated_home, monkeypatch, tmp_path):
    if sys.platform.startswith("win"):
        pytest.skip("Linux path layout")
    data = tmp_path / "xdg-data"
    monkeypatch.setenv("XDG_DATA_HOME", str(data))
    assert user_paths.recordings_dir() == data / "ws-skim" / "recordings"
    # Default visible path is used when XDG_DATA_HOME is unset.
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    assert user_paths.recordings_dir() == isolated_home / "WS-Skim" / "recordings"


def _program_tree(tmp_path: Path) -> Path:
    root = tmp_path / "program"
    root.mkdir()
    (root / "ws_skim.py").write_text("# program\n")
    (root / "scripts").mkdir()
    return root


def test_migrates_recordings_out_of_program_dir(isolated_home, tmp_path, monkeypatch):
    if sys.platform.startswith("win"):
        pytest.skip("Linux recordings migration")
    root = _program_tree(tmp_path)
    src_det = root / "MSK144" / "detections"
    src_cap = root / "MSK144" / "captures"
    src_det.mkdir(parents=True)
    src_cap.mkdir(parents=True)
    (src_det / "decodes.jsonl").write_text("decode\n")
    (src_det / "ping.wav").write_text("wav\n")
    (src_cap / "cap.wav").write_text("cap\n")
    # logs stay with the existing log migration (copy, not part of recordings)
    (root / "MSK144" / "logs").mkdir()
    (root / "MSK144" / "logs" / "old.log").write_text("log\n")
    # tracked wisdom file must not be moved
    (root / "MSK144" / "jt9_wisdom.dat").write_text("wisdom\n")

    settings = user_paths.settings_file()
    settings.parent.mkdir(parents=True, exist_ok=True)
    old_wav = src_cap / "cap.wav"
    settings.write_text(f"[General]\nselected_wav_path={old_wav}\n")

    monkeypatch.setattr(user_paths, "program_root", lambda start=None: root)
    user_paths.migrate_user_data(root)

    dest = user_paths.recordings_dir()
    assert (dest / "detections" / "decodes.jsonl").read_text() == "decode\n"
    assert (dest / "detections" / "ping.wav").read_text() == "wav\n"
    assert (dest / "captures" / "cap.wav").read_text() == "cap\n"
    assert not (root / "MSK144" / "detections").exists()
    assert not (root / "MSK144" / "captures").exists()
    # logs copied to the log folder; wisdom left in the program folder
    assert (user_paths.log_dir() / "old.log").read_text() == "log\n"
    assert (root / "MSK144" / "logs" / "old.log").read_text() == "log\n"
    assert (root / "MSK144" / "jt9_wisdom.dat").read_text() == "wisdom\n"
    # saved path now points at the new folder
    assert str(dest / "captures" / "cap.wav") in settings.read_text()
    notice = user_paths.take_recordings_notice()
    assert notice is not None and str(dest) in notice
    assert notice.startswith("Recordings moved to ")
    # one-time: a second run does not show the notice again
    user_paths._reset_migration_flag()
    user_paths.migrate_user_data(root)
    assert user_paths.take_recordings_notice() is None
    # still does not overwrite a file already in the new place
    (dest / "detections" / "decodes.jsonl").write_text("newer\n")
    src_det.mkdir(parents=True)
    (src_det / "decodes.jsonl").write_text("stale\n")
    user_paths._reset_migration_flag()
    # stamp already exists, notice stays off; source left because dest exists
    user_paths.migrate_user_data(root)
    assert (dest / "detections" / "decodes.jsonl").read_text() == "newer\n"
    assert (src_det / "decodes.jsonl").read_text() == "stale\n"


def test_recordings_copy_when_move_fails_leaves_source(isolated_home, tmp_path, monkeypatch):
    if sys.platform.startswith("win"):
        pytest.skip("Linux recordings migration")
    root = _program_tree(tmp_path)
    src = root / "MSK144" / "detections"
    src.mkdir(parents=True)
    (src / "ping.wav").write_text("wav\n")
    monkeypatch.setattr(user_paths, "program_root", lambda start=None: root)

    real_move = __import__("shutil").move

    def _exdev(src_path, dest_path, *args, **kwargs):
        raise OSError(18, "Invalid cross-device link")  # errno.EXDEV

    monkeypatch.setattr("shutil.move", _exdev)
    user_paths.migrate_user_data(root)

    dest = user_paths.recordings_dir() / "detections" / "ping.wav"
    assert dest.read_text() == "wav\n"
    assert (src / "ping.wav").read_text() == "wav\n"  # source left
    note = root / "MSK144" / "WHERE RECORDINGS WENT.txt"
    assert note.is_file()
    assert str(user_paths.recordings_dir()) in note.read_text()
    notice = user_paths.take_recordings_notice()
    assert notice is not None and "copied" in notice.lower()
    assert "program folder" in notice


def test_recordings_copy_failure_does_not_delete_source(isolated_home, tmp_path, monkeypatch):
    if sys.platform.startswith("win"):
        pytest.skip("Linux recordings migration")
    root = _program_tree(tmp_path)
    src = root / "MSK144" / "detections"
    src.mkdir(parents=True)
    (src / "ping.wav").write_text("wav\n")
    monkeypatch.setattr(user_paths, "program_root", lambda start=None: root)

    def _exdev(src_path, dest_path, *args, **kwargs):
        raise OSError(18, "Invalid cross-device link")

    def _fail_copy(*args, **kwargs):
        raise OSError("copy failed")

    monkeypatch.setattr("shutil.move", _exdev)
    monkeypatch.setattr("shutil.copy2", _fail_copy)
    user_paths.migrate_user_data(root)

    assert (src / "ping.wav").read_text() == "wav\n"
    dest = user_paths.recordings_dir() / "detections" / "ping.wav"
    assert not dest.exists()

