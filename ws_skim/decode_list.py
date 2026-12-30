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

"""In-memory list of recent decodes.

``engine.decode_panel`` is a :class:`DecodeList`: the main window's decode
rates (decodes per minute) and the saved-burst history read from it.
The call roster itself belongs to WS Hub.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

MAX_DECODES = 2000


@dataclass
class DecodeRecord:
    epoch: float
    utc_time: str
    mode: str
    radio_khz: float
    df_hz: int | None
    message: str
    snr: int | None = None
    theta_deg: float | None = None
    wav_path: str | None = None


class DecodeList:
    """Headless list of recent decodes.

    ``engine.decode_panel`` is this object: ``add_decode``, ``recent_count``,
    ``clear``, and a no-op ``recolor`` so the 15 s age timer stays harmless.
    """

    def __init__(self, max_rows: int = MAX_DECODES):
        self._rows: list[DecodeRecord] = []
        self.max_rows = max_rows

    def __len__(self):
        return len(self._rows)

    def add_decode(self, *, epoch: float, utc_time: str, mode: str, radio_khz: float,
                   df_hz: int | None = None, message: str, snr: int | None = None,
                   theta_deg: float | None = None, wav_path: str | None = None,
                   now: float | None = None, observe: bool = True) -> DecodeRecord:  # noqa: ARG002
        """Add one decode to the history (bounded by ``max_rows``).

        ``now`` and ``observe`` are accepted for callers that restored
        history from ``decodes.jsonl`` at start-up.
        """
        rec = DecodeRecord(
            epoch=float(epoch), utc_time=str(utc_time or ""), mode=str(mode or ""),
            radio_khz=float(radio_khz or 0.0), df_hz=df_hz, message=str(message or ""),
            snr=int(snr) if snr is not None else None,
            theta_deg=theta_deg, wav_path=wav_path,
        )
        self._rows.append(rec)
        overflow = len(self._rows) - self.max_rows
        if overflow > 0:
            del self._rows[:overflow]
        return rec

    def recent_count(self, seconds: float, mode: str | None = None,
                     now: float | None = None) -> int:
        now = time.time() if now is None else float(now)
        n = 0
        for rec in self._rows:
            if now - rec.epoch > seconds:
                continue
            if mode is not None and rec.mode != mode:
                continue
            n += 1
        return n

    def clear(self) -> None:
        self._rows.clear()

    def recolor(self, now: float | None = None) -> None:  # noqa: ARG002
        return

    def records(self) -> list[DecodeRecord]:
        return list(self._rows)


def add_queue_record(panel: DecodeList, result: dict, calling_freq_mhz: float) -> DecodeRecord:
    """Add one decoded record from ``engine._decode_queue``."""
    from ws_skim.gui.band_activity.detections import record_time

    mode = str(result.get("mode") or "MSK144")
    radio_khz = float(result.get("radio_khz", 0.0) or 0.0)
    if mode == "MSK144" or result.get("audio_hz") is None:
        df = int(round((radio_khz - float(calling_freq_mhz) * 1000.0) * 1000.0))
    else:
        df = int(round(float(result["audio_hz"])))
    epoch = record_time(result)
    snr = result.get("jt9_snr")
    utc = str(result.get("utc_time") or time.strftime("%H:%M:%S", time.gmtime(epoch)))
    return panel.add_decode(
        epoch=epoch, utc_time=utc, mode=mode, radio_khz=radio_khz, df_hz=df,
        message=str(result.get("message") or "?"),
        snr=int(snr) if snr is not None else None,
        theta_deg=result.get("theta_deg"), wav_path=result.get("wav_path"),
    )
