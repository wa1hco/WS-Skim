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
"""The one mode table: timing, tones, bandwidth and jt9 flags per mode.

Every WSJT-X mode WS Skim knows about is one :class:`ModeSpec` row in
:data:`MODES`, keyed by its full name (``"FT8"``, ``"Q65-60B"``,
``"JT65A"``, ``"JT4G"`` ...).  Other modules read periods, tone spacing and
jt9 flags from here instead of keeping their own constants.

Numbers come from the WSJT-X sources (the fork wa1hco/wsjtx-inhibit):

- FT8: 79 symbols of 0.16 s, 8 tones at 6.25 Hz.
- FT4: 103 symbols of 0.048 s (+2 ramp), 4 tones at 20.833 Hz.
- MSK144: 2000 baud MSK, tones 1000 and 2000 Hz audio, 72 ms frames.
- Q65: 85 symbols, 65 tones (tone 0 is the sync tone); samples per symbol
  at 12 kHz are 1800/3600/7200 for 15/30/60 s (``q65_decode.f90``); tone
  spacing = baud x 2**submode (A..E).
- JT65: 126 symbols at 11025/4096 baud; sync tone plus 64 data tones
  starting 2 spacings up (``gen65.f90``), so 66 tone slots; spacing x1/x2/x4
  for A/B/C.
- JT4: 206 symbols at 4.375 baud, 4 tones; spacing x1,2,4,9,18,36,72 for
  A..G (``jt4sim.f90`` ``nch``).

jt9 flags are the fork's file-mode switches (``lib/jt9.f90``): ``-8`` FT8,
``-5`` FT4, ``-3`` Q65, ``-6`` JT65, ``-4`` JT4, ``-k`` MSK144 (fork only),
``-b`` submode letter, ``-p`` T/R seconds.

``can_average`` marks modes whose jt9 decoder averages over transmissions
(``-d`` bit 16).  Averages are kept per T/R sequence (even/odd period), which
jt9 reads from the WAV filename's UTC (tested 2026-11-27).

Which modes the app *offers* today is a separate, unchanged choice:
:data:`APP_MODES` / :data:`PERIOD_MODES` / :data:`DEFAULT_MODE`.
"""
from __future__ import annotations

from dataclasses import dataclass

#: jt9 averaging bit in ``-d`` (``ndepth``): Q65 ``iand(ndepth,16)``,
#: JT4 / JT65 the same bit.
JT9_AVERAGE_BIT = 16

AUDIO_FS = 12000


@dataclass(frozen=True)
class ModeSpec:
    name: str                 # full name, the table key ("Q65-60B")
    family: str               # "FT8", "FT4", "MSK144", "Q65", "JT65", "JT4"
    submode: str              # "" or a letter A..G
    period_s: float           # T/R period
    baud: float               # symbols per second
    tone_spacing_hz: float
    n_tones: int              # tone slots the signal can use
    n_symbols: int
    jt9_flag: str             # jt9 mode switch
    can_average: bool         # jt9 averages over transmissions (-d bit 16)
    nominal_start_s: float    # transmission start after the period start (DT = 0)
    udp_char: str             # WSJT-X Decode mode character
    #: Stations alternate even / odd T/R periods, so averaging (and any
    #: "same station" history) only combines periods of one parity.
    alternating: bool = True

    @property
    def bandwidth_hz(self) -> float:
        """Occupied bandwidth (tone slots x spacing; MSK144 nominal 2.4 kHz)."""
        if self.family == "MSK144":
            return 2400.0
        return self.n_tones * self.tone_spacing_hz

    @property
    def duration_s(self) -> float:
        return self.n_symbols / self.baud

    @property
    def default_tolerance_hz(self) -> int:
        """jt9 ``-F`` around a detector's tone-0 estimate."""
        if self.family == "Q65":
            return int(max(20, round(2 * self.tone_spacing_hz)))
        if self.family in ("JT65", "JT4"):
            return int(max(50, round(2 * self.tone_spacing_hz)))
        if self.family == "MSK144":
            return 100
        return 20

    def parity(self, period_start_utc: float) -> int:
        """0 = even, 1 = odd T/R sequence of the period starting at this UTC."""
        return int(round(period_start_utc / self.period_s)) % 2

    def jt9_mode_args(self) -> list[str]:
        """Mode, period and submode switches for jt9."""
        args = [self.jt9_flag, "-p", f"{self.period_s:g}"]
        if self.submode:
            args += ["-b", self.submode]
        return args


def _rows() -> dict[str, ModeSpec]:
    rows = [
        ModeSpec("FT8", "FT8", "", 15.0, 6.25, 6.25, 8, 79, "-8", False, 0.5, "~"),
        ModeSpec("FT4", "FT4", "", 7.5, 12000 / 576, 12000 / 576, 4, 103, "-5", False, 0.5, "+"),
        ModeSpec("MSK144", "MSK144", "", 15.0, 2000.0, 1000.0, 2, 144, "-k", False, 0.0, "&"),
    ]
    for period, nsps in ((15, 1800), (30, 3600), (60, 7200)):
        baud = AUDIO_FS / nsps
        for k, sub in enumerate("ABCDE"):
            rows.append(ModeSpec(f"Q65-{period}{sub}", "Q65", sub, float(period), baud,
                                 baud * 2 ** k, 65, 85, "-3", True,
                                 0.5 if period < 60 else 1.0, ":"))
    jt65_baud = 11025 / 4096
    for sub, mult in zip("ABC", (1, 2, 4)):
        rows.append(ModeSpec(f"JT65{sub}", "JT65", sub, 60.0, jt65_baud, jt65_baud * mult,
                             66, 126, "-6", True, 1.0, "#"))
    for sub, mult in zip("ABCDEFG", (1, 2, 4, 9, 18, 36, 72)):
        rows.append(ModeSpec(f"JT4{sub}", "JT4", sub, 60.0, 4.375, 4.375 * mult,
                             4, 206, "-4", True, 1.0, "$"))
    return {r.name: r for r in rows}


MODES: dict[str, ModeSpec] = _rows()

#: Modes the app offers today (Mode menu, settings).  Unchanged by the table.
APP_MODES = ("MSK144", "FT8", "FT4")
DEFAULT_MODE = "MSK144"
#: Period modes dispatched by ``ft8_engine``, in listing order.
PERIOD_MODES = ("FT8", "FT4")

#: WSJT-X Decode mode character per family (UDP).
FAMILY_UDP_CHAR = {m.family: m.udp_char for m in MODES.values()}


def get(name: str) -> ModeSpec:
    """The row for ``name`` (case-insensitive; ``"Q65-60a"`` works)."""
    key = str(name).strip().upper()
    if key in MODES:
        return MODES[key]
    raise KeyError(f"unknown mode {name!r}")


def jt9_flag(name: str) -> str:
    return get(name).jt9_flag


def averaging_modes() -> list[str]:
    return [m.name for m in MODES.values() if m.can_average]
