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
"""Keep WS Skim's own Flex slice on the home dial while WSJT-X for WS Skim runs.

WSJT-X for WS Skim follows the slice through CAT (nCAT, localhost:4533), but
it can also move the slice: on start-up it applies its own frequency list, and
on Dec 7, 2026 it jumped to 7.052 (a list entry set for "ALL" modes) two
milliseconds after reporting 7.074, pulling the slice with it.  Whenever its
Status message reports a dial more than ``TOLERANCE_HZ`` from where the slice
should be, the slice is tuned back (``slice tune <our slice>``, only ours), and
WSJT-X follows it back within its poll.  Also once ``UP_DELAY_S`` after
WSJT-X comes up, to cover that start-up race.

Left alone: a click-to-work hold (the slice is on a station's dial on
purpose), Enable Tx on, a transmission in progress, and when WSJT-X is in
a mode WS Skim does not park (MSK144, JT65, and anything but FT8 or FT4).
For FT8 and FT4 the target is that mode's Pref (preferred) frequency, not
whatever mode WS Skim itself is decoding.  Never loops: at least
``MIN_INTERVAL_S`` between tunes, and ``MAX_TRIES`` tunes in a row that did
not bring WSJT-X home end with a logged warning and no more tuning until it
reports the home dial or ``RESET_S`` has passed.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable

log = logging.getLogger("ws_skim.sources.slice_keeper")

TOLERANCE_HZ = 500.0
UP_DELAY_S = 1.5
MIN_INTERVAL_S = 1.0
MAX_TRIES = 3
RESET_S = 60.0


class SliceKeeper:
    def __init__(self, clock: Callable[[], float] = time.monotonic,
                 timer=threading.Timer):
        self._clock = clock
        self._timer = timer
        self._lock = threading.Lock()
        self.tries = 0
        self.last_try = -1e9
        self.gave_up = False
        self._pending = False
        self._run_lock = threading.Lock()

    # ── events ──────────────────────────────────────────────────────────
    def on_dial(self, app, dial_hz: int, mode: str = "") -> str:
        """WSJT-X for WS Skim reported ``dial_hz`` in ``mode``.  Returns what was done."""
        return self._check(app, int(dial_hz or 0), "WSJT-X moved the slice to "
                           f"{int(dial_hz or 0) / 1e6:.6f}", mode=mode)

    def on_up(self, app) -> None:
        """WSJT-X for WS Skim just came up: look once more shortly after."""
        self._later(app, UP_DELAY_S, "after WSJT-X came up")

    # ── internals ───────────────────────────────────────────────────────
    def _later(self, app, delay: float, why: str) -> None:
        with self._lock:
            if self._pending:
                return
            self._pending = True

        def run():
            with self._lock:
                self._pending = False
            lk = getattr(app, "_skim_link", None)
            st = (getattr(lk, "status", None) or {}) if lk is not None else {}
            dial = int(st.get("dial_frequency") or 0)
            try:
                self._check(app, dial, why, mode=st.get("mode") or "")
            except Exception:
                log.exception("slice keeper check failed")

        t = self._timer(delay, run)
        try:
            t.daemon = True
        except Exception:
            pass
        t.start()

    def _check(self, app, dial_hz: int, why: str, timed: bool = False, mode: str = "") -> str:
        with self._run_lock:
            return self._check_locked(app, dial_hz, why, mode)

    def _wsjtx_mode(self, app, mode: str) -> str:
        m = str(mode or "").upper()
        if m:
            return m
        lk = getattr(app, "_skim_link", None)
        return str(((getattr(lk, "status", None) or {}).get("mode")) or "").upper()

    def _home_for_mode(self, owned, mode: str, near_mhz: float):
        """The Pref (preferred) dial for WSJT-X's mode, else the stored home."""
        from . import flex_pan
        pref = flex_pan.preferred_dial_mhz(mode, near_mhz or 0)
        return pref if pref is not None else owned.home_dial_mhz

    def _check_locked(self, app, dial_hz: int, why: str, mode: str = "") -> str:
        rc = getattr(app, "radio_client", None)
        owned = getattr(rc, "owned", None) if rc is not None else None
        if owned is None:
            return "no slice"
        if owned.slice_hold_mhz is not None:
            return "hold"                      # click-to-work: the dial is where it should be
        lk = getattr(app, "_skim_link", None)
        busy = lk.busy_reason() if lk is not None else ""
        if busy:
            log.info("Not re-tuning WS Skim's slice: WSJT-X for WS Skim is busy (Enable Tx on "
                     "or transmitting)")
            return "busy"
        reported = self._wsjtx_mode(app, mode)
        if reported not in ("FT8", "FT4"):
            if reported:
                log.info("WSJT-X for WS Skim is in %s; leaving WS Skim's slice where it is "
                         "(it is only put back on the Pref dial for FT8 and FT4)", reported)
            return "other mode"
        centre = owned.target_center_mhz
        near = (dial_hz / 1e6) if dial_hz else (owned.home_dial_mhz or centre or 0)
        home = self._home_for_mode(owned, reported, near)
        if centre is None or home is None or not owned.is_our_slice():
            return "no target"
        if abs(home - centre) * 1000.0 > owned.HOLD_MAX_OFFSET_KHZ:
            return "no target"
        target = round(float(home), 6)
        now = self._clock()
        if dial_hz and abs(dial_hz - target * 1e6) <= TOLERANCE_HZ:
            self.tries = 0
            self.gave_up = False
            return "home"
        if self.tries and now - self.last_try > RESET_S:
            self.tries = 0
            self.gave_up = False
        if self.gave_up or self.tries >= MAX_TRIES:
            if not self.gave_up:
                self.gave_up = True
                log.warning("WSJT-X for WS Skim keeps leaving %.6f MHz (now %s); WS Skim's slice "
                            "is not re-tuned again until it reports that dial", target,
                            f"{dial_hz / 1e6:.6f}" if dial_hz else "unknown")
            return "gave up"
        if now - self.last_try < MIN_INTERVAL_S:
            self._later(app, MIN_INTERVAL_S, "rechecking after a recent tune")
            return "rate limited"
        self.tries += 1
        self.last_try = now
        log.info("%s (%s); putting WS Skim's slice back on %.6f MHz (try %d of %d)", why,
                 f"WSJT-X dial {dial_hz / 1e6:.6f}" if dial_hz else "WSJT-X dial unknown",
                 target, self.tries, MAX_TRIES)
        return "tuned" if owned._tune_slice(target, "WSJT-X for WS Skim moved off the dial") else "not tuned"


def keeper(app) -> SliceKeeper:
    k = getattr(app, "_slice_keeper", None)
    if k is None:
        k = SliceKeeper()
        app._slice_keeper = k
    return k
