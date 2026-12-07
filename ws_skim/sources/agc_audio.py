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
"""Listen to WS Skim's slice audio (the same audio WSJT-X gets) to set the receive level.

The audio comes from the nDAX PipeWire source serving WS Skim's slice letter
(``flex.slice<X>.rx``), found the same way WSJT-X for WS Skim is set up
(skim_wsjtx.find_helpers).  It is only read, as one more listener: nothing
is re-routed and no volume is changed.  ``parec`` (or ``pw-record``) does
the reading and the resampling to 12 kHz mono.

Used by flexclient's receive-level setting (flexclient/agc_cal.py) through
``FlexDAXIQ.agc_audio_tap_factory``.  Without nDAX/PipeWire (Windows) there
is no tap and the fallback level (AGC off, 20) is used.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import threading
import time
from collections import deque

import numpy as np

log = logging.getLogger(__name__)

RATE = 12_000
_BYTES = 2                       # s16le mono


def _command(source: str) -> list[str] | None:
    parec = shutil.which("parec")
    if parec:
        return [parec, f"--device={source}", "--raw", f"--rate={RATE}", "--channels=1",
                "--format=s16le", "--latency-msec=100",
                "--client-name=WS Skim level check", "--stream-name=WS Skim level check"]
    pwrec = shutil.which("pw-record")
    if pwrec:
        return [pwrec, "--target", source, "--rate", str(RATE), "--channels", "1",
                "--format", "s16", "--raw", "-"]
    return None


class PipeWireTap:
    """Reads a PipeWire/Pulse source in the background; ``read(seconds)``
    returns the next ``seconds`` of audio from the moment it is called."""

    #: Give up on a read that brings no audio for this long (seconds).
    STALL_S = 3.0

    def __init__(self, source: str, cmd: list[str] | None = None, popen=subprocess.Popen):
        self.source = source
        cmd = cmd or _command(source)
        if not cmd:
            raise RuntimeError("neither parec nor pw-record is installed")
        self._proc = popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self._buf: deque = deque()
        self._n = 0
        self._lock = threading.Lock()
        self._got = threading.Condition(self._lock)
        self._closed = False
        self._thread = threading.Thread(target=self._pump, name="agc-audio-tap", daemon=True)
        self._thread.start()

    def _pump(self) -> None:
        out = self._proc.stdout
        while not self._closed:
            chunk = out.read(1200 * _BYTES)
            if not chunk:
                break
            x = np.frombuffer(chunk[: len(chunk) // _BYTES * _BYTES], dtype="<i2")
            with self._got:
                self._buf.append(x.astype(np.float32) / 32768.0)
                self._n += x.size
                while self._n > RATE * 30:            # keep at most 30 s
                    self._n -= self._buf.popleft().size
                self._got.notify_all()
        with self._got:
            self._closed = True
            self._got.notify_all()

    def read(self, seconds: float):
        want = int(round(float(seconds) * RATE))
        with self._got:
            self._buf.clear()
            self._n = 0
            if want <= 0:
                return np.zeros(0, dtype=np.float32)
            last, last_n = time.monotonic(), 0
            while self._n < want and not self._closed:
                self._got.wait(timeout=0.5)
                if self._n != last_n:
                    last, last_n = time.monotonic(), self._n
                elif time.monotonic() - last > self.STALL_S:
                    return None
            if self._n < want:
                return None
            x = np.concatenate(list(self._buf))[:want]
        return x

    def close(self) -> None:
        self._closed = True
        try:
            self._proc.terminate()
            self._proc.wait(timeout=2)
        except Exception:
            try:
                self._proc.kill()
            except Exception:
                pass


def tap_for_letter(letter: str):
    """A tap on the nDAX audio of slice ``letter``, or None if there is none."""
    from ..wsjtx import skim_wsjtx
    h = skim_wsjtx.find_helpers(letter)
    if not h.rx_source:
        log.info("No nDAX audio found for slice %s; using AGC off and level 20", letter)
        return None
    if _command(h.rx_source) is None:
        log.info("parec / pw-record not installed; using AGC off and level 20")
        return None
    log.info("Measuring the receive level on %s (slice %s)", h.rx_source, letter)
    return PipeWireTap(h.rx_source)
