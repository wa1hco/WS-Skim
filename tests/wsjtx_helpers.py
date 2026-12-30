"""Shared WSJT-X UDP test helpers: fake socket, clock and Decode / Status messages."""
from __future__ import annotations

import socket
import struct
import threading

from ws_skim.wsjtx import skim_wsjtx as sw, wsjtx_udp as wu


def _decode(msg="CQ K1ABC FN42", t=43215000, snr=-12, dt=0.3, df=1234, mode="~", mid=sw.APP_ID):
    return (wu.header(wu.MSG_DECODE, mid) + wu.pack_bool(True) + wu.pack_u32(t) + wu.pack_i32(snr)
            + wu.pack_f64(dt) + wu.pack_u32(df) + wu.pack_utf8(mode) + wu.pack_utf8(msg)
            + wu.pack_bool(False) + wu.pack_bool(False))


def _status(mode="FT8", tx=False, txen=False, dx="", mid=sw.APP_ID):
    return (wu.header(wu.MSG_STATUS, mid) + wu.pack_u64(24_915_000) + wu.pack_utf8(mode)
            + wu.pack_utf8(dx) + wu.pack_utf8("") + wu.pack_utf8(mode) + wu.pack_bool(txen)
            + wu.pack_bool(tx) + wu.pack_bool(False) + wu.pack_u32(1500) + wu.pack_u32(1500)
            + wu.pack_utf8("WA1HCO") + wu.pack_utf8("FN42") + wu.pack_utf8("") + wu.pack_bool(False)
            + wu.pack_utf8("") + wu.pack_bool(False) + struct_u8(0) + wu.pack_u32_opt(None)
            + wu.pack_u32_opt(None) + wu.pack_utf8("Skim") + wu.pack_utf8(""))


def struct_u8(v):
    import struct
    return struct.pack(">B", v)


class FakeSock:
    def __init__(self):
        self.sent = []

    def sendto(self, data, addr):
        self.sent.append((data, addr))


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


WSJTX = ("192.168.1.181", 50999)


# ── fake hamlib NET rigctl ─────────────────────────────────────────────────

class FakeRigctl:
    """A one-command-per-connection hamlib server on 127.0.0.1."""

    def __init__(self, freq=24_915_000, mode="USB", passband=2700, refuse_modes=()):
        self.freq = int(freq)
        self.mode = mode
        self.passband = int(passband)
        self.refuse_modes = {m.upper() for m in refuse_modes}
        self.cmds = []
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(8)
        self._sock.settimeout(0.2)
        self.host, self.port = self._sock.getsockname()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def close(self):
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        self._thread.join(1)

    def _run(self):
        while not self._stop.is_set():
            try:
                conn, _addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                self._serve(conn)
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    def _serve(self, conn):
        conn.settimeout(1)
        buf = b""
        while True:
            try:
                piece = conn.recv(4096)
            except socket.timeout:
                return
            if not piece:
                return
            buf += piece
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                cmd = line.strip()
                if not cmd:
                    continue
                self.cmds.append(cmd.decode("ascii", "replace"))
                conn.sendall(self._reply(cmd).encode("ascii"))

    def _reply(self, cmd: bytes) -> str:
        if cmd in (b"f", b"\\get_freq"):
            return f"{self.freq}\nRPRT 0\n"
        if cmd.startswith(b"F ") or cmd.startswith(b"\\set_freq "):
            self.freq = int(cmd.split()[-1])
            return "RPRT 0\n"
        if cmd in (b"m", b"\\get_mode"):
            return f"{self.mode}\n{self.passband}\nRPRT 0\n"
        if cmd.startswith(b"M ") or cmd.startswith(b"\\set_mode "):
            parts = cmd.decode("ascii").split()
            name = parts[1].upper()
            pb = int(parts[2])
            if name in self.refuse_modes:
                return "RPRT -1\n"
            self.mode = name
            if pb > 0:
                self.passband = pb
            return "RPRT 0\n"
        return "RPRT -11\n"



def op_status(mode="FT8", tx=False, txen=False, dx="", dial=24_915_000, mid="WSJT-X"):
    """A Status message from the operator's WSJT-X, tuned to ``dial``."""
    return (wu.header(wu.MSG_STATUS, mid) + wu.pack_u64(dial) + wu.pack_utf8(mode)
            + wu.pack_utf8(dx) + wu.pack_utf8("") + wu.pack_utf8(mode) + wu.pack_bool(txen)
            + wu.pack_bool(tx) + wu.pack_bool(False) + wu.pack_u32(1500) + wu.pack_u32(1500)
            + wu.pack_utf8("WA1HCO") + wu.pack_utf8("FN42") + wu.pack_utf8("") + wu.pack_bool(False)
            + wu.pack_utf8("") + wu.pack_bool(False) + struct.pack(">B", 0) + wu.pack_u32_opt(None)
            + wu.pack_u32_opt(None) + wu.pack_utf8("") + wu.pack_utf8(""))
