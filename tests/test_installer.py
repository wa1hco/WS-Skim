# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""Installer pieces that can be checked without a clean machine.

The full install on clean Linux and Windows runners is in
.github/workflows/installers.yml.
"""

from __future__ import annotations

import io
import os
import shutil
import stat
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools" / "dev"))

import stage_release  # noqa: E402

from ws_skim import __version__  # noqa: E402
from ws_skim import buildinfo  # noqa: E402

needs_bash = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None,
    reason="needs bash",
)
needs_git = pytest.mark.skipif(
    not (ROOT / ".git").exists() or shutil.which("git") is None,
    reason="needs a git checkout",
)


# ── version / tag ────────────────────────────────────────────────────────

@pytest.mark.parametrize("tag", [f"v{__version__}", f"v{__version__}-test", f"v{__version__}-rc.1"])
def test_check_tag_accepts_matching(tag):
    stage_release.check_tag(tag, __version__)


@pytest.mark.parametrize("tag", [__version__, "v9.9.9", f"v{__version__}x", f"v{__version__}-"])
def test_check_tag_rejects_mismatch(tag):
    with pytest.raises(SystemExit):
        stage_release.check_tag(tag, __version__)


def test_app_version_matches_package():
    assert stage_release.app_version() == __version__


def test_buildinfo_reads_build_file(tmp_path):
    (tmp_path / "BUILD").write_text("abc1234\n", encoding="utf-8")
    assert buildinfo.version_string(tmp_path) == f"{__version__} (abc1234)"


def test_buildinfo_without_hash_is_plain_version(tmp_path):
    # tmp_path is neither a git checkout nor has BUILD.
    assert buildinfo.version_string(tmp_path) == __version__


def test_display_version_uses_the_release_tag(tmp_path):
    (tmp_path / "RELEASE").write_text("v0.1.4-test.35\n", encoding="utf-8")
    (tmp_path / "BUILD").write_text("abc1234\n", encoding="utf-8")
    assert buildinfo.display_version(tmp_path) == "0.1.4-test.35"


def test_display_version_accepts_a_tag_without_the_leading_v(tmp_path):
    (tmp_path / "RELEASE").write_text("0.1.4-test.35\n", encoding="utf-8")
    assert buildinfo.display_version(tmp_path) == "0.1.4-test.35"


def test_display_version_falls_back_to_the_build_hash(tmp_path):
    (tmp_path / "BUILD").write_text("abc1234\n", encoding="utf-8")
    assert buildinfo.display_version(tmp_path) == f"{__version__} (abc1234)"


def test_display_version_without_release_or_hash_is_plain(tmp_path):
    assert buildinfo.display_version(tmp_path) == __version__


def test_window_titles_and_about_use_display_version():
    for rel in ("ws_skim/gui/ui.py", "ws_skim/gui/displays.py", "ws_skim.py",
                "ws_skim/gui/status_panel.py", "ws_skim/gui/update_ui.py"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "display_version" in text
        assert "v{__version__}" not in text


def test_status_panel_version_text_prefixes_display_version(monkeypatch):
    # This file also runs on the Python 3.13 refusal job, which has no Qt.
    pytest.importorskip("PyQt5")
    monkeypatch.setattr("ws_skim.buildinfo.display_version", lambda: "0.1.4-test.35")
    monkeypatch.setattr("ws_skim.buildinfo.version_string", lambda: "0.1.4 (abc1234)")
    from ws_skim.gui.status_panel import version_text
    ver, build = version_text()
    assert ver == "v0.1.4-test.35"
    assert build == "0.1.4 (abc1234)"


# ── staging ──────────────────────────────────────────────────────────────

@needs_git
def test_stage_excludes_developer_paths(tmp_path):
    out = tmp_path / "stage"
    names = stage_release.stage(out)
    for gone in ("tests", ".github", ".claude", "CLAUDE.md", "experiments"):
        assert gone not in names
    # The installer needs the Skimmer Manager manifest; other docs stay out.
    template = "docs/skimmers.d/ws-skim.json.template"
    assert "docs" in names
    staged_docs = sorted(
        str(p.relative_to(out)).replace(os.sep, "/")
        for p in (out / "docs").rglob("*") if p.is_file()
    )
    assert staged_docs == [template]
    committed = subprocess.check_output(
        ["git", "-C", str(ROOT), "show", f"HEAD:{template}"])
    assert (out / template).read_bytes() == committed
    for kept in ("ws_skim.py", "ws_skim", "scripts", "LICENSE",
                 "NOTICE", "requirements.txt"):
        assert kept in names, kept
    assert not (out / "experiments").exists()
    assert not (out / "tools" / "dev" / "experiments").exists()
    assert (out / "tools" / "dev" / "ab_blocks.py").is_file()
    head = subprocess.check_output(
        ["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], text=True).strip()
    assert (out / "BUILD").read_text().strip() == head
    if sys.platform != "win32":
        assert (out / "scripts" / "run.sh").stat().st_mode & stat.S_IXUSR


# ── Linux desktop launcher ───────────────────────────────────────────────

def _env(home: Path) -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("XDG_")}
    env["HOME"] = str(home)
    # No xdg-user-dir on PATH lookups beyond the system's; fine either way.
    return env


@needs_bash
def test_install_desktop_adds_and_removes(tmp_path):
    home = tmp_path / "home"
    (home / "Desktop").mkdir(parents=True)
    script = ROOT / "scripts" / "install-desktop.sh"
    subprocess.run(["bash", str(script)], env=_env(home), check=True, capture_output=True)

    menu = home / ".local/share/applications/ws-skim.desktop"
    desk = home / "Desktop/ws-skim.desktop"
    for f in (menu, desk):
        text = f.read_text()
        assert f.stat().st_mode & stat.S_IXUSR
        assert "Name=WS Skim" in text
        assert f'Exec="{ROOT}/scripts/run.sh"' in text
        assert f"Icon={ROOT}/scripts/assets/ws-skim.png" in text

    subprocess.run(["bash", str(script), "--remove"], env=_env(home), check=True,
                   capture_output=True)
    assert not menu.exists() and not desk.exists()


@needs_bash
def test_install_desktop_without_desktop_folder(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    r = subprocess.run(["bash", str(ROOT / "scripts" / "install-desktop.sh")],
                       env=_env(home), check=True, capture_output=True, text=True)
    assert (home / ".local/share/applications/ws-skim.desktop").is_file()
    assert "skipped the desktop icon" in r.stdout


# ── Linux self-extracting installer ──────────────────────────────────────

def _make_installer(tmp_path: Path) -> Path:
    """Header + tiny payload, the same way build-installer.sh assembles it."""
    tree = tmp_path / "tree"
    (tree / "scripts").mkdir(parents=True)
    (tree / "hello.txt").write_text("hi\n")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        tar.add(tree, arcname=".")
    header = (ROOT / "packaging/linux/installer-header.sh").read_text()
    inst = tmp_path / "ws-skim-linux-install.sh"
    inst.write_bytes(header.replace("@VERSION@", "9.9.9").encode() + buf.getvalue())
    return inst


@needs_bash
def test_linux_installer_extracts_and_updates(tmp_path):
    inst = _make_installer(tmp_path)
    dest = tmp_path / "dest dir"
    run = lambda: subprocess.run(  # noqa: E731
        ["bash", str(inst), "--dest", str(dest), "--extract-only"],
        env=_env(tmp_path), check=True, capture_output=True, text=True)
    run()
    assert (dest / "hello.txt").read_text() == "hi\n"
    assert (dest / ".ws-skim-install").read_text().strip() == "9.9.9"

    # Update keeps the venv and recordings, drops stale program files.
    (dest / ".venv").mkdir()
    (dest / "MSK144").mkdir()
    (dest / "MSK144" / "rec.wav").write_text("x")
    (dest / "stale.py").write_text("x")
    run()
    assert (dest / ".venv").is_dir()
    assert (dest / "MSK144" / "rec.wav").exists()
    assert not (dest / "stale.py").exists()


@needs_bash
def test_linux_installer_refuses_foreign_folder(tmp_path):
    inst = _make_installer(tmp_path)
    dest = tmp_path / "someone_elses"
    dest.mkdir()
    (dest / "precious.txt").write_text("keep me")
    r = subprocess.run(["bash", str(inst), "--dest", str(dest), "--extract-only"],
                       env=_env(tmp_path), capture_output=True, text=True)
    assert r.returncode != 0
    assert (dest / "precious.txt").read_text() == "keep me"
    r = subprocess.run(["bash", str(inst), "--dest", str(dest), "--uninstall"],
                       env=_env(tmp_path), capture_output=True, text=True)
    assert r.returncode != 0
    assert (dest / "precious.txt").exists()


@needs_bash
def test_linux_uninstaller_keeps_recordings(tmp_path):
    inst = _make_installer(tmp_path)
    dest = tmp_path / "install"
    home = tmp_path / "home"
    home.mkdir()
    env = _env(home)
    subprocess.run(["bash", str(inst), "--dest", str(dest), "--extract-only"],
                   env=env, check=True, capture_output=True, text=True)
    (dest / "MSK144").mkdir()
    (dest / "MSK144" / "old.wav").write_text("legacy")
    rec = home / "WS-Skim" / "recordings" / "captures"
    rec.mkdir(parents=True)
    (rec / "new.wav").write_text("kept")
    r = subprocess.run(["bash", str(inst), "--dest", str(dest), "--uninstall"],
                       env=env, check=True, capture_output=True, text=True)
    # Program files are gone; leftover program-dir recordings remain.
    assert not (dest / "hello.txt").exists()
    assert (dest / "MSK144" / "old.wav").read_text() == "legacy"
    # The visible home recordings folder is never touched.
    assert (rec / "new.wav").read_text() == "kept"
    assert "Recordings" in r.stdout or "recordings" in r.stdout


# ── Windows installer script sanity (no Inno compiler here) ──────────────

def test_inno_script_references_existing_files():
    iss = (ROOT / "packaging/windows/ws-skim.iss").read_text(encoding="utf-8")
    for rel in ("scripts\\windows\\assets\\ws-skim.ico",
                "scripts\\windows\\install.ps1"):
        assert rel in iss, rel
        assert (ROOT / rel.replace("\\", "/")).is_file(), rel
    assert "OutputBaseFilename=WS-Skim-Setup" in iss
    assert "PrivilegesRequired=lowest" in iss
    # Shortcuts start the GUI with pythonw.exe (no console window).
    assert r"\.venv\Scripts\pythonw.exe" in iss
    # Taskbar grouping: same id as ws_skim.app_identity.WINDOWS_APP_USER_MODEL_ID.
    assert 'AppUserModelID: "wa1hco.WSSkim"' in iss



# ── install.sh Python choice (range from pyproject.toml requires-python) ──

import python_versions  # noqa: E402


def _python_block() -> str:
    text = (ROOT / "scripts" / "install.sh").read_text()
    a = text.index("# Find a Python WS Skim supports")
    b = text.index("# Debian/Ubuntu ship python3 without venv/ensurepip")
    return text[a:b]


def _write_requires(repo: Path, req: str = ">=3.10,<3.13") -> None:
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "pyproject.toml").write_text(
        f'[project]\nname = "ws-skim"\nrequires-python = "{req}"\n',
        encoding="utf-8",
    )


def _fake(path, ok: bool):
    path.parent.mkdir(parents=True, exist_ok=True)
    real = sys.executable
    path.write_text("#!/bin/sh\n" + (f'exec "{real}" "$@"\n' if ok else "exit 1\n"))
    path.chmod(0o755)


def _fake_at(path: Path, minor: int) -> None:
    """A python3.* stub that reports itself as 3.<minor>."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # Python 3.13+ refuses to construct sys.version_info, so rewrite the
    # two snippets install.sh actually runs (the range check and the OK line).
    # Absolute shebang so the stub runs even when PATH has no python3
    # (the tests hide the runner's interpreters on purpose).
    path.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        f"FAKE = (3, {minor}, 0)\n"
        "if len(sys.argv) >= 3 and sys.argv[1] == '-c':\n"
        "    code = sys.argv[2]\n"
        "    code = code.replace('sys.version_info[:3]', repr(FAKE))\n"
        "    code = code.replace('sys.version_info[:2]', repr(FAKE[:2]))\n"
        "    exec(code)\n"
        "    sys.exit(0)\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    path.chmod(0o755)


def _host_tools(tmp_path: Path) -> Path:
    """Shell tools install.sh needs, without the runner's python3.* binaries.

    A PATH of ``bin_dir:/usr/bin:/bin`` lets Ubuntu 24.04's system
    python3.12 satisfy tests that are supposed to see only a newer
    Python, so the installer looks successful when it should stop.
    """
    tools = tmp_path / "_host_tools"
    tools.mkdir(exist_ok=True)
    for name in ("sed", "head", "printf", "rm", "mv", "env", "bash", "sh",
                 "cat", "chmod", "mkdir", "ln", "cp", "ls", "tr"):
        dest = tools / name
        if dest.exists():
            continue
        for root in ("/usr/bin", "/bin"):
            src = Path(root) / name
            if src.is_file() or src.is_symlink():
                dest.symlink_to(src)
                break
    return tools


def _run_python_block(tmp_path: Path, repo: Path, bin_dir: Path | None = None,
                      extra_env: dict | None = None, echo_choice: bool = True):
    script = tmp_path / "block.sh"
    body = "set -euo pipefail\n" + _python_block()
    if echo_choice:
        body += 'echo "CHOSE=$PYTHON_CMD"\n'
    script.write_text(body, encoding="utf-8")
    tools = _host_tools(tmp_path)
    env = {
        "PATH": f"{bin_dir}:{tools}" if bin_dir else str(tools),
        "HOME": str(tmp_path),
        "REPO_DIR": str(repo),
    }
    if extra_env:
        env.update(extra_env)
    return subprocess.run(["bash", str(script)], capture_output=True, text=True, env=env)


needs_supported_standin = pytest.mark.skipif(
    not python_versions.allows(sys.version_info[:2]),
    reason="needs a supported Python to stand in for one",
)


@pytest.mark.skipif(sys.platform == "win32", reason="bash script")
@needs_supported_standin
def test_install_sh_skips_unsupported_python_and_rebuilds_venv(tmp_path):
    repo = tmp_path / "repo"
    _write_requires(repo)
    bin_ = tmp_path / "bin"
    _fake(bin_ / "python3", ok=False)          # system Python is too new
    _fake(bin_ / "python3.12", ok=True)        # a supported one is installed
    _fake(repo / ".venv" / "bin" / "python", ok=False)  # old unsupported venv
    r = _run_python_block(tmp_path, repo, bin_dir=bin_)
    assert r.returncode == 0, r.stderr
    assert "CHOSE=python3.12" in r.stdout
    assert (repo / ".venv.old").is_dir()
    assert not (repo / ".venv").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="bash script")
def test_install_sh_rejects_unsupported_ws_skim_python(tmp_path):
    repo = tmp_path / "repo"
    _write_requires(repo)
    _fake(tmp_path / "py314", ok=False)
    r = _run_python_block(tmp_path, repo, extra_env={"WS_SKIM_PYTHON": str(tmp_path / "py314")},
                          echo_choice=False)
    assert r.returncode != 0 and "not Python 3.10-3.12" in r.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="bash script")
def test_install_sh_prefers_newest_supported_python(tmp_path):
    repo = tmp_path / "repo"
    _write_requires(repo)
    bin_ = tmp_path / "bin"
    _fake_at(bin_ / "python3.11", 11)
    _fake_at(bin_ / "python3.12", 12)
    _fake_at(bin_ / "python3.10", 10)
    r = _run_python_block(tmp_path, repo, bin_dir=bin_)
    assert r.returncode == 0, r.stderr
    assert "CHOSE=python3.12" in r.stdout


@pytest.mark.skipif(sys.platform == "win32", reason="bash script")
def test_install_sh_does_not_pick_python_313(tmp_path):
    repo = tmp_path / "repo"
    _write_requires(repo)
    bin_ = tmp_path / "bin"
    _fake_at(bin_ / "python3.13", 13)
    _fake_at(bin_ / "python3", 13)
    r = _run_python_block(tmp_path, repo, bin_dir=bin_, echo_choice=False)
    assert r.returncode != 0
    assert "needs Python 3.12 or older" in r.stderr
    assert "python3.12 package" in r.stderr
    assert "deadsnakes" in r.stderr
    assert "uv" in r.stderr
    assert "astral.sh" not in r.stderr + r.stdout
    assert "setting up a private Python" not in r.stderr + r.stdout
    assert "CHOSE=python3.13" not in r.stdout


@pytest.mark.skipif(sys.platform == "win32", reason="bash script")
def test_install_sh_stops_when_only_newer_python_exists(tmp_path):
    repo = tmp_path / "repo"
    _write_requires(repo)
    bin_ = tmp_path / "bin"
    _fake_at(bin_ / "python3.14", 14)
    _fake_at(bin_ / "python3", 14)
    r = _run_python_block(tmp_path, repo, bin_dir=bin_, echo_choice=False)
    assert r.returncode != 0
    assert "needs Python 3.12 or older (3.10, 3.11 or 3.12)" in r.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="bash script")
def test_install_sh_range_follows_pyproject(tmp_path):
    repo = tmp_path / "repo"
    _write_requires(repo, req=">=3.11,<3.12")  # only 3.11
    bin_ = tmp_path / "bin"
    _fake_at(bin_ / "python3.12", 12)
    _fake_at(bin_ / "python3.11", 11)
    r = _run_python_block(tmp_path, repo, bin_dir=bin_)
    assert r.returncode == 0, r.stderr
    assert "CHOSE=python3.11" in r.stdout


@pytest.mark.skipif(sys.platform == "win32", reason="bash script")
def test_install_sh_refuses_running_python_when_unsupported(tmp_path):
    if python_versions.allows(sys.version_info[:2]):
        pytest.skip("this Python is supported")
    repo = tmp_path / "repo"
    _write_requires(repo)
    bin_ = tmp_path / "bin"
    _fake(bin_ / "python3", ok=True)
    _fake(bin_ / f"python3.{sys.version_info[1]}", ok=True)
    r = _run_python_block(tmp_path, repo, bin_dir=bin_, echo_choice=False)
    assert r.returncode != 0
    assert "or older" in r.stderr


def test_windows_installer_pins_supported_python():
    text = (ROOT / "scripts" / "windows" / "install.ps1").read_text(encoding="utf-8")
    assert "requires-python" in text
    assert "PyMaxMinor" in text
    assert "Python.Python.3.$($script:PyMaxMinor)" in text
    cap = python_versions.max_release()[1]
    assert f"$ver = '3.{cap}." in text
    assert "prefers Python 3.14" not in text.lower()


def test_inno_setup_accepts_supported_python_only():
    iss = (ROOT / "packaging" / "windows" / "ws-skim.iss").read_text(encoding="utf-8")
    lo, hi = python_versions.min_release()[1], python_versions.max_release()[1]
    assert f"for Minor := {lo} to {hi} do" in iss
