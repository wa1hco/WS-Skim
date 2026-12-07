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
"""KiwiSDRSource: one control-mode IQ channel from a KiwiSDR.

A stock KiwiSDR serves about 12 kHz of IQ per receive channel over a
WebSocket (typically ~12 001.06 Hz).  WS Skim sets the centre frequency,
resamples that IQ to the 48 kHz decoder pipeline, and treats the stream
as a narrow, independent receiver — not the transceiver used for
click-to-work.

The protocol (SET auth / SET mod=iq / binary SND frames, keepalive) is
the published KiwiSDR WebSocket protocol used by the public web UI and
described in the KiwiSDR forum.  This module is a first-party client;
it does not vendor kiwiclient (no license file) or DigiSkimmer
(GPL-2.0-only, incompatible with this tree).

A 3 kHz FT8 or FT4 sub-band fits inside the 12 kHz channel when the
centre is the usual USB dial.  Q65, JT65 and JT4 also fit when the
dial is in view.  A stock Kiwi covers 0–30 MHz only (no 6 m or 2 m).
MSK144 meteor-scatter calling frequencies are typically wider than one
channel.  Each enabled slot is its own 12 kHz receiver, decoded at
the same time (see ``kiwi_rx``).
"""
from __future__ import annotations

import logging
import queue
import struct
import threading
import time

import numpy as np

log = logging.getLogger(__name__)

DEFAULT_HOST = "kiwisdr.local"
DEFAULT_PORT = 8073
DEFAULT_KIWI_RATE = 12_001.062106
TARGET_RATE = 48_000
# IQ passband either side of centre; the usable RF width is 12 kHz.
IQ_CUT_HZ = 6_000
BANDWIDTH_HZ = 2 * IQ_CUT_HZ
IDENT_USER = "WS-Skim"
#: AGC off: a fixed manual gain keeps the noise floor steady when a strong
#: FT8 or FT4 signal appears in the slot.  50 dB is the Kiwi's usual
#: manual setting (0 to 120).  Not yet measured on this receiver: its
#: eight channels were full when the default was chosen.
DEFAULT_AGC = False
DEFAULT_MAN_GAIN = 50
MAN_GAIN_MIN = 0
MAN_GAIN_MAX = 120
#: Used only when AGC is turned back on: the previous Skim values.
AGC_ON_THRESH_DB = -100
AGC_ON_SLOPE_DB = 6
AGC_ON_DECAY_MS = 1000

KEEPALIVE_S = 5.0
SND_FLAG_COMPRESSED = 0x10
#: A Kiwi that has not sent its rate message by now did not accept us.
HANDSHAKE_TIMEOUT_S = 10.0
#: Tries (each with a fresh connection id) before giving up on a slot.
CONNECT_ATTEMPTS = 3
NO_ANSWER_MESSAGE = ("The KiwiSDR did not answer.  It may be full, or busy "
                     "with another connection.")
TOO_BUSY_TEXT = "All KiwiSDR receive channels are in use."

_stamp_lock = threading.Lock()
_last_stamp = 0


def next_connection_stamp(now_ms: int | None = None) -> int:
    """A connection id (ms since the epoch) that is never reused in this process.

    The KiwiSDR identifies a connection by the number in the WebSocket URL.
    Slots started in the same millisecond used to share one number, and the
    Kiwi quietly served only the first of them: the others sat at
    "connecting" with no error.
    """
    global _last_stamp
    now = int(time.time() * 1000) if now_ms is None else int(now_ms)
    with _stamp_lock:
        _last_stamp = max(now, _last_stamp + 1)
        return _last_stamp

__all__ = (
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "TARGET_RATE",
    "BANDWIDTH_HZ",
    "IDENT_USER",
    "DEFAULT_AGC",
    "DEFAULT_MAN_GAIN",
    "MAN_GAIN_MIN",
    "MAN_GAIN_MAX",
    "clamp_man_gain",
    "KiwiError",
    "KiwiPacket",
    "KiwiSDRSource",
    "parse_msg",
    "parse_snd",
    "build_snd",
    "RateConverter",
    "next_connection_stamp",
)


class KiwiError(Exception):
    """A KiwiSDR protocol or connection failure."""


class _NoAnswer(KiwiError):
    """The Kiwi accepted the socket but never completed the handshake."""


class KiwiPacket:
    __slots__ = ("samples", "timestamp_int", "timestamp_frac", "rssi")

    def __init__(self, samples, timestamp_int, timestamp_frac, rssi=None):
        self.samples = samples
        self.timestamp_int = timestamp_int
        self.timestamp_frac = timestamp_frac
        self.rssi = rssi


def parse_msg(payload) -> dict[str, str]:
    """Parse a ``MSG k=v k=v`` text frame into a dict."""
    if isinstance(payload, (bytes, bytearray, memoryview)):
        text = bytes(payload).decode("utf-8", "replace")
    else:
        text = str(payload)
    if text.startswith("MSG "):
        text = text[4:]
    out: dict[str, str] = {}
    for part in text.split():
        if "=" in part:
            k, v = part.split("=", 1)
            out[k] = v
        elif part:
            out[part] = ""
    return out


def parse_snd(frame: bytes) -> tuple[int, int, float, np.ndarray]:
    """Return ``(flags, seq, rssi_dbm, iq_complex64)`` from a binary SND frame.

    The IQ path used here is uncompressed: a 10-byte GPS header after the
    7-byte SND preamble, then big-endian int16 I,Q pairs scaled to ±1.0.
    """
    if not frame.startswith(b"SND"):
        raise KiwiError("not an SND frame")
    body = frame[3:]
    if len(body) < 7:
        raise KiwiError("SND frame too short")
    flags, seq = struct.unpack_from("<BI", body, 0)
    smeter, = struct.unpack_from(">H", body, 5)
    rssi = 0.1 * smeter - 127.0
    data = body[7:]
    if flags & SND_FLAG_COMPRESSED:
        raise KiwiError("compressed SND is not used for IQ")
    if len(data) >= 10:
        data = data[10:]
    if len(data) < 4 or len(data) % 4:
        # Tolerate a truncated last sample.
        data = data[: len(data) - (len(data) % 4)]
    if not data:
        return flags, seq, rssi, np.zeros(0, np.complex64)
    n = len(data) // 2
    samples = np.ndarray(n, dtype=">h", buffer=data).astype(np.float32) / 32768.0
    iq = np.empty(n // 2, dtype=np.complex64)
    iq.real = samples[0::2]
    iq.imag = samples[1::2]
    return flags, seq, rssi, iq


def build_snd(iq: np.ndarray, seq: int = 0, rssi_dbm: float = -80.0,
              flags: int = 0) -> bytes:
    """Build an uncompressed IQ SND frame (for tests and a fake server)."""
    iq = np.asarray(iq, dtype=np.complex64).reshape(-1)
    smeter = int(round((rssi_dbm + 127.0) * 10.0))
    smeter = max(0, min(65535, smeter))
    header = b"SND" + struct.pack("<BI", flags, int(seq)) + struct.pack(">H", smeter)
    gps = struct.pack("<BBII", 0, 0, 0, 0)
    interleaved = np.empty(iq.size * 2, dtype=np.float32)
    interleaved[0::2] = iq.real
    interleaved[1::2] = iq.imag
    pcm = np.clip(interleaved * 32767.0, -32768, 32767).astype(">i2")
    return header + gps + pcm.tobytes()


def _image_reject_taps(in_rate: float, out_rate: float, ntaps: int = 161) -> np.ndarray:
    """Low-pass FIR (Kaiser, ~80 dB) that keeps only the real passband.

    Linear interpolation from 12 kHz up to 48 kHz leaves copies ("images")
    of every signal at multiples of the 12 kHz input rate.  They land inside
    the 48 kHz decoder spectrum, where the decoder reports them as real
    stations 12 kHz away from the dial.  This filter removes them.
    """
    fc = 0.46 * float(in_rate) / float(out_rate)       # cycles per output sample
    n = np.arange(ntaps) - (ntaps - 1) / 2.0
    h = 2.0 * fc * np.sinc(2.0 * fc * n) * np.kaiser(ntaps, 8.0)
    return (h / h.sum()).astype(np.float32)


class RateConverter:
    """Linear interpolator from ``in_rate`` to ``out_rate``, exact ratio.

    When up-sampling, the output is low-pass filtered to reject the
    interpolation images (see :func:`_image_reject_taps`).  The filter adds
    a fixed group delay of about 80 output samples (under 2 ms at 48 kHz).
    """

    def __init__(self, in_rate: float, out_rate: float, reject_images: bool = True):
        self.in_rate = float(in_rate)
        self.out_rate = float(out_rate)
        self._step = self.in_rate / self.out_rate
        self._reject = bool(reject_images)
        self._taps = None
        self._tail = None
        self._buf = np.zeros(0, np.complex64)
        self._phase = 0.0
        self._rebuild_filter()

    def _rebuild_filter(self) -> None:
        if self._reject and self.out_rate > 1.5 * self.in_rate:
            self._taps = _image_reject_taps(self.in_rate, self.out_rate)
            self._tail = np.zeros(len(self._taps) - 1, np.complex64)
        else:
            self._taps = None
            self._tail = None

    def reset(self, in_rate: float | None = None) -> None:
        if in_rate is not None:
            self.in_rate = float(in_rate)
            self._step = self.in_rate / self.out_rate
        self._buf = np.zeros(0, np.complex64)
        self._phase = 0.0
        self._rebuild_filter()

    def feed(self, samples: np.ndarray) -> np.ndarray:
        x = np.asarray(samples, dtype=np.complex64).reshape(-1)
        if x.size:
            self._buf = np.concatenate((self._buf, x)) if self._buf.size else x.copy()
        out = []
        while self._phase + 1.0 < len(self._buf):
            i0 = int(self._phase)
            frac = np.float32(self._phase - i0)
            out.append(self._buf[i0] * (1.0 - frac) + self._buf[i0 + 1] * frac)
            self._phase += self._step
        if out:
            drop = int(self._phase)
            if drop:
                self._buf = self._buf[drop:]
                self._phase -= drop
        y = np.asarray(out, dtype=np.complex64)
        if self._taps is not None and y.size:
            ext = np.concatenate((self._tail, y))
            self._tail = ext[-(len(self._taps) - 1):]
            # Real taps, so filter I and Q separately and keep float32.
            yr = np.convolve(ext.real, self._taps, mode="valid")
            yi = np.convolve(ext.imag, self._taps, mode="valid")
            y = (yr + 1j * yi).astype(np.complex64)
        return y


def clamp_man_gain(v) -> int:
    """Keep a manual gain in the Kiwi's 0…120 dB range."""
    try:
        v = int(round(float(v)))
    except (TypeError, ValueError):
        return DEFAULT_MAN_GAIN
    return max(MAN_GAIN_MIN, min(MAN_GAIN_MAX, v))


class KiwiSDRSource:
    """One KiwiSDR receive channel, presenting the usual sample_queue API.

    Usage::

        src = KiwiSDRSource(center_freq_mhz=14.074, host="kiwisdr.local")
        src.start()
        pkt = src.sample_queue.get(timeout=2.0)
        src.retune(7.074)
        src.stop()
    """

    def __init__(self, center_freq_mhz: float = 14.074,
                 host: str = DEFAULT_HOST, port: int = DEFAULT_PORT,
                 target_rate: int = TARGET_RATE,
                 password: str = "", tlimit_password: str = "",
                 ident: str = IDENT_USER,
                 agc: bool = DEFAULT_AGC, man_gain: int = DEFAULT_MAN_GAIN):
        self.host = (host or DEFAULT_HOST).strip() or DEFAULT_HOST
        self.port = int(port or DEFAULT_PORT)
        self.password = password or ""
        self.tlimit_password = tlimit_password or ""
        self.ident = ident or IDENT_USER
        self.agc = bool(agc)
        self.man_gain = clamp_man_gain(man_gain)
        self.center_freq_mhz = float(center_freq_mhz)
        self.center_freq_mhz_actual = float(center_freq_mhz)
        self.target_rate = int(target_rate or TARGET_RATE)
        self.sample_rate = self.target_rate
        self.kiwi_rate = DEFAULT_KIWI_RATE
        self.bandwidth_hz = BANDWIDTH_HZ
        self.sample_queue: queue.Queue = queue.Queue(maxsize=4000)
        self.status = "idle"
        self.last_error = ""
        self.version = ""
        self.rssi = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._ws = None
        self._ws_lock = threading.Lock()
        self._converter = RateConverter(DEFAULT_KIWI_RATE, self.target_rate)
        self._abs_samps = 0
        self._t_start = 0.0
        self._pending_mod = threading.Event()
        self.handshake_timeout_s = HANDSHAKE_TIMEOUT_S
        self.attempts = 0
        self.too_busy = False

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self.last_error = ""
        self.status = "connecting"
        self._t_start = time.time()
        self._abs_samps = 0
        self._converter.reset(self.kiwi_rate)
        self._thread = threading.Thread(target=self._run, name="kiwi-snd",
                                        daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        ws = None
        with self._ws_lock:
            ws = self._ws
            self._ws = None
        if ws is not None:
            try:
                ws.close()
            except Exception:
                log.debug("kiwi close: ignored error", exc_info=True)
        t = self._thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=3.0)
        self._thread = None
        self.status = "idle"

    def retune(self, center_freq_mhz: float) -> None:
        """Move the Kiwi channel to a new centre (MHz)."""
        self.center_freq_mhz = float(center_freq_mhz)
        self.center_freq_mhz_actual = float(center_freq_mhz)
        # The receive thread sends the command; the sync client is not
        # safe to write from another thread while recv is blocking.
        self._pending_mod.set()

    def _mod_cmd(self) -> str:
        # The KiwiSDR protocol takes the frequency in kHz, not MHz.
        return ("SET mod=iq low_cut=%d high_cut=%d freq=%.3f"
                % (-IQ_CUT_HZ, IQ_CUT_HZ, self.center_freq_mhz * 1000.0))

    def _agc_cmd(self) -> str:
        """Kiwi AGC command.  ``agc=0`` uses ``manGain``; ``agc=1`` uses
        the threshold, slope and decay.  All fields are sent either way."""
        return ("SET agc=%d hang=0 thresh=%d slope=%d decay=%d manGain=%d"
                % (1 if self.agc else 0, AGC_ON_THRESH_DB, AGC_ON_SLOPE_DB,
                   AGC_ON_DECAY_MS, clamp_man_gain(self.man_gain)))

    def set_agc(self, enabled: bool | None = None,
                man_gain: int | None = None) -> None:
        """Change AGC or the fixed gain and send it on a live connection."""
        if enabled is not None:
            self.agc = bool(enabled)
        if man_gain is not None:
            self.man_gain = clamp_man_gain(man_gain)
        if self.status == "ready":
            self._send(self._agc_cmd())

    def _send(self, msg: str) -> None:
        with self._ws_lock:
            ws = self._ws
        if ws is None:
            return
        try:
            ws.send(msg)
        except Exception:
            log.debug("kiwi send failed", exc_info=True)

    def _run(self) -> None:
        try:
            for attempt in range(1, CONNECT_ATTEMPTS + 1):
                self.attempts = attempt
                try:
                    self._loop()
                    break
                except _NoAnswer:
                    if self._stop.is_set():
                        break
                    if attempt >= CONNECT_ATTEMPTS:
                        self.last_error = NO_ANSWER_MESSAGE
                        self.status = "error"
                        log.warning("KiwiSDR %s:%s: %s", self.host, self.port,
                                    self.last_error)
                        break
                    log.info("KiwiSDR %s:%s: no answer, trying again (%d of %d)",
                             self.host, self.port, attempt + 1, CONNECT_ATTEMPTS)
        except Exception as exc:
            if not self._stop.is_set():
                self.last_error = f"{type(exc).__name__}: {exc}"
                self.status = "error"
                log.warning("KiwiSDR: %s", self.last_error)
        finally:
            with self._ws_lock:
                ws = self._ws
                self._ws = None
            if ws is not None:
                try:
                    ws.close()
                except Exception:
                    pass
            if not self._stop.is_set() and self.status != "error":
                self.status = "idle"

    def _loop(self) -> None:
        from websockets.exceptions import ConnectionClosed
        from websockets.sync.client import connect

        uri = f"ws://{self.host}:{self.port}/{next_connection_stamp()}/SND"
        self.status = "connecting"
        try:
            ctx = connect(uri, open_timeout=8, close_timeout=2,
                          max_size=2_000_000)
        except Exception as exc:
            raise KiwiError(f"Could not reach the KiwiSDR at {self.host}:{self.port}") from exc
        with ctx as ws:
            with self._ws_lock:
                self._ws = ws
            # Do not log passwords.
            if self.tlimit_password:
                pwd = self.password if self.password else "#"
                self._send("SET auth t=kiwi p=%s ipl=%s" % (pwd, self.tlimit_password))
            else:
                self._send("SET auth t=kiwi p=%s" % self.password)
            last_keep = 0.0
            t_connect = time.time()
            while not self._stop.is_set():
                if (self.status != "ready"
                        and time.time() - t_connect > self.handshake_timeout_s):
                    raise _NoAnswer(NO_ANSWER_MESSAGE)
                if self._pending_mod.is_set():
                    self._pending_mod.clear()
                    self._send(self._mod_cmd())
                now = time.time()
                if now - last_keep >= KEEPALIVE_S:
                    self._send("SET keepalive")
                    last_keep = now
                try:
                    message = ws.recv(timeout=0.2)
                except TimeoutError:
                    continue
                except ConnectionClosed:
                    if self.status != "ready" and not self._stop.is_set():
                        raise _NoAnswer(NO_ANSWER_MESSAGE)
                    break
                if isinstance(message, str) or (
                        isinstance(message, (bytes, bytearray))
                        and message.startswith(b"MSG")):
                    self._on_msg(parse_msg(message))
                    continue
                raw = bytes(message) if not isinstance(message, (bytes, bytearray)) else bytes(message)
                if not raw.startswith(b"SND"):
                    continue
                try:
                    _flags, _seq, rssi, iq = parse_snd(raw)
                except KiwiError:
                    continue
                self.rssi = rssi
                if iq.size == 0:
                    continue
                out = self._converter.feed(iq)
                if out.size == 0:
                    continue
                t_chunk = self._t_start + self._abs_samps / self.target_rate
                self._abs_samps += out.size
                ts_int = int(t_chunk)
                ts_frac = int((t_chunk - ts_int) * 1e12)
                pkt = KiwiPacket(out.reshape(-1, 1), ts_int, ts_frac, rssi)
                try:
                    self.sample_queue.put_nowait(pkt)
                except queue.Full:
                    try:
                        self.sample_queue.get_nowait()
                    except queue.Empty:
                        pass
                    try:
                        self.sample_queue.put_nowait(pkt)
                    except queue.Full:
                        pass

    def _on_msg(self, params: dict[str, str]) -> None:
        if "too_busy" in params:
            self.too_busy = True
            self.last_error = TOO_BUSY_TEXT
            self.status = "error"
            self._stop.set()
            return
        if params.get("badp") == "1":
            self.last_error = "The KiwiSDR password was not accepted."
            self.status = "error"
            self._stop.set()
            return
        if params.get("down") == "1":
            self.last_error = "The KiwiSDR is offline."
            self.status = "error"
            self._stop.set()
            return
        maj, minor = params.get("version_maj"), params.get("version_min")
        if maj is not None or minor is not None:
            if maj is not None:
                self.version = maj + (("." + minor) if minor is not None else "")
            elif minor is not None and not self.version:
                self.version = minor
        if "audio_rate" in params:
            try:
                ar = int(float(params["audio_rate"]))
            except ValueError:
                ar = 12000
            self._send("SET AR OK in=%d out=%d" % (ar, ar))
        if "sample_rate" in params:
            try:
                self.kiwi_rate = float(params["sample_rate"])
            except ValueError:
                self.kiwi_rate = DEFAULT_KIWI_RATE
            self._converter.reset(self.kiwi_rate)
            self._send("SET ident_user=%s" % self.ident)
            self._send("SET compression=0")
            self._send("SET squelch=0 max=0")
            self._send(self._agc_cmd())
            self._send(self._mod_cmd())
            self._send("SET keepalive")
            self.status = "ready"
            log.info("KiwiSDR %s at %s:%s  rate %.3f Hz  centre %.6f MHz",
                     self.version or "", self.host, self.port,
                     self.kiwi_rate, self.center_freq_mhz)
