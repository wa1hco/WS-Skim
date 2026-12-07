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
"""Read WSJT-X's frequency list (Settings > Frequencies) from its .ini, read-only.

WSJT-X keeps the list as ``FrequenciesForRegionModes_v2`` in its ini: a Qt
``@Variant`` holding a ``FrequencyList_v2_101::FrequencyItems`` (WSJT-X
``models/FrequencyList.cpp``).  Each item is streamed as

    frequency (quint64 Hz), mode (length + bytes, NUL terminated),
    region (same), start_time (QDateTime), end_time (QDateTime),
    description (QString), source (QString), preferred (bool)

``preferred`` is the "Pref" checkbox in the Frequencies tab: one preferred
frequency per band and mode (WSJT-X un-prefers the others when one is set).
WS Skim uses it as the dial of its own slice and WSJT-X for WS Skim
(``preferred_dial_mhz``).  Entries whose mode is "ALL" never count.

Nothing here writes to the ini.
"""

from __future__ import annotations

import logging
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence

log = logging.getLogger(__name__)

_KEY = "FrequenciesForRegionModes_v2="
_NAME = b"FrequencyItems\x00"


@dataclass(frozen=True)
class FreqEntry:
    freq_hz: int
    mode: str
    region: str
    description: str
    source: str
    preferred: bool

    @property
    def mhz(self) -> float:
        return self.freq_hz / 1e6


# ── Qt ini text -> bytes ─────────────────────────────────────────────────────

_SIMPLE = {"n": 10, "t": 9, "r": 13, "b": 8, "a": 7, "f": 12, "v": 11, "\\": 92, '"': 34}


def unescape_ini(s: str) -> bytes:
    """Undo QSettings' escaping of a binary value (``\\0``, ``\\x7f``, ...)."""
    out = bytearray()
    i, n = 0, len(s)
    while i < n:
        c = s[i]
        if c != "\\" or i + 1 >= n:
            out += c.encode("latin-1", "replace")
            i += 1
            continue
        e = s[i + 1]
        if e == "x":
            j, hx = i + 2, ""
            while j < n and len(hx) < 2 and s[j] in "0123456789abcdefABCDEF":
                hx += s[j]
                j += 1
            if hx:
                out.append(int(hx, 16))
                i = j
            else:
                out.append(ord("x"))
                i += 2
        elif e in "01234567":
            j, acc, k = i + 1, 0, 0
            while j < n and s[j] in "01234567" and k < 3:
                acc = acc * 8 + int(s[j])
                j += 1
                k += 1
            out.append(acc & 0xFF)
            i = j
        else:
            out.append(_SIMPLE.get(e, ord(e) & 0xFF))
            i += 2
    return bytes(out)


def _ini_value(text: str) -> Optional[str]:
    for ln in text.splitlines():
        if ln.startswith(_KEY):
            v = ln[len(_KEY):]
            if len(v) >= 2 and v[0] == '"' and v[-1] == '"':
                v = v[1:-1]
            return v
    return None


# ── the stream ───────────────────────────────────────────────────────────────

class _Bad(Exception):
    pass


class _R:
    def __init__(self, b: bytes, pos: int = 0):
        self.b, self.p = b, pos

    def take(self, n: int) -> bytes:
        if n < 0 or self.p + n > len(self.b):
            raise _Bad("short")
        v = self.b[self.p:self.p + n]
        self.p += n
        return v

    def u32(self) -> int:
        return struct.unpack(">I", self.take(4))[0]

    def u64(self) -> int:
        return struct.unpack(">Q", self.take(8))[0]

    def cstr(self) -> str:
        n = self.u32()
        if n == 0xFFFFFFFF:
            return ""
        if n > 200:
            raise _Bad("string")
        s = self.take(n).rstrip(b"\x00")
        try:
            t = s.decode("ascii")
        except UnicodeDecodeError:
            raise _Bad("ascii")
        if not all(32 <= ord(c) < 127 for c in t):
            raise _Bad("ascii")
        return t

    def qstring(self) -> str:
        n = self.u32()
        if n == 0xFFFFFFFF:
            return ""
        if n > 4000 or n % 2:
            raise _Bad("qstring")
        return self.take(n).decode("utf-16-be", "replace")

    def datetime(self, date_bytes: int) -> None:
        self.take(date_bytes)        # QDate
        self.take(4)                 # QTime
        spec = self.take(1)[0]
        if spec == 2:                # OffsetFromUTC
            self.take(4)
        elif spec == 3:              # TimeZone (id as a byte array)
            self.take(self.u32() & 0xFFFF)


def _items(raw: bytes, date_bytes: int) -> list[FreqEntry]:
    i = raw.find(_NAME)
    if i < 0:
        raise _Bad("no FrequencyItems")
    r = _R(raw, i + len(_NAME))
    count = r.u32()
    if not 0 <= count <= 5000:
        raise _Bad("count")
    out = []
    for _ in range(count):
        f = r.u64()
        mode, region = r.cstr(), r.cstr()
        r.datetime(date_bytes)
        r.datetime(date_bytes)
        desc, src = r.qstring(), r.qstring()
        pref = r.take(1)[0]
        if pref > 1 or not 0 < f < 10_000_000_000_000:
            raise _Bad("item")
        out.append(FreqEntry(int(f), mode, region, desc, src, bool(pref)))
    if r.p != len(raw) and raw[r.p:].strip(b"\x00)"):
        raise _Bad("trailing data")
    return out


def parse_variant(raw: bytes) -> Optional[list[FreqEntry]]:
    """The entries of a ``FrequencyItems`` variant; None if it does not parse."""
    for date_bytes in (4, 8):          # Qt 5 streams a QDate as 4 bytes here, Qt 6 as 8
        try:
            return _items(raw, date_bytes)
        except (_Bad, struct.error):
            continue
    return None


def parse_ini_text(text: str) -> Optional[list[FreqEntry]]:
    v = _ini_value(text)
    if v is None:
        return None
    return parse_variant(unescape_ini(v))


# ── reading the file (cached by modification time) ───────────────────────────

_cache: dict = {}


def read_entries(path: Path) -> Optional[list[FreqEntry]]:
    """Entries of WSJT-X's list in ``path`` (None: no file, no list, or an
    unknown layout).  Re-read whenever the file changes; never written."""
    p = Path(path)
    try:
        st = p.stat()
        key = (str(p), st.st_mtime_ns, st.st_size)
    except OSError:
        return None
    hit = _cache.get(str(p))
    if hit and hit[0] == key:
        return hit[1]
    try:
        entries = parse_ini_text(p.read_text(errors="replace"))
    except OSError:
        return None
    if entries is None:
        log.warning("WSJT-X frequency list in %s not understood; Pref flags not used", p)
    _cache[str(p)] = (key, entries)
    return entries


# ── the preferred dial ───────────────────────────────────────────────────────

def preferred_dial_mhz(entries: Optional[Sequence[FreqEntry]], mode: str, band: str,
                       near_mhz: float, band_of: Callable[[float], str]) -> Optional[float]:
    """The dial marked preferred (Pref) for ``mode`` on ``band``: the mode must
    match exactly ("ALL" entries never count).  Several preferred: the one
    nearest ``near_mhz`` (the last-used dial).  None when there is none."""
    if not entries:
        return None
    mode = (mode or "").upper()
    cands = [e for e in entries
             if e.preferred and e.mode.upper() == mode and band_of(e.freq_hz) == band]
    if not cands:
        return None
    best = min(cands, key=lambda e: (abs(e.mhz - near_mhz), e.freq_hz))
    return round(best.mhz, 6)
