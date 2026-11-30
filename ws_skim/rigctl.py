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
"""Hamlib NET rigctl client for frequency and operating mode only.

The only commands this module will send are:

* get/set frequency (``f`` / ``F <Hz>``)
* get/set mode (``m`` / ``M <MODE> <passband>``), with passband 0 meaning
  "leave the filter as it is" on a set

PTT, split, and anything else are rejected before a socket is opened.
Timeouts are short; errors carry a plain-language message for the GUI.

Nothing here talks to a radio unless a caller passes an explicit host
and port.
"""
from __future__ import annotations

import re
import socket

TIMEOUT_S = 2.0

_GET_FREQ = {"f", "\\get_freq"}
_SET_FREQ = {"F", "\\set_freq"}
_GET_MODE = {"m", "\\get_mode"}
_SET_MODE = {"M", "\\set_mode"}
_MODE_NAME = re.compile(r"^[A-Z][A-Z0-9-]{0,15}$")
_FREQ_LINE = re.compile(r"(?:frequency\s*[:=]\s*)?(-?\d+)", re.IGNORECASE)
_MODE_LINE = re.compile(r"^(?:mode\s*[:=]\s*)?([A-Z][A-Z0-9-]*)$", re.IGNORECASE)
_PASS_LINE = re.compile(r"^(?:passband\s*[:=]\s*)?(-?\d+)$", re.IGNORECASE)

# Voice / Morse that should be switched to the digital contact mode.
SSB_CW_MODES = frozenset({"USB", "LSB", "CW", "CWR", "CWN"})
# Already a data mode: leave it alone.
DATA_MODES = frozenset({
    "PKTUSB", "PKTLSB", "PKTFM", "PKT", "PKTLS",
    "DIGU", "DIGL", "DATA", "DATA-U", "DATA-L", "DAT-U", "DAT-L",
    "USB-D", "LSB-D", "RTTY", "RTTYR",
})

# GUI setting values (not hamlib names for "leave").
SETTING_PKTUSB = "PKTUSB"
SETTING_USB = "USB"
SETTING_LEAVE = "leave"


class RigctlError(Exception):
    """A frequency or mode get or set could not be completed."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def _where(host: str, port: int) -> str:
    return f"{host}:{int(port)}"


def _allowed(command: str) -> None:
    """Raise if ``command`` is not a frequency or mode get or set."""
    parts = command.strip().split()
    if not parts:
        raise RigctlError("Internal error: empty radio command.")
    if len(parts) == 1 and parts[0] in _GET_FREQ | _GET_MODE:
        return
    if len(parts) == 2 and parts[0] in _SET_FREQ:
        try:
            hz = int(parts[1])
        except ValueError as exc:
            raise RigctlError("Internal error: frequency must be a whole number of hertz.") from exc
        if hz <= 0:
            raise RigctlError("Internal error: frequency must be a positive number of hertz.")
        return
    if len(parts) == 3 and parts[0] in _SET_MODE:
        if not _MODE_NAME.match(parts[1].upper()):
            raise RigctlError("Internal error: that is not a recognised radio mode.")
        try:
            pb = int(parts[2])
        except ValueError as exc:
            raise RigctlError("Internal error: passband must be a whole number.") from exc
        if pb < 0:
            raise RigctlError("Internal error: passband cannot be negative.")
        return
    raise RigctlError("Internal error: only frequency and mode get and set are allowed.")


def _read_block(sock: socket.socket) -> str:
    """Read until a hamlib ``RPRT`` line, or until the server goes quiet."""
    sock.settimeout(TIMEOUT_S)
    chunks: list[bytes] = []
    while True:
        try:
            piece = sock.recv(4096)
        except socket.timeout as exc:
            if chunks:
                break
            raise RigctlError("timed out") from exc
        if not piece:
            break
        chunks.append(piece)
        text = b"".join(chunks).decode("utf-8", "replace")
        if "RPRT" in text:
            break
    return b"".join(chunks).decode("utf-8", "replace")


def _parse_rprt(text: str) -> int | None:
    m = re.search(r"RPRT\s+(-?\d+)", text)
    return int(m.group(1)) if m else None


def _parse_freq(text: str) -> int | None:
    for line in text.splitlines():
        s = line.strip()
        if s.upper().startswith("RPRT"):
            continue
        if s.isdigit() or (s.startswith("-") and s[1:].isdigit()):
            return int(s)
        if "frequency" in s.lower():
            m = _FREQ_LINE.search(s)
            if m:
                return int(m.group(1))
    return None


def _parse_mode(text: str) -> tuple[str, int] | None:
    """Return ``(MODE, passband_hz)`` or None."""
    mode = None
    passband = None
    for line in text.splitlines():
        s = line.strip()
        if not s or s.upper().startswith("RPRT"):
            continue
        mm = _MODE_LINE.match(s)
        if mm and not s.isdigit() and "passband" not in s.lower():
            mode = mm.group(1).upper()
            continue
        pm = _PASS_LINE.match(s)
        if pm:
            passband = int(pm.group(1))
    if mode is None:
        return None
    return mode, (0 if passband is None else passband)


def _exchange(host: str, port: int, command: str) -> str:
    _allowed(command)
    try:
        sock = socket.create_connection((host, int(port)), timeout=TIMEOUT_S)
    except OSError as exc:
        raise RigctlError(
            f"Could not reach the radio's frequency control at {_where(host, port)}."
        ) from exc
    try:
        sock.settimeout(TIMEOUT_S)
        sock.sendall((command.strip() + "\n").encode("ascii"))
        try:
            return _read_block(sock)
        except RigctlError:
            raise RigctlError(
                f"The radio's frequency control at {_where(host, port)} did not answer in time."
            )
    finally:
        try:
            sock.close()
        except OSError:
            pass


def get_freq(host: str, port: int) -> int:
    """Return the radio's current frequency in hertz."""
    text = _exchange(host, port, "f")
    rprt = _parse_rprt(text)
    if rprt not in (None, 0):
        raise RigctlError(
            f"The radio's frequency control at {_where(host, port)} could not report its frequency."
        )
    hz = _parse_freq(text)
    if not hz or hz <= 0:
        raise RigctlError(
            f"The radio's frequency control at {_where(host, port)} did not return a frequency."
        )
    return int(hz)


def set_freq(host: str, port: int, freq_hz: int) -> int:
    """Set the radio's frequency (hertz only) and return the read-back value."""
    hz = int(freq_hz)
    if hz <= 0:
        raise RigctlError("That frequency is not valid.")
    text = _exchange(host, port, f"F {hz}")
    rprt = _parse_rprt(text)
    if rprt is not None and rprt != 0:
        raise RigctlError("The radio did not accept that frequency.")
    try:
        got = get_freq(host, port)
    except RigctlError:
        if rprt == 0:
            return hz
        raise
    return got


def get_mode(host: str, port: int) -> tuple[str, int]:
    """Return ``(mode, passband_hz)`` from the radio."""
    text = _exchange(host, port, "m")
    rprt = _parse_rprt(text)
    if rprt not in (None, 0):
        raise RigctlError(
            f"The radio's frequency control at {_where(host, port)} could not report its mode."
        )
    parsed = _parse_mode(text)
    if not parsed:
        raise RigctlError(
            f"The radio's frequency control at {_where(host, port)} did not return a mode."
        )
    return parsed


def set_mode(host: str, port: int, mode: str, passband: int = 0) -> tuple[str, int]:
    """Set the radio's mode.  ``passband`` 0 means leave the filter unchanged."""
    name = (mode or "").strip().upper()
    if not _MODE_NAME.match(name):
        raise RigctlError("That radio mode is not valid.")
    pb = int(passband)
    if pb < 0:
        raise RigctlError("That passband is not valid.")
    text = _exchange(host, port, f"M {name} {pb}")
    rprt = _parse_rprt(text)
    if rprt is not None and rprt != 0:
        raise RigctlError(f"The radio did not accept the {name} mode.")
    try:
        return get_mode(host, port)
    except RigctlError:
        if rprt == 0:
            return name, pb
        raise


def needed_digital_mode(current: str, setting: str) -> str | None:
    """Return the hamlib mode to switch to, or None to leave the radio as it is.

    ``setting`` is ``PKTUSB``, ``USB``, or ``leave``.  Only SSB and CW are
    changed; a radio already in a data mode, or already on the chosen
    mode, is left alone.
    """
    cur = (current or "").strip().upper()
    want = (setting or SETTING_PKTUSB).strip()
    if want == SETTING_LEAVE or not cur:
        return None
    if want not in (SETTING_PKTUSB, SETTING_USB):
        want = SETTING_PKTUSB
    if cur == want.upper():
        return None
    if cur in DATA_MODES:
        return None
    if cur in SSB_CW_MODES:
        return want.upper()
    return None
