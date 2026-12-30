"""SDR Manager IQ slice source: discovery, SDRH frames, resampling, lifecycle."""
import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
import pytest

from ws_skim.sources import sdrmanager_source as sm

ROOT = Path(__file__).resolve().parents[1]


def _frame(iq, seq=0, fmt=0, centre=7.074e6, rate=48000.0, dropped=0, sid=1):
    iq = np.asarray(iq, dtype=np.complex64)
    head = sm.FRAME_HEADER.pack(b"SDRH", 1, fmt, sid, seq, len(iq), centre, rate, dropped)
    if fmt == 1:
        ints = np.empty(2 * len(iq), dtype="<i2")
        ints[0::2] = np.clip(np.round(iq.real * 32767), -32767, 32767)
        ints[1::2] = np.clip(np.round(iq.imag * 32767), -32767, 32767)
        return head + ints.tobytes()
    return head + iq.astype("<c8").tobytes()


# ── discovery ────────────────────────────────────────────────────────────

def _write_service(tmp_path, pid, url="http://127.0.0.1:18810"):
    d = tmp_path / "wa1hco" / "services"
    d.mkdir(parents=True)
    (d / "sdr-manager.json").write_text(json.dumps(
        {"service": "sdr-manager", "url": url, "port": 18810, "pid": pid}))
    return d / "sdr-manager.json"


def test_discovery_live_pid(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    _write_service(tmp_path, os.getpid())
    assert sm.discovery_path() == str(tmp_path / "wa1hco" / "services" / "sdr-manager.json")
    url, how = sm.discover_url()
    assert url == "http://127.0.0.1:18810"
    assert "service file" in how


def test_discovery_dead_pid_falls_back(tmp_path):
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    path = _write_service(tmp_path, proc.pid)
    url, how = sm.discover_url(str(path))
    assert url == sm.DEFAULT_URL == "http://127.0.0.1:8810"
    assert "stale" in how


def test_discovery_missing_file_falls_back(tmp_path):
    url, _ = sm.discover_url(str(tmp_path / "nope.json"))
    assert url == "http://127.0.0.1:8810"


def test_explicit_url_overrides_discovery(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    _write_service(tmp_path, os.getpid())
    src = sm.SDRManagerSource(url="127.0.0.1:9999")
    src._resolve_url()
    assert src.url == "http://127.0.0.1:9999"


# ── frames ───────────────────────────────────────────────────────────────

def test_header_is_40_bytes():
    assert sm.FRAME_HEADER.size == 40


def test_cf32_frame_decode():
    iq = (np.arange(8) + 1j * np.arange(8)[::-1]).astype(np.complex64) / 10
    raw = _frame(iq, seq=5, dropped=2)
    meta = sm.parse_frame_header(raw[:40])
    assert meta["seq"] == 5 and meta["dropped"] == 2 and meta["samples"] == 8
    assert meta["format"] == 0 and meta["center_hz"] == pytest.approx(7.074e6)
    out = sm.decode_payload(meta["format"], raw[40:])
    assert out.dtype == np.complex64
    np.testing.assert_allclose(out, iq)


def test_cs16_frame_decode():
    iq = np.array([0.5 + 0.25j, -1 + 0.9j, 0.1 - 0.3j], dtype=np.complex64)
    raw = _frame(iq, fmt=1)
    meta = sm.parse_frame_header(raw[:40])
    assert meta["format"] == 1
    assert sm.payload_bytes(1, 3) == 12
    np.testing.assert_allclose(sm.decode_payload(1, raw[40:]), iq, atol=1e-4)


def test_bad_magic_rejected():
    raw = bytearray(_frame(np.zeros(2, np.complex64)))
    raw[:4] = b"XXXX"
    with pytest.raises(sm.SDRManagerError):
        sm.parse_frame_header(bytes(raw[:40]))


# ── resampling ───────────────────────────────────────────────────────────

def _tone(rate, n, f=1000.0):
    t = np.arange(n) / rate
    return np.exp(2j * np.pi * f * t).astype(np.complex64)


def test_resample_47619_to_48000():
    rs = sm.SliceResampler(2_000_000 / 42, 48_000)
    assert rs.active
    out = []
    for k in range(20):
        x = _tone(rs.in_rate, 1000)
        x = np.exp(2j * np.pi * 1000.0 * (np.arange(1000) + 1000 * k) / rs.in_rate).astype(np.complex64)
        out.append(rs.process(x))
    y = np.concatenate(out)
    ratio = len(y) / 20000
    assert ratio == pytest.approx(48000 / rs.in_rate, rel=2e-3)
    mid = y[2000:-200]
    ph = np.unwrap(np.angle(mid))
    freq = np.median(np.diff(ph)) * 48000 / (2 * np.pi)
    assert freq == pytest.approx(1000.0, abs=2.0)
    assert np.median(np.abs(mid)) == pytest.approx(1.0, abs=0.05)


def test_resample_passthrough_when_exact():
    rs = sm.SliceResampler(48000.4, 48000)
    assert not rs.active
    x = _tone(48000, 100)
    np.testing.assert_array_equal(rs.process(x), x)


def test_resample_down_from_higher_rate():
    rs = sm.SliceResampler(50000.0, 48000)
    assert rs.active
    y = np.concatenate([rs.process(_tone(50000, 500)) for _ in range(10)])
    assert len(y) / 5000 == pytest.approx(48000 / 50000, rel=5e-3)


# ── mock SDR Manager ─────────────────────────────────────────────────────

class _Mock:
    def __init__(self):
        self.subscribes = []
        self.deletes = []
        self.refuse = 0
        self.mode = "stream"        # stream | eof | stall
        self.rate = 2_000_000 / 42
        self.next_id = 1
        self.streams = 0
        mock = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _json(self, obj, code=200):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                mock.subscribes.append(body)
                if mock.refuse:
                    return self._json({"error": "does not fit inside the usable span"}, mock.refuse)
                sid = mock.next_id
                mock.next_id += 1
                self._json({"slice_id": sid, "rate_hz": mock.rate,
                            "center_hz": body["center_hz"], "channel": body.get("channel", 0)})

            def do_DELETE(self):
                mock.deletes.append(int(self.path.rsplit("/", 1)[-1]))
                self._json({"removed": True})

            def do_GET(self):
                sid = int(self.path.split("?")[0].rsplit("/", 1)[-1])
                mock.streams += 1
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                if mock.mode == "eof":
                    return
                seq = 0
                try:
                    while True:
                        if mock.mode == "stall":
                            time.sleep(0.1)
                            continue
                        iq = _tone(mock.rate, 480)
                        self.wfile.write(_frame(iq, seq=seq, centre=7.074e6, rate=mock.rate, sid=sid))
                        self.wfile.flush()
                        seq += 1
                        time.sleep(0.01)
                except OSError:
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def mock():
    m = _Mock()
    yield m
    m.close()


def _wait(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def _drain(src):
    pk = []
    while not src.sample_queue.empty():
        pk.append(src.sample_queue.get_nowait())
    return pk


def test_subscribe_stream_retune_stop(mock):
    src = sm.SDRManagerSource(calling_freq_mhz=7.074, target_rate=48_000, url=mock.url, channel=1)
    src.start()
    assert _wait(lambda: src.samples_out > 2000)
    body = mock.subscribes[0]
    assert body["client"] == "WS-Skim" and body["name"] == "WS-Skim"
    assert body["center_hz"] == pytest.approx(7.074e6)
    assert body["rate_hz"] == 48000 and body["channel"] == 1
    assert body["bandwidth_hz"] > 0
    pk = _drain(src)
    assert pk and all(p.rate == 48000 for p in pk)
    assert pk[0].samples.dtype == np.complex64 and pk[0].samples.shape[1] == 1
    assert pk[0].timestamp_int > 1_700_000_000
    assert src.status == "streaming"
    assert src.slice_rate_hz == pytest.approx(mock.rate)

    src.retune(14.074)
    assert _wait(lambda: len(mock.subscribes) == 2)
    assert mock.deletes == [1]
    assert mock.subscribes[1]["center_hz"] == pytest.approx(14.074e6)
    assert _wait(lambda: src.slice_id == 2 and src.status == "streaming")

    src.stop()
    assert mock.deletes == [1, 2]
    assert src.status == "idle"
    assert not src._thread


def test_stop_on_eof_and_no_restart(mock):
    mock.mode = "eof"
    src = sm.SDRManagerSource(url=mock.url)
    src.start()
    assert _wait(lambda: src.ended)
    assert src.status == "ended"
    assert _wait(lambda: mock.deletes == [1])
    time.sleep(0.3)
    src.start()                      # runtime calls start again: must not resubscribe
    assert len(mock.subscribes) == 1
    src.stop()


def test_stop_on_stall(mock):
    mock.mode = "stall"
    src = sm.SDRManagerSource(url=mock.url, stall_timeout_s=0.8)
    src.start()
    assert _wait(lambda: src.ended, timeout=5)
    assert "several seconds" in src.status_text
    assert mock.deletes == [1]
    src.stop()


def test_refused_409_stops(mock):
    mock.refuse = 409
    src = sm.SDRManagerSource(url=mock.url)
    src.start()
    assert _wait(lambda: src.ended)
    assert src.status == "refused"
    time.sleep(0.2)
    assert len(mock.subscribes) == 1
    src.stop()


def test_unreachable_stops():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    src = sm.SDRManagerSource(url=f"http://127.0.0.1:{port}")
    src.start()
    assert _wait(lambda: src.ended)
    assert src.status == "unreachable"
    src.stop()


# ── manifest ─────────────────────────────────────────────────────────────

def _validate_like_skimmer_mgr(m):
    """Validate the profile manifest read by Skimmer Manager."""
    assert isinstance(m, dict)
    assert str(m.get("id") or "").strip()
    cmd = m.get("command")
    assert isinstance(cmd, list) and cmd and all(isinstance(c, str) for c in cmd)
    profiles = m.get("profiles")
    assert isinstance(profiles, list) and profiles
    ids = set()
    for p in profiles:
        assert isinstance(p, dict)
        pid = p.get("id")
        assert isinstance(pid, str) and pid and pid not in ids
        ids.add(pid)
        assert isinstance(p.get("label"), str) and p["label"]
        assert isinstance(p.get("band"), str) and p["band"]
        assert p["modes"] and set(p["modes"]) <= {"FT8", "FT4", "MSK144"}
        lo, hi = p["f_lo_hz"], p["f_hi_hz"]
        assert type(lo) is int and type(hi) is int and 0 < lo < hi
        assert p["transport"] == "slice"
        assert p["rate_hz"] in (48000, 96000)
        assert hi - lo <= p["rate_hz"]
        assert isinstance(p["dc_sensitive"], bool)
    return {p["band"] for p in profiles}


def test_manifest_template_schema():
    import re
    from ws_skim.needed.bands import band_label
    m = json.loads((ROOT / "docs" / "skimmers.d" / "ws-skim.json.template").read_text())
    ids = _validate_like_skimmer_mgr(m)
    assert m["id"] == "ws-skim"
    assert len(m["profiles"]) == 17
    assert len(ids) == 12
    assert {"40m", "20m", "6m", "2m"} <= ids
    known = {"sdr_url", "channel", "band", "center_hz", "rate_hz", "bandwidth_hz", "skimmer_id"}
    used = {p for part in m["command"] for p in re.findall(r"\{([a-z_]+)\}", part)}
    assert used <= known
    for flag in ("--sdr-url", "--channel", "--band", "--center-hz", "--rate-hz", "--bandwidth-hz"):
        assert flag in m["command"]
    for p in m["profiles"]:
        assert band_label(p["f_lo_hz"]) == p["band"]
        assert band_label(p["f_hi_hz"]) == p["band"]


def test_launch_flags_parse():
    out = subprocess.run(
        [sys.executable, str(ROOT / "ws_skim.py"), "--help"],
        capture_output=True, text=True, timeout=60,
        env=dict(os.environ, QT_QPA_PLATFORM="offscreen"))
    for flag in ("--sdr-url", "--channel", "--band", "--center-hz", "--rate-hz", "--bandwidth-hz"):
        assert flag in out.stdout

# ── main window startup against a local SDR Manager ──────────────────────

class _LaunchServer:
    def __init__(self):
        self.subscribes = []
        self.status_requests = 0
        self.refuse = False
        self.status = {"running": True, "sample_rate_hz": 250000,
                       "config": {"center_hz": [7070000, 14074000], "sample_rate_hz": 250000}}
        self.done = threading.Event()
        srv = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, obj, code=200):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/api/status":
                    srv.status_requests += 1
                    if srv.status is None:
                        return self.reply({"error": "unavailable"}, 503)
                    return self.reply(srv.status)
                if self.path.startswith("/api/sdr/v1/stream/"):
                    sid = int(self.path.split("?")[0].rsplit("/", 1)[-1])
                    sub = srv.subscribes[sid - 1]
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.close_connection = True
                    seq = 0
                    try:
                        while not srv.done.is_set():
                            rate = sub["rate_hz"]
                            iq = np.zeros(480, dtype=np.complex64)
                            self.wfile.write(_frame(iq, seq=seq, centre=sub["center_hz"],
                                                    rate=rate, sid=sid))
                            self.wfile.flush()
                            seq += 1
                            time.sleep(0.02)
                    except OSError:
                        pass
                    return
                self.reply({"error": "not found"}, 404)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                srv.subscribes.append(body)
                if srv.refuse:
                    return self.reply({"error": "10.1120-10.1600 MHz does not fit inside the usable span of the running radio"}, 409)
                self.reply({"slice_id": len(srv.subscribes), "rate_hz": body["rate_hz"],
                            "center_hz": body["center_hz"], "channel": body.get("channel", 0)})

            def do_DELETE(self):
                self.reply({"removed": True})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.done.set()
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def launch_server():
    s = _LaunchServer()
    yield s
    s.close()


_LAUNCH_GUI = r'''
import json, os, sys, time, traceback
root, opts_path, out_path = sys.argv[1:4]
sys.path.insert(0, root)
opts = json.load(open(opts_path))
errors = []
def hook(tp, value, tb):
    errors.append("".join(traceback.format_exception(tp, value, tb)))
sys.excepthook = hook

import importlib.util
entry_spec = importlib.util.spec_from_file_location("ws_skim_entry", os.path.join(root, "ws_skim.py"))
ws_skim = importlib.util.module_from_spec(entry_spec)
entry_spec.loader.exec_module(ws_skim)
from PyQt5 import QtWidgets
from ws_skim.gui import visualizer, ft8_window, status_panel
from ws_skim.decode import ft8_engine, msk_alongside
from ws_skim.sources.control import sdrmanager as control

S = visualizer._SETTINGS
defaults = {
    "decode_modes": "FT8,FT4,MSK144",
    "source_mode": opts.get("saved_source", "sdrmanager"),
    "rx_sdrmanager_band_FT8": 10.136,
    "rx_sdrmanager_band_FT4": 10.140,
    "dial_freq_mhz_FT8": 10.136,
    "dial_freq_mhz_FT4": 10.140,
    "calling_freq_mhz": 144.150,
}
defaults.update(opts.get("settings", {}))
for k, v in defaults.items():
    S.setValue(k, v)
S.sync()

from ws_skim import single_instance
class Guard:
    is_primary = True
    failed = False
    guard = None
single_instance.claim_or_handoff = lambda **kw: Guard()

Real = visualizer.WSSkimVisualizer
def finish(out):
    out["errors"] = errors
    with open(out_path, "w") as f:
        json.dump(out, f)
    os._exit(0)

class Window(Real):
    pass

# The entry point imports the visualizer by name; replace it before main().
from PyQt5 import QtCore
holder = {}
def make_window(*a, **kw):
    w = Real(*a, **kw)
    holder["w"] = w
    QtCore.QTimer.singleShot(0, run_checks)
    return w
ws_skim.WSSkimVisualizer = make_window
ws_skim._configure_logging = lambda level: None

def run_checks():
    w = holder["w"]
    app = QtWidgets.QApplication.instance()
    out = {}
    def spin(seconds=0.2):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.01)
    def snapshot():
        sp = status_panel
        sp.update_status_panel(w)
        sc = getattr(w, "sdrmanager_client", None)
        dials = {}
        for m in ("FT8", "FT4"):
            dials[m] = ft8_engine.pick_dial_mhz(
                m, float(w.center_freq_mhz), float(w.sample_rate),
                ft8_engine._dial_setting_for(w, m))
        return {
            "source": w.source_mode,
            "mode": w.mode,
            "calling": w.calling_freq_mhz,
            "center": w.center_freq_mhz,
            "source_center": getattr(sc, "center_freq_mhz", None),
            "band": w._band_readonly.text(),
            "combo_hidden": w._band_combo.isHidden(),
            "status": getattr(sc, "status", None),
            "banner": w._status_banner.text(),
            "banner_level": w._status_banner.property("bannerLevel"),
            "iq": w._status_widgets["iq"][2].text(),
            "dials": dials,
        }
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            spin(0.05)
            sc = getattr(w, "sdrmanager_client", None)
            if sc is not None and (sc.ended or sc.status == "streaming"):
                break
        spin(0.3)
        out["start"] = snapshot()
        toggled = []
        for m in opts.get("toggle", []):
            ft8_window.apply_mode(w, m)
            if m != "MSK144":
                ft8_window.apply_msk144_alongside(w, True)
            spin(0.3)
            control._reconcile_sdrmanager_rate(w)
            toggled.append(snapshot())
        out["toggled"] = toggled
        out["saved_ft8"] = float(S.value("rx_sdrmanager_band_FT8"))
        status_panel.sync_band_controls(w, "wav")
        out["wav_editable"] = not w._band_combo.isHidden() and w._band_combo.isEnabled()
        status_panel.sync_band_controls(w)
        finish(out)
    except BaseException:
        errors.append(traceback.format_exc())
        finish(out)

sys.argv = ["ws_skim.py"] + opts.get("args", [])
try:
    ws_skim.main()
except BaseException:
    errors.append(traceback.format_exc())
    finish({})
'''


def _run_launch_gui(tmp_path, server, *, args=None, settings=None, toggle=None,
                    saved_source="sdrmanager"):
    pytest.importorskip("PyQt5")
    state = tmp_path / "state"
    if server is not None:
        d = state / "wa1hco" / "services"
        d.mkdir(parents=True, exist_ok=True)
        (d / "sdr-manager.json").write_text(json.dumps(
            {"service": "sdr-manager", "url": server.url, "pid": os.getpid()}))
    script = tmp_path / "launch_gui.py"
    script.write_text(_LAUNCH_GUI)
    opts = tmp_path / "opts.json"
    opts.write_text(json.dumps({"args": args or [], "settings": settings or {},
                                "toggle": toggle or [], "saved_source": saved_source}))
    out = tmp_path / "result.json"
    env = dict(os.environ, HOME=str(tmp_path), XDG_CONFIG_HOME=str(tmp_path / ".config"),
               XDG_STATE_HOME=str(state), XDG_DATA_HOME=str(tmp_path / "data"),
               XDG_CACHE_HOME=str(tmp_path / "cache"), APPDATA=str(tmp_path / "AppData"),
               QT_QPA_PLATFORM="offscreen")
    p = subprocess.run([sys.executable, str(script), str(ROOT), str(opts), str(out)],
                       env=env, cwd=str(tmp_path), capture_output=True, text=True, timeout=120)
    assert out.exists(), p.stdout[-3000:] + p.stderr[-4000:]
    result = json.loads(out.read_text())
    assert not result["errors"], "\n".join(result["errors"])
    return result


def _managed_args(server, band="40m", center=7074000, bandwidth=48000, rate=96000, channel=1):
    return ["--sdr-url", server.url, "--channel", str(channel), "--band", band,
            "--center-hz", str(center), "--bandwidth-hz", str(bandwidth),
            "--rate-hz", str(rate)]


def test_managed_launch_subscribes_only_to_assigned_frequency(tmp_path, launch_server):
    s = launch_server
    # The saved receiver settings and saved source must not win over the launch.
    r = _run_launch_gui(tmp_path, s, args=_managed_args(s), saved_source="wav",
                        settings={"sdrmanager_url": "http://127.0.0.1:9",
                                  "sdrmanager_channel": 0},
                        toggle=["FT4", "FT8"])
    assert len(s.subscribes) == 1
    sub = s.subscribes[0]
    assert sub["center_hz"] == 7074000
    assert sub["bandwidth_hz"] == 48000
    assert sub["rate_hz"] == 96000
    assert sub["channel"] == 1
    assert r["start"]["band"] == "40 m"
    assert r["start"]["center"] == pytest.approx(7.074)
    assert r["saved_ft8"] == pytest.approx(10.136)
    assert s.status_requests == 0


@pytest.mark.parametrize("band,center,bandwidth,rate,toggles,ft8", [
    ("40m", 7073000, 54000, 96000, ["FT4", "FT8"], 7.074),
    ("6m", 50280000, 84000, 96000, ["MSK144", "FT4", "FT8"], 50.313),
    ("2m", 144153000, 50000, 96000, ["MSK144", "FT8"], 144.174),
])
def test_profile_center_stays_fixed_across_mode_changes(
        tmp_path, launch_server, band, center, bandwidth, rate, toggles, ft8):
    s = launch_server
    r = _run_launch_gui(tmp_path, s,
                        args=_managed_args(s, band, center, bandwidth, rate, channel=0),
                        toggle=toggles)
    assert len(s.subscribes) == 1
    assert s.subscribes[0]["center_hz"] == center
    assert s.subscribes[0]["bandwidth_hz"] == bandwidth
    for snap in [r["start"], *r["toggled"]]:
        assert snap["center"] == pytest.approx(center / 1e6)
        assert snap["source_center"] == pytest.approx(center / 1e6)
        if snap["mode"] != "MSK144":
            assert snap["dials"]["FT8"] == pytest.approx(ft8)
    assert r["toggled"][-1]["calling"] == pytest.approx(ft8)
    for m, snap in zip(toggles, r["toggled"]):
        if m == "MSK144":
            assert snap["calling"] == pytest.approx({"6m": 50.260, "2m": 144.150}[band])


def test_managed_launch_with_band_only(tmp_path, launch_server):
    s = launch_server
    r = _run_launch_gui(tmp_path, s, args=[
        "--sdr-url", s.url, "--channel", "0", "--band", "20m",
        "--rate-hz", "96000", "--bandwidth-hz", "48000"], toggle=["FT4"])
    assert len(s.subscribes) == 1
    assert s.subscribes[0]["center_hz"] == pytest.approx(14074000)
    assert r["start"]["band"] == "20 m"


def test_refused_slice_reason_is_shown_in_main_banner(tmp_path, launch_server):
    s = launch_server
    s.refuse = True
    r = _run_launch_gui(tmp_path, s, args=_managed_args(s))
    assert len(s.subscribes) == 1
    start = r["start"]
    assert start["status"] == "refused"
    assert start["banner_level"] == "err"
    assert "does not fit inside the usable span of the running radio" in start["banner"]
    assert "no IQ data" not in start["banner"]
    assert start["iq"] == start["banner"]


@pytest.mark.parametrize("channel,band,dial", [
    (0, "40 m", 7.074),
    (1, "20 m", 14.074),
])
def test_standalone_follows_sdr_manager_status(tmp_path, launch_server, channel, band, dial):
    s = launch_server
    r = _run_launch_gui(tmp_path, s, settings={"sdrmanager_channel": channel})
    assert s.status_requests >= 1
    assert r["start"]["band"] == band
    assert r["start"]["calling"] == pytest.approx(dial)
    assert r["start"]["combo_hidden"]
    assert r["wav_editable"]
    assert s.subscribes[0]["center_hz"] == pytest.approx(dial * 1e6)
    assert all(sub["center_hz"] == pytest.approx(dial * 1e6) for sub in s.subscribes)
    assert s.subscribes[0]["channel"] == channel


@pytest.mark.parametrize("status", [
    {"running": False, "config": {"center_hz": [7074000]}},
    {"running": True, "config": {}},
    None,
])
def test_standalone_keeps_saved_band_without_radio_center(tmp_path, launch_server, status):
    s = launch_server
    s.status = status
    r = _run_launch_gui(tmp_path, s)
    assert r["start"]["band"] == "30 m"
    assert s.subscribes[0]["center_hz"] == pytest.approx(10136000)


@pytest.mark.parametrize("status,text", [
    ("refused", "SDR Manager refused the slice: outside the usable span"),
    ("unreachable", "SDR Manager is not reachable at http://127.0.0.1:8810: [Errno 111] Connection refused"),
    ("ended", "No IQ from SDR Manager for several seconds."),
    ("error", "SDR Manager sent bad data: short SDRH header"),
])
def test_banner_shows_source_error_immediately(status, text):
    pytest.importorskip("PyQt5")
    from types import SimpleNamespace
    from ws_skim.gui import status_panel as sp
    sc = SimpleNamespace(ended=True, status=status, status_text=text)
    eng = SimpleNamespace(source_mode="sdrmanager", calling_freq_mhz=7.074,
                          sdrmanager_client=sc, _available_update_tag="v9")
    for iq, level in [("starting… (96 kS/s expected)", sp.WARN),
                      ("no data for 4 s", sp.ERR)]:
        banner, lvl, tip = sp.banner_state(eng, iq_txt=iq, iq_level=level)
        assert (banner, lvl) == (text, "err")
        assert tip == text
    # A new connection clears the old error; WAV playback does not show it.
    eng.sdrmanager_client = SimpleNamespace(ended=False, status="streaming", status_text="Streaming")
    eng._available_update_tag = ""
    assert sp.banner_state(eng, iq_txt="96 kS/s", iq_level=sp.OK)[1] == "ok"
    eng.sdrmanager_client = sc
    eng.source_mode = "wav"
    assert sp.banner_state(eng, iq_txt="48 kS/s", iq_level=sp.OK)[0] != text
