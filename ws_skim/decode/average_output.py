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
"""Q65 / JT65 / JT4 decodes from the averaging hook into the normal output paths.

The router's :class:`~ws_skim.decode.decoder_router.RouterDecode` becomes a
:class:`SpotDecode` (an ``ft8_decode.Decode``), and
:func:`ws_skim.decode.ft8_engine.publish_decodes` sends it where FT8, FT4 and
MSK144 decodes go: the decode queue (decode list, Band Activity and the reporter
that sends WSJT-X UDP to WS Hub), and ``decodes.jsonl`` (Band Map).

Conventions, as WSJT-X does them:

* The Decode mode character is ``:`` for Q65, ``#`` for JT65 and ``$`` for
  JT4, and Status
  carries the mode name, the submode letter and the T/R period.
* The message field of a Q65 decode ends in jt9's flag, ``q`` + the a-priori
  type + the number of periods averaged when more than one (``q3``, ``q05``);
  JT65 has ``a1``..``a7`` for a-priori decodes.  The flag starts in column 38
  of the message field, after the ``?`` slot, as in WSJT-X.
* Audio offset: the dial is the 1 kHz step below the signal minus 1 kHz, so
  one region (one WS Hub instance) covers each kHz, with tone 0 at 1000 to
  2000 Hz.

Each message is reported once, at its newest decode (the router's rule).
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass

from . import modes as _modes
from .decoder_router import RouterDecode
from .ft8_decode import Decode

log = logging.getLogger(__name__)

#: Column (0-based) where WSJT-X puts a decode's flags in the message field.
FLAG_COLUMN = 38
#: Dial step, Hz, and the lowest audio offset of tone 0 above the dial.
DIAL_STEP_HZ = 1000.0
DIAL_AUDIO_MIN_HZ = 1000.0


@dataclass(frozen=True)
class SpotDecode(Decode):
    """A Q65 / JT65 / JT4 decode with what the queue, UDP and the log need.

    ``mode`` is the family (``"Q65"``, ``"JT65"``, ``"JT4"``) so every consumer that
    knows modes by name understands it; the submode and period are separate.
    """
    sub_mode: str = ""          # "A".."E" (Q65), "A".."C" (JT65), "A".."G" (JT4)
    period_s: float = 60.0
    averaged: bool = False      # the decode needed the multi-period average
    n_avg: int = 1              # periods in the average (1 = a single period)
    flags: str = ""             # WSJT-X flag text ("q3", "a2", "")

    def record_extra(self) -> dict:
        """Extra keys for the decode-queue record."""
        return {"sub_mode": self.sub_mode, "tr_period": int(self.period_s),
                "averaged": self.averaged, "n_avg": self.n_avg,
                "udp_flags": self.flags}


def flag_text(family: str, ap: int, n_avg: int) -> str:
    """jt9's trailing flag for a decode: Q65 ``q<ap>[<n>]``, JT65/JT4 ``a<ap>``."""
    if family == "Q65":
        return f"q{int(ap)}" + (str(int(n_avg)) if n_avg and n_avg > 1 else "")
    if ap:
        return f"a{int(ap)}"
    return ""


def udp_message(message: str, flags: str = "", low_confidence: bool = False) -> str:
    """The Decode message field as WSJT-X sends it: the message padded to
    column 36, a ``?`` slot, then the flags from column 38."""
    if not flags and not low_confidence:
        return message
    body = message.ljust(FLAG_COLUMN - 2)
    return body + ("?" if low_confidence else " ") + " " + flags


def split_dial(rf_hz: float) -> tuple[int, float]:
    """``(dial_hz, audio_hz)`` for a signal at ``rf_hz``: audio 1000..2000 Hz."""
    dial = math.floor((rf_hz - DIAL_AUDIO_MIN_HZ) / DIAL_STEP_HZ) * DIAL_STEP_HZ
    return int(dial), float(rf_hz - dial)


def to_decode(rd: RouterDecode, center_hz: float) -> SpotDecode | None:
    """The :class:`SpotDecode` for one router decode, or None without a
    candidate (nothing to place it on the band)."""
    c = rd.candidate
    if c is None or c.key is None:
        return None
    spec = _modes.get(rd.mode)
    rf = float(center_hz) + float(c.key) + float(rd.audio_hz)
    dial, audio = split_dial(rf)
    return SpotDecode(
        mode=spec.family, period_start_utc=float(rd.period_start_utc),
        snr_db=int(rd.snr_db), dt_s=float(rd.dt_s), audio_hz=audio,
        rf_hz=rf, dial_hz=float(dial), message=rd.message,
        ap_type=int(rd.ap), sub_mode=spec.submode, period_s=float(spec.period_s),
        averaged=bool(rd.averaged), n_avg=int(rd.n_avg),
        flags=flag_text(spec.family, rd.ap, rd.n_avg if rd.averaged else 1))


def publish(eng, decodes) -> int:
    """Send router decodes down the FT8 / MSK144 output path; returns how many."""
    from . import ft8_engine
    center_hz = float(getattr(eng, "center_freq_mhz", 0.0)) * 1e6
    out = []
    for rd in decodes:
        d = to_decode(rd, center_hz)
        if d is None:
            log.warning("[avg] decode %r has no candidate; not reported", rd.message)
            continue
        out.append(d)
    if out:
        ft8_engine.publish_decodes(eng, out)
    return len(out)
