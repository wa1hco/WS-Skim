# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""IQ from SDR Manager's decimated slice API (HTTP, ``SDRH`` frames).

SDR Manager owns the radio and shares it with every skimmer on the PC.
WS Skim asks it for one slice (centre, bandwidth, rate, channel) and reads
the slice stream.  Same ``sample_queue`` / ``start()`` / ``stop()`` /
``retune()`` shape as the other sources, so ``run_radio_source`` drives it.

Discovery: SDR Manager writes ``$XDG_STATE_HOME/wa1hco/services/sdr-manager.json``
(default ``~/.local/state/...``) with its URL and PID.  The file is trusted
only while that PID is alive; otherwise ``http://127.0.0.1:8810`` is used.

Unplug rule: when the stream ends, stalls for several seconds, or SDR
Manager refuses the slice, the source stops and says why.  It never loops
trying to take the radio back; the operator picks the receiver again.
"""
from __future__ import annotations

import http.client
import json
import logging
import os
import queue
import struct
import threading
import time
from fractions import Fraction
from typing import Optional
from urllib.parse import urlsplit

import numpy as np

log = logging.getLogger(__name__)

DEFAULT_URL = "http://127.0.0.1:8810"
API = "/api/sdr/v1"
CLIENT_NAME = "WS-Skim"

#: 40-byte little-endian slice frame header:
#: magic, version, format, slice id, sequence, samples, centre, rate, dropped.
FRAME_HEADER = struct.Struct("<4sHHIIIddI")
FRAME_MAGIC = b"SDRH"
FMT_CF32 = 0
FMT_CS16 = 1

#: No frame for this long after streaming began = the radio or SDR Manager is gone.
STALL_TIMEOUT_S = 5.0
#: Give up waiting for the first frame after this long.
FIRST_FRAME_TIMEOUT_S = 15.0

_MAX_SAMPLES = 1 << 22


class SDRManagerError(RuntimeError):
    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


class _Stall(Exception):
    pass


class _Packet:
    __slots__ = ("samples", "timestamp_int", "timestamp_frac", "rate")

    def __init__(self, samples, timestamp_int, timestamp_frac, rate=None):
        self.samples = samples
        self.timestamp_int = timestamp_int
        self.timestamp_frac = timestamp_frac
        self.rate = rate


# ── discovery ────────────────────────────────────────────────────────────

def discovery_path() -> str:
    state = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(state, "wa1hco", "services", "sdr-manager.json")


def pid_alive(pid) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            h = k32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return False
            try:
                code = ctypes.c_ulong()
                if k32.GetExitCodeProcess(h, ctypes.byref(code)):
                    return code.value == 259          # STILL_ACTIVE
                return True
            finally:
                k32.CloseHandle(h)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def discover_url(path: Optional[str] = None) -> tuple[str, str]:
    """``(url, how)``: SDR Manager's URL from its service file when that
    process is alive, else the default.  ``how`` is plain text for the UI."""
    path = path or discovery_path()
    try:
        with open(path, encoding="utf-8") as f:
            info = json.load(f)
    except (OSError, ValueError):
        return DEFAULT_URL, "default address (no SDR Manager service file)"
    if not isinstance(info, dict):
        return DEFAULT_URL, "default address (unreadable SDR Manager service file)"
    if not pid_alive(info.get("pid")):
        return DEFAULT_URL, "default address (SDR Manager service file is stale)"
    url = str(info.get("url") or "").strip()
    if not url and info.get("port"):
        url = "http://127.0.0.1:%s" % info.get("port")
    if not url:
        return DEFAULT_URL, "default address (service file has no URL)"
    return url.rstrip("/"), "found through SDR Manager's service file"


def normalize_url(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if url and "://" not in url:
        url = "http://" + url
    return url


# ── frames ───────────────────────────────────────────────────────────────

def parse_frame_header(head: bytes) -> dict:
    """Decode one 40-byte ``SDRH`` header."""
    if len(head) != FRAME_HEADER.size:
        raise SDRManagerError("short SDRH header")
    magic, version, fmt, slice_id, seq, n, centre, rate, dropped = FRAME_HEADER.unpack(head)
    if magic != FRAME_MAGIC:
        raise SDRManagerError("bad frame header (not SDRH)")
    if n > _MAX_SAMPLES:
        raise SDRManagerError("frame too large")
    return {"version": version, "format": fmt, "slice_id": slice_id, "seq": seq,
            "samples": n, "center_hz": centre, "rate_hz": rate, "dropped": dropped}


def decode_payload(fmt: int, raw: bytes) -> np.ndarray:
    if fmt == FMT_CS16:
        ints = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32767.0
        return (ints[0::2] + 1j * ints[1::2]).astype(np.complex64)
    return np.frombuffer(raw, dtype="<c8").astype(np.complex64)


def payload_bytes(fmt: int, n: int) -> int:
    return n * (4 if fmt == FMT_CS16 else 8)


class SliceResampler:
    """Bring a slice delivered at ``in_rate`` to exactly ``out_rate``.

    Pass-through when the two are within 1 Hz.  Otherwise a stateful
    polyphase resampler (:mod:`ws_skim.sources.resampler`), so block edges are
    seamless.
    """

    def __init__(self, in_rate: float, out_rate: int) -> None:
        from .resampler import PolyphaseResampler, _kaiser_lowpass
        self.in_rate = float(in_rate)
        self.out_rate = int(out_rate)
        self.active = abs(self.in_rate - self.out_rate) > 1.0
        self.up = self.down = 1
        self._rs = None
        if not self.active:
            return
        fr = Fraction(self.out_rate / self.in_rate).limit_denominator(2000)
        self.up, self.down = fr.numerator, fr.denominator
        fs_up = self.in_rate * self.up
        top = min(self.in_rate, float(self.out_rate)) / 2.0
        f_pass = 0.90 * top
        f_stop = max(min(self.in_rate, float(self.out_rate)) - top * 0.95, f_pass * 1.02)
        taps = _kaiser_lowpass(fs_up, f_pass, f_stop, 75.0)
        self._rs = PolyphaseResampler(self.up, self.down, taps)

    def describe(self) -> str:
        if not self.active:
            return "none (exact rate)"
        return f"{self.in_rate:.0f} → {self.out_rate} Hz (×{self.up}/{self.down})"

    def process(self, x: np.ndarray) -> np.ndarray:
        if self._rs is None:
            return np.asarray(x, dtype=np.complex64).reshape(-1)
        return self._rs.process(x)


# ── HTTP helpers ─────────────────────────────────────────────────────────

def _split(url: str) -> tuple[str, int]:
    u = urlsplit(normalize_url(url))
    return u.hostname or "127.0.0.1", int(u.port or 80)


def _request(url: str, method: str, path: str, body: Optional[dict] = None,
             timeout: float = 5.0) -> dict:
    host, port = _split(url)
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if data else {}
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        payload = resp.read()
    except (OSError, http.client.HTTPException) as exc:
        raise SDRManagerError(f"SDR Manager is not reachable at {url}: {exc}")
    finally:
        conn.close()
    try:
        obj = json.loads(payload.decode("utf-8")) if payload else {}
    except ValueError:
        obj = {}
    if resp.status >= 400:
        detail = (obj.get("error") or obj.get("reason") or obj.get("message")) if isinstance(obj, dict) else None
        if not detail and not obj and payload:
            text = payload.decode("utf-8", errors="replace").strip()
            if text and len(text) <= 500 and not text.startswith("<"):
                detail = text
        msg = str(detail or f"HTTP {resp.status}")
        raise SDRManagerError(msg, resp.status)
    return obj if isinstance(obj, dict) else {}


def _read_some(resp, n: int) -> bytes:
    """Read up to ``n`` bytes, turning socket timeouts into ``_Stall``."""
    try:
        return resp.read1(n) if hasattr(resp, "read1") else resp.read(n)
    except TimeoutError:
        raise _Stall()
    except OSError as exc:
        if "timed out" in str(exc).lower():
            raise _Stall()
        raise


# ── source ───────────────────────────────────────────────────────────────

class SDRManagerSource:
    """One IQ slice from SDR Manager, delivered at exactly ``target_rate``."""

    def __init__(self, calling_freq_mhz: float = 14.074, target_rate: int = 48_000,
                 url: str = "", channel: Optional[int] = 0,
                 bandwidth_hz: Optional[float] = None,
                 stall_timeout_s: float = STALL_TIMEOUT_S,
                 fixed_center: bool = False):
        self.fixed_center = bool(fixed_center)
        self.calling_freq_mhz = float(calling_freq_mhz)
        self.center_freq_mhz = self.calling_freq_mhz
        self.center_freq_mhz_actual = self.calling_freq_mhz
        self._output_center_mhz: Optional[float] = None
        self.target_rate = int(target_rate)
        self.url_setting = normalize_url(url)
        self.channel = None if channel is None else int(channel)
        self.bandwidth_hz = float(bandwidth_hz) if bandwidth_hz else None
        self.stall_timeout_s = float(stall_timeout_s)

        self.sample_queue: "queue.Queue[_Packet]" = queue.Queue(maxsize=4000)
        self.status = "idle"
        self.status_text = "Not started"
        self.url = ""
        self.discovery = ""
        self.slice_id: Optional[int] = None
        self.slice_channel: Optional[int] = None
        self.slice_center_hz: Optional[float] = None
        self.slice_rate_hz: Optional[float] = None
        self.dropped = 0
        self.frames = 0
        self.samples_out = 0
        self.queue_drops = 0
        self.seq_gaps = 0
        self.resample_desc = "—"
        self.ended = False            # stopped by EOF / stall / refusal

        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._retune_pending = False
        self._stream_conn: Optional[http.client.HTTPConnection] = None
        self._resampler: Optional[SliceResampler] = None
        self._t_anchor = 0.0
        self._out_since_anchor = 0
        self._last_seq: Optional[int] = None

    # ── public API ────────────────────────────────────────────────────
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        if self.ended:
            return                    # never restart by itself after an end
        self._stop.clear()
        self._set_status("connecting", "Connecting to SDR Manager…")
        self._thread = threading.Thread(target=self._run, name="sdrmanager-slice", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        self._stop.set()
        conn = self._stream_conn
        if conn is not None:
            try:
                if conn.sock is not None:
                    import socket
                    conn.sock.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass
        t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout)
        self._thread = None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        self._release_slice()
        if not self.ended:
            self._set_status("idle", "Stopped")

    def retune(self, calling_freq_mhz: float) -> None:
        if self.fixed_center:
            return                    # Skimmer Manager assigned this slice
        with self._lock:
            f = float(calling_freq_mhz)
            if abs(f - self.calling_freq_mhz) < 1e-9 and self._output_center_mhz is None:
                return
            self.calling_freq_mhz = f
            self._output_center_mhz = None
            self.center_freq_mhz = f
            self.center_freq_mhz_actual = f
            self._retune_pending = True

    def set_center(self, center_mhz: float) -> None:
        """Centre the slice somewhere other than the calling frequency
        (MSK144 alongside FT8/FT4)."""
        if self.fixed_center:
            return
        with self._lock:
            c = float(center_mhz)
            cur = self._output_center_mhz if self._output_center_mhz is not None else self.calling_freq_mhz
            if abs(cur - c) < 1e-9:
                return
            self._output_center_mhz = c
            self.center_freq_mhz = c
            self.center_freq_mhz_actual = c
            self._retune_pending = True

    def set_target_rate(self, rate: int) -> None:
        rate = int(rate)
        with self._lock:
            if rate != self.target_rate:
                self.target_rate = rate
                self._retune_pending = True

    @property
    def wanted_rate(self) -> int:
        return self.target_rate

    def _out_center_hz(self) -> float:
        c = self._output_center_mhz if self._output_center_mhz is not None else self.calling_freq_mhz
        return float(c) * 1e6

    def _set_status(self, status: str, text: str) -> None:
        if status != self.status or text != self.status_text:
            self.status = status
            self.status_text = text
            log.info("[sdrmanager] %s: %s", status, text)

    # ── worker ────────────────────────────────────────────────────────
    def _resolve_url(self) -> None:
        if self.url_setting:
            self.url, self.discovery = self.url_setting, "address set in the SDR Manager window"
        else:
            self.url, self.discovery = discover_url()

    def _subscribe(self) -> None:
        rate = float(self.target_rate)
        bw = self.bandwidth_hz or 0.8 * rate
        body = {"client": CLIENT_NAME, "name": CLIENT_NAME,
                "center_hz": self._out_center_hz(), "bandwidth_hz": bw,
                "rate_hz": rate, "format": "cf32"}
        if self.channel is not None:
            body["channel"] = int(self.channel)
        info = _request(self.url, "POST", API + "/subscribe", body)
        if "slice_id" not in info:
            raise SDRManagerError("SDR Manager did not return a slice")
        self.slice_id = int(info["slice_id"])
        self.slice_rate_hz = float(info.get("rate_hz") or rate)
        self.slice_center_hz = float(info.get("center_hz") or body["center_hz"])
        self.slice_channel = int(info.get("channel", self.channel or 0))
        self._resampler = None
        self._last_seq = None
        self._t_anchor = 0.0

    def _release_slice(self) -> None:
        sid = self.slice_id
        self.slice_id = None
        if sid is None or not self.url:
            return
        try:
            _request(self.url, "DELETE", f"{API}/subscribe/{sid}", timeout=3.0)
        except SDRManagerError as exc:
            log.debug("[sdrmanager] unsubscribe %s: %s", sid, exc)

    def _end(self, status: str, text: str) -> None:
        self.ended = True
        self._set_status(status, text)

    def _run(self) -> None:
        try:
            self._run_stream()
        except Exception as exc:
            log.exception("[sdrmanager] source failed")
            self._end("error", f"SDR Manager error: {exc}")
            self._close_stream()
            self._release_slice()

    def _run_stream(self) -> None:
        self._resolve_url()
        try:
            self._subscribe()
        except SDRManagerError as exc:
            if exc.status == 409:
                self._end("refused", f"SDR Manager refused the slice: {exc}. "
                          "Tune the radio in SDR Manager so it covers this band, then pick SDR Manager again.")
            elif exc.status:
                self._end("error", f"SDR Manager refused the slice: {exc}")
            else:
                self._end("unreachable", f"{exc}. "
                          "Start SDR Manager and the radio, then pick SDR Manager again.")
            return
        self._set_status("subscribed", f"Slice {self.slice_id} from SDR Manager")
        while not self._stop.is_set():
            outcome = self._stream_once()
            if self._stop.is_set() or outcome != "retune":
                break
            self._close_stream()
            self._release_slice()
            try:
                self._subscribe()
            except SDRManagerError as exc:
                self._end("refused" if exc.status == 409 else "error",
                          f"SDR Manager could not move the slice: {exc}. "
                          "Pick SDR Manager again once the radio covers this band.")
                break
        self._close_stream()
        self._release_slice()

    def _close_stream(self) -> None:
        conn = self._stream_conn
        self._stream_conn = None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def _read_n(self, resp, n: int, deadline_s: float) -> Optional[bytes]:
        """Exactly ``n`` bytes, None at end of stream.  Raises ``_Stall``
        when nothing arrives for ``deadline_s`` seconds."""
        buf = bytearray()
        last = time.monotonic()
        while len(buf) < n:
            if self._stop.is_set():
                return None
            try:
                part = _read_some(resp, n - len(buf))
            except _Stall:
                if time.monotonic() - last > deadline_s:
                    raise
                # A timed-out HTTP response fails again at once; do not spin.
                self._stop.wait(0.05)
                continue
            if not part:
                return None if not buf else bytes(buf)
            buf += part
            last = time.monotonic()
        return bytes(buf)

    def _stream_once(self) -> str:
        """Read frames until stop, retune or end."""
        host, port = _split(self.url)
        conn = http.client.HTTPConnection(host, port, timeout=1.0)
        self._stream_conn = conn
        try:
            conn.request("GET", f"{API}/stream/{self.slice_id}?framed=1")
            resp = conn.getresponse()
        except (OSError, http.client.HTTPException) as exc:
            if self._stop.is_set():
                return "stop"
            self._end("ended", f"The SDR Manager stream could not be opened: {exc}")
            return "end"
        if resp.status != 200:
            detail = ""
            try:
                payload = resp.read(4096)
                try:
                    obj = json.loads(payload.decode("utf-8"))
                    if isinstance(obj, dict):
                        detail = str(obj.get("error") or obj.get("reason") or obj.get("message") or "")
                except ValueError:
                    detail = payload.decode("utf-8", errors="replace").strip()[:500]
            except (OSError, http.client.HTTPException):
                pass
            suffix = f": {detail}" if detail else "."
            self._end("ended", f"SDR Manager refused the stream (HTTP {resp.status}){suffix}")
            return "end"
        while not self._stop.is_set():
            with self._lock:
                retune = self._retune_pending
                self._retune_pending = False
            if retune:
                return "retune"
            limit = self.stall_timeout_s
            try:
                head = self._read_n(resp, FRAME_HEADER.size, limit)
                if self._stop.is_set():
                    return "stop"
                if head is None or len(head) < FRAME_HEADER.size:
                    self._end("ended", "The SDR Manager stream ended. The radio may be unplugged "
                              "or stopped. Pick SDR Manager again to retry.")
                    return "end"
                meta = parse_frame_header(head)
                raw = self._read_n(resp, payload_bytes(meta["format"], meta["samples"]),
                                   max(self.stall_timeout_s, 2.0))
            except _Stall:
                self._end("ended", "No IQ from SDR Manager for several seconds. "
                          "The radio may be unplugged or stopped. Pick SDR Manager again to retry.")
                return "end"
            except SDRManagerError as exc:
                self._end("error", f"SDR Manager sent bad data: {exc}")
                return "end"
            except (OSError, http.client.HTTPException) as exc:
                if self._stop.is_set():
                    return "stop"
                self._end("ended", f"The SDR Manager stream ended: {exc}. Pick SDR Manager again to retry.")
                return "end"
            if self._stop.is_set():
                return "stop"
            if raw is None or len(raw) < payload_bytes(meta["format"], meta["samples"]):
                self._end("ended", "The SDR Manager stream ended. The radio may be unplugged "
                          "or stopped. Pick SDR Manager again to retry.")
                return "end"
            self._deliver(meta, decode_payload(meta["format"], raw))
        return "stop"

    def _deliver(self, meta: dict, iq: np.ndarray) -> None:
        self.frames += 1
        self.dropped = int(meta["dropped"])
        seq = int(meta["seq"])
        if self._last_seq is not None and seq != (self._last_seq + 1) & 0xFFFFFFFF:
            self.seq_gaps += 1
        self._last_seq = seq
        rate = float(meta["rate_hz"] or self.slice_rate_hz or self.target_rate)
        self.slice_rate_hz = rate
        self.slice_center_hz = float(meta["center_hz"])
        rs = self._resampler
        if rs is None or abs(rs.in_rate - rate) > 0.5 or rs.out_rate != self.target_rate:
            rs = self._resampler = SliceResampler(rate, self.target_rate)
            self.resample_desc = rs.describe()
        y = rs.process(iq)
        if len(y) == 0:
            return
        if self._t_anchor == 0.0:
            self._t_anchor = time.time() - len(y) / float(self.target_rate)
            self._out_since_anchor = 0
        t = self._t_anchor + self._out_since_anchor / float(self.target_rate)
        self._out_since_anchor += len(y)
        self.samples_out += len(y)
        ts_int = int(t)
        ts_frac = int(round((t - ts_int) * 1e12))
        if ts_frac >= 10**12:
            ts_int += 1
            ts_frac -= 10**12
        try:
            self.sample_queue.put_nowait(_Packet(y.reshape(-1, 1), ts_int, ts_frac, self.target_rate))
        except queue.Full:
            self.queue_drops += 1
        if self.status != "streaming":
            ch = "" if self.slice_channel is None else f", channel {self.slice_channel}"
            self._set_status("streaming", f"Streaming slice {self.slice_id}{ch}")
