# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""Pytest hooks for the WS Skim test suite."""

from __future__ import annotations

import logging
import threading

import pytest

log = logging.getLogger(__name__)

_WORKER_NAME_MARKERS = ("tfmf-period", "extract_and_decode")


def _stop_background_workers():
    # The 3.13 CI job installs pytest only (no numpy).  Skip cleanup when
    # the engine cannot be imported.
    try:
        from ws_skim.engine import stop_all_background_workers
    except ImportError:
        return
    stop_all_background_workers(timeout_s=15.0)


@pytest.fixture(autouse=True)
def _join_engine_background_workers():
    """After each test, join Engine TFMF / decode workers left running."""
    yield
    _stop_background_workers()


def _live_worker_threads() -> list[threading.Thread]:
    return [
        t for t in threading.enumerate()
        if t is not threading.main_thread()
        and any(mark in t.name for mark in _WORKER_NAME_MARKERS)
        and t.is_alive()
    ]


def pytest_sessionfinish(session, exitstatus):
    # Last-chance join in case a test created workers without an Engine
    # instance in the live set. Then report anything still running so a
    # shutdown abort has a clear cause in the log.
    _stop_background_workers()
    leftover = _live_worker_threads()
    if leftover:
        names = ", ".join(f"{t.name}(daemon={t.daemon})" for t in leftover)
        log.warning(
            "pytest_sessionfinish: %d leftover worker thread(s): %s",
            len(leftover), names,
        )
        print(
            f"\nWARNING: leftover worker threads at session end: {names}",
            flush=True,
        )


@pytest.fixture(autouse=True)
def _never_start_real_wsjtx(monkeypatch):
    """No test may start (or raise) a real WSJT-X: sessions made by
    ``skim_session.get`` get a program finder that finds nothing."""
    try:
        from ws_skim.wsjtx import skim_session
    except Exception:
        yield
        return

    def _fail(*a, **k):
        raise AssertionError("a test tried to start a real program")

    def _get(app):
        s = getattr(app, "_skim_session", None)
        if s is None:
            s = skim_session.SkimSession(program_finder=lambda: None, popen=_fail, run=_fail,
                                         which=lambda n: None, running=lambda: False)
            app._skim_session = s
        return s

    monkeypatch.setattr(skim_session, "get", _get)
    yield


@pytest.fixture(autouse=True)
def _no_real_wsjtx_frequency_list(monkeypatch, tmp_path_factory):
    """WS Skim's home dial reads the Pref flags from WSJT-X for WS Skim's ini;
    a test must never read the developer's real one."""
    try:
        from ws_skim.sources import flex_pan
    except Exception:
        yield
        return
    nowhere = tmp_path_factory.getbasetemp() / "no-wsjtx-ini" / "WSJT-X - Skim.ini"
    monkeypatch.setattr(flex_pan, "pref_ini_path", lambda: nowhere)
    yield


@pytest.fixture(autouse=True)
def _isolate_skim_wsjtx_files(monkeypatch, tmp_path_factory):
    """WSJT-X for WS Skim's settings and setup record go to a temp folder, so no
    test can read or rewrite the developer's real ones."""
    try:
        from ws_skim.wsjtx import skim_wsjtx
    except Exception:
        yield
        return
    d = tmp_path_factory.mktemp("skim-wsjtx")
    real_ini = skim_wsjtx.ini_path
    monkeypatch.setattr(skim_wsjtx, "ini_path",
                        lambda rig=skim_wsjtx.RIG_NAME, home=None:
                        d / "config" / f"WSJT-X - {rig}.ini" if home is None else real_ini(rig, home))
    monkeypatch.setattr(skim_wsjtx, "record_path", lambda: d / "state" / skim_wsjtx.RECORD_FILE)
    # No nCAT / nDAX / WSJT-X processes unless a test lists them.
    monkeypatch.setattr(skim_wsjtx, "_proc_cmdlines", lambda *a, **k: iter(()))
    yield
