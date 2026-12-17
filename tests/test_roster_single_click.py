"""One click on a roster row works that station, like WS Hub.

The page is driven in a headless Chrome or Chromium when one is installed
(and Node 22 or newer, for its built-in WebSocket); otherwise only the
source checks run.  A fake roster server and a fake click-to-work only.
"""
from __future__ import annotations

import json
import shutil
import socket
import subprocess
import time
from pathlib import Path

import pytest

from ws_skim.roster.model import RosterSession
from ws_skim.roster.server import STATIC, RosterServer

DRIVER = Path(__file__).with_name("roster_click_browser.mjs")
ROWS = [
    {"id": "K1ABC|FN42", "call": "K1ABC", "grid": "FN42", "mode": "FT8", "band": "6m",
     "freq_hz": 50_313_000, "is_needed": True},
    {"id": "W2XYZ|FN20", "call": "W2XYZ", "grid": "FN20", "mode": "FT4", "band": "6m",
     "freq_hz": 50_318_000, "is_needed": True},
]


def test_roster_page_works_a_station_on_one_press():
    js = (STATIC / "roster.js").read_text(encoding="utf-8")
    assert '$("ros-body").addEventListener("mousedown"' in js
    assert '$("ros-body").addEventListener("dblclick"' not in js
    assert '"Click to work " + c.call + "."' in js
    assert "Double-click to work" not in js
    assert "Double-click to work" not in (STATIC / "roster.html").read_text(encoding="utf-8")
    # a habitual double-click on the same station is ignored for 600 ms
    assert "lastWork.id === id && now - lastWork.t < 600" in js


def _chrome() -> str | None:
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
                 "chrome", "msedge"):
        exe = shutil.which(name)
        if exe:
            return exe
    return None


def _node_ok() -> bool:
    node = shutil.which("node")
    if not node:
        return False
    try:
        v = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=10).stdout
        return int(v.strip().lstrip("v").split(".")[0]) >= 22
    except Exception:
        return False


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def roster():
    works: list[str] = []
    sess = RosterSession(my_call="N1ABC", my_grid="FN42", log_path="", ttl=300)
    srv = RosterServer(sess, port=0,
                       work=lambda b: (works.append(b["call"]), {"ok": True, "message": "ok"})[1],
                       work_state=lambda: {"text": "WSJT-X ready", "warning": ""})
    orig = srv.snapshot

    def snap():
        s = orig()
        s.setdefault("roster", {})["candidates"] = [dict(r) for r in ROWS]
        return s

    srv.snapshot = snap
    srv.start()
    time.sleep(0.05)
    try:
        yield srv, works
    finally:
        srv.stop()


def test_single_click_in_a_browser_works_once(roster):
    chrome = _chrome()
    if not chrome or not _node_ok():
        pytest.skip("needs Chrome/Chromium and Node 22+")
    srv, works = roster
    proc = subprocess.run(["node", str(DRIVER), chrome, srv.url, str(_free_port())],
                          capture_output=True, text=True, timeout=90)
    line = [ln for ln in proc.stdout.splitlines() if ln.startswith("{")]
    assert line, proc.stdout + proc.stderr
    out = json.loads(line[-1])
    assert "error" not in out, out
    assert out["rows"] == 2, out
    assert dict(out["titles"]) == {"K1ABC|FN42": "Click to work K1ABC.",
                                   "W2XYZ|FN20": "Click to work W2XYZ."}
    assert "Double-click" not in out["pageText"]
    # one press works A; the quick second press (a double-click out of habit)
    # is ignored; after 600 ms A can be worked again; B right after A works;
    # Ctrl-click, right-click and a button inside the row do nothing; a redraw
    # between press and release does not lose the click.
    assert works == ["K1ABC", "K1ABC", "W2XYZ", "K1ABC"], (works, out["steps"])
