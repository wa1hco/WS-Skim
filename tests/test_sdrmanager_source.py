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
    """The checks in SDR Manager's skimmer_mgr.validate_manifest."""
    assert isinstance(m, dict)
    assert str(m.get("id") or "").strip()
    cmd = m.get("command")
    assert isinstance(cmd, list) and cmd and all(isinstance(c, str) for c in cmd)
    bands = m.get("bands")
    assert isinstance(bands, list) and bands
    ids = set()
    for b in bands:
        assert isinstance(b, dict) and b.get("id")
        assert float(b["center_hz"]) > 0
        assert float(b.get("bandwidth_hz", 50000)) > 0
        assert float(b.get("rate_hz", 1)) > 0
        ids.add(b["id"])
    return ids


def test_manifest_template_schema():
    import re
    m = json.loads((ROOT / "docs" / "skimmers.d" / "ws-skim.json.template").read_text())
    ids = _validate_like_skimmer_mgr(m)
    assert m["id"] == "ws-skim"
    assert {"40m", "20m", "6m", "2m"} <= ids
    known = {"sdr_url", "channel", "band", "center_hz", "rate_hz", "bandwidth_hz", "skimmer_id"}
    used = {p for part in m["command"] for p in re.findall(r"\{([a-z_]+)\}", part)}
    assert used <= known
    assert "--sdr-url" in m["command"]
    for b in m["bands"]:
        assert b["rate_hz"] in (48000, 96000)


def test_launch_flags_parse():
    out = subprocess.run(
        [sys.executable, str(ROOT / "ws_skim.py"), "--help"],
        capture_output=True, text=True, timeout=60,
        env=dict(os.environ, QT_QPA_PLATFORM="offscreen"))
    for flag in ("--sdr-url", "--channel", "--band", "--center-hz", "--rate-hz", "--bandwidth-hz"):
        assert flag in out.stdout
