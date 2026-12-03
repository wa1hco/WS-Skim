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
"""Plan for KiwiSDR receive slots: enable, band and mode, frequency.

The KiwiSDR window shows one row per slot, up to the Kiwi's users_max
(8 on a KiwiSDR 2 in the usual 8-channel mode).  This module is that
window's model.  It has no Qt dependency and does not talk to the radio.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .kiwi_source import (
    DEFAULT_AGC,
    DEFAULT_HOST,
    DEFAULT_MAN_GAIN,
    DEFAULT_PORT,
    clamp_man_gain,
)

MAX_SLOTS = 8
MIN_FREQ_MHZ = 0.01
MAX_FREQ_MHZ = 30.0
TOO_BUSY_MESSAGE = "All receive channels are in use."
FREQ_RANGE_MESSAGE = "Frequency must be between 0.01 and 30 MHz."
CUSTOM_LABEL = "Custom"

# WSJT-X default USB dials on HF.  A stock Kiwi does not cover 6 m or VHF.
# (label, mode, band, freq_mhz)
STANDARD_DIALS: tuple[tuple[str, str, str, float], ...] = (
    ("160m FT8", "FT8", "160m", 1.840),
    ("80m FT8", "FT8", "80m", 3.573),
    ("60m FT8", "FT8", "60m", 5.357),
    ("40m FT8", "FT8", "40m", 7.074),
    ("30m FT8", "FT8", "30m", 10.136),
    ("20m FT8", "FT8", "20m", 14.074),
    ("17m FT8", "FT8", "17m", 18.100),
    ("15m FT8", "FT8", "15m", 21.074),
    ("12m FT8", "FT8", "12m", 24.915),
    ("10m FT8", "FT8", "10m", 28.074),
    ("80m FT4", "FT4", "80m", 3.575),
    ("40m FT4", "FT4", "40m", 7.0475),
    ("30m FT4", "FT4", "30m", 10.140),
    ("20m FT4", "FT4", "20m", 14.080),
    ("17m FT4", "FT4", "17m", 18.104),
    ("15m FT4", "FT4", "15m", 21.140),
    ("12m FT4", "FT4", "12m", 24.919),
    ("10m FT4", "FT4", "10m", 28.180),
)

# A Kiwi slot hears about 12 kHz.  FT8 and FT4 sub-bands run from the dial
# plus 0.2 kHz to the dial plus 3 kHz.  Where the FT8 and FT4 sub-bands of a
# band fit together inside FIT_KHZ, the slot is centred between them; where
# they are too far apart (40, 15 and 10 m) it is centred on FT8 alone.
SUBBAND_LOW_KHZ = 0.2
SUBBAND_HIGH_KHZ = 3.0
FIT_KHZ = 9.5


def _centred_dials() -> tuple[tuple[str, str, str, float], ...]:
    ft8 = {b: f for _l, m, b, f in STANDARD_DIALS if m == "FT8"}
    ft4 = {b: f for _l, m, b, f in STANDARD_DIALS if m == "FT4"}
    out = []
    for band, d8 in ft8.items():
        lo = d8 + SUBBAND_LOW_KHZ / 1000.0
        hi = d8 + SUBBAND_HIGH_KHZ / 1000.0
        d4 = ft4.get(band)
        if d4 is not None:
            lo2 = min(lo, d4 + SUBBAND_LOW_KHZ / 1000.0)
            hi2 = max(hi, d4 + SUBBAND_HIGH_KHZ / 1000.0)
            if (hi2 - lo2) * 1000.0 <= FIT_KHZ:
                lo, hi = lo2, hi2
        out.append((f"{band} centred", "FT8", band, round((lo + hi) / 2.0, 4)))
    return tuple(out)


#: ``(label, mode, band, centre_mhz)``: the Kiwi tuned so the band's FT8
#: (and, where it fits, FT4) sub-band sits in the middle of the 12 kHz view.
CENTRED_DIALS: tuple[tuple[str, str, str, float], ...] = _centred_dials()
_BAND_DIAL = {b: f for _l, m, b, f in STANDARD_DIALS if m == "FT8"}
PICKER_DIALS = CENTRED_DIALS + STANDARD_DIALS

# First eight HF bands, one per row, all off until the operator enables them.
DEFAULT_SLOT_LABELS: tuple[str, ...] = (
    "80m centred", "40m centred", "30m centred", "20m centred",
    "17m centred", "15m centred", "12m centred", "10m centred",
)

PRESET_LABELS: tuple[str, ...] = tuple(label for label, _m, _b, _f in PICKER_DIALS) + (CUSTOM_LABEL,)

#: Saved plans from before slots were centred hold plain FT8 dials.
PLAN_LAYOUT = 2
CAPACITY_FULL_MESSAGE = ("The Kiwi has no free channel.  Turn another slot "
                         "off, or close a browser tab using the Kiwi.")

__all__ = (
    "MAX_SLOTS",
    "MIN_FREQ_MHZ",
    "MAX_FREQ_MHZ",
    "TOO_BUSY_MESSAGE",
    "FREQ_RANGE_MESSAGE",
    "CUSTOM_LABEL",
    "STANDARD_DIALS",
    "CENTRED_DIALS",
    "PICKER_DIALS",
    "DEFAULT_SLOT_LABELS",
    "dial_near",
    "PRESET_LABELS",
    "KiwiSlot",
    "KiwiSlotPlan",
    "SlotAction",
    "dial_for",
    "preset_for_freq",
    "parse_kiwi_status",
    "fetch_kiwi_status",
)


def dial_for(label: str) -> tuple[str, str, float] | None:
    """Return ``(mode, band, freq_mhz)`` for a standard picker label."""
    for name, mode, band, freq in PICKER_DIALS:
        if name == label:
            return mode, band, freq
    return None


def dial_near(freq_mhz: float) -> float:
    """The standard FT8 dial a slot centred at ``freq_mhz`` is listening to.

    The decoder needs the dial (not the centre) to place FT8 and FT4
    sub-bands.  A centre exactly on a standard dial is that dial; one more
    than 8 kHz from every standard FT8 dial is its own dial.
    """
    for _label, _mode, _band, dial in STANDARD_DIALS:
        if abs(float(freq_mhz) - dial) < 1e-6:
            return dial                      # tuned exactly to a dial
    best, gap = float(freq_mhz), 8.0
    for dial in _BAND_DIAL.values():
        d = abs(float(freq_mhz) - dial) * 1000.0
        if d <= gap:
            best, gap = dial, d
    return best


def preset_for_freq(freq_mhz: float, mode: str | None = None) -> str:
    """The standard picker label for ``freq_mhz``, or ``Custom``."""
    for name, pmode, _band, freq in PICKER_DIALS:
        if abs(freq - freq_mhz) < 1e-6 and (mode is None or pmode == mode):
            return name
    if mode is not None:
        return preset_for_freq(freq_mhz, mode=None)
    return CUSTOM_LABEL


def _default_slot(index: int) -> "KiwiSlot":
    label = DEFAULT_SLOT_LABELS[index % len(DEFAULT_SLOT_LABELS)]
    mode, band, freq = dial_for(label)
    return KiwiSlot(enabled=False, mode=mode, band=band, freq_mhz=freq)


def _clamp_users_max(n: int) -> int:
    try:
        n = int(n)
    except (TypeError, ValueError):
        n = MAX_SLOTS
    return max(1, min(MAX_SLOTS, n))


@dataclass
class KiwiSlot:
    """One receive slot the operator can enable and tune."""

    enabled: bool = False
    mode: str = "FT8"
    band: str = "40m"
    freq_mhz: float = 7.074
    status: str = "off"
    message: str = ""

    def preset_label(self) -> str:
        return preset_for_freq(self.freq_mhz, self.mode)

    def to_dict(self) -> dict:
        # Status and message are live only; they are not saved.
        return {
            "enabled": bool(self.enabled),
            "mode": self.mode,
            "band": self.band,
            "freq_mhz": float(self.freq_mhz),
        }

    @classmethod
    def from_dict(cls, data: dict | None, *, index: int = 0) -> "KiwiSlot":
        slot = _default_slot(index)
        if not isinstance(data, dict):
            return slot
        if "freq_mhz" in data:
            try:
                freq = float(data["freq_mhz"])
            except (TypeError, ValueError):
                freq = slot.freq_mhz
            if MIN_FREQ_MHZ <= freq <= MAX_FREQ_MHZ:
                slot.freq_mhz = freq
        if data.get("mode"):
            slot.mode = str(data["mode"])
        if data.get("band"):
            slot.band = str(data["band"])
        # If a saved frequency matches a standard dial, prefer that label's band/mode.
        label = preset_for_freq(slot.freq_mhz, slot.mode)
        if label != CUSTOM_LABEL:
            mode, band, freq = dial_for(label)
            slot.mode, slot.band, slot.freq_mhz = mode, band, freq
        slot.enabled = bool(data.get("enabled", False))
        return slot


@dataclass(frozen=True)
class SlotAction:
    """A start, stop or retune the runtime should apply to a live slot."""

    op: str
    index: int
    freq_mhz: float = 0.0


@dataclass
class KiwiSlotPlan:
    """Host settings plus up to :data:`MAX_SLOTS` receive-slot rows."""

    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    password: str = ""
    tlimit_password: str = ""
    #: AGC is off by default so a strong signal does not pull the noise down.
    agc: bool = DEFAULT_AGC
    man_gain: int = DEFAULT_MAN_GAIN
    users_max: int = MAX_SLOTS
    slots: list[KiwiSlot] = field(default_factory=list)
    #: Everyone on the Kiwi now (browser tabs, other programs and WS Skim),
    #: from its /status page; None until it has been read.
    users: int | None = None

    def __post_init__(self) -> None:
        self.host = (self.host or DEFAULT_HOST).strip() or DEFAULT_HOST
        try:
            self.port = int(self.port or DEFAULT_PORT)
        except (TypeError, ValueError):
            self.port = DEFAULT_PORT
        if not 1 <= self.port <= 65535:
            self.port = DEFAULT_PORT
        self.users_max = _clamp_users_max(self.users_max)
        self.agc = bool(self.agc)
        self.man_gain = clamp_man_gain(self.man_gain)
        slots = list(self.slots) if self.slots else []
        while len(slots) < MAX_SLOTS:
            slots.append(_default_slot(len(slots)))
        self.slots = slots[:MAX_SLOTS]

    def set_users_max(self, n: int) -> None:
        """Show this many rows.  Hidden slots keep their saved settings."""
        self.users_max = _clamp_users_max(n)

    def visible_slots(self) -> list[KiwiSlot]:
        return self.slots[: self.users_max]

    # Channels -------------------------------------------------------------
    def set_users(self, users: int | None) -> None:
        """Record how many users the Kiwi reports (all of them, ours included)."""
        if users is None:
            self.users = None
            return
        try:
            self.users = max(0, int(users))
        except (TypeError, ValueError):
            self.users = None

    def live_count(self) -> int:
        """Slots of ours that hold a channel on the Kiwi right now."""
        return sum(1 for s in self.visible_slots()
                   if s.enabled and s.status in ("receiving", "connecting"))

    def others(self) -> int:
        """Channels used by someone other than WS Skim (0 if unknown)."""
        if self.users is None:
            return 0
        return max(0, self.users - self.live_count())

    def capacity(self) -> int:
        """How many slots WS Skim may run: the Kiwi's channels minus other users'."""
        return max(0, self.users_max - self.others())

    def free_slots(self) -> int:
        """Slots that can still be turned on."""
        return max(0, self.capacity() - len(self.enabled_indices()))

    def load_text(self) -> str:
        """One line for the window: who is using the Kiwi's channels."""
        if self.users is None:
            return f"This Kiwi has {self.users_max} receive channels."
        ours = self.live_count()
        return (f"This Kiwi has {self.users_max} receive channels: "
                f"{self.users} in use ({ours} by WS Skim, {self.others()} by others), "
                f"{self.free_slots()} free for WS Skim.")

    def busy_message(self) -> str:
        if self.users is None:
            return TOO_BUSY_MESSAGE
        return f"Kiwi full ({self.users} of {self.users_max} in use)"

    def _slot(self, index: int) -> KiwiSlot | None:
        if 0 <= index < MAX_SLOTS:
            return self.slots[index]
        return None

    def set_enabled(self, index: int, enabled: bool) -> bool:
        """Turn a slot on or off.  Turning one on is refused (returns False)
        when the Kiwi has no free channel for it."""
        slot = self._slot(index)
        if slot is None:
            return False
        if enabled and not slot.enabled:
            if len(self.enabled_indices()) >= self.capacity():
                slot.message = (self.busy_message() + ".  " + CAPACITY_FULL_MESSAGE
                                if self.users is not None else CAPACITY_FULL_MESSAGE)
                return False
        slot.enabled = bool(enabled)
        if not slot.enabled:
            slot.status = "off"
            slot.message = ""
        elif slot.message in (CAPACITY_FULL_MESSAGE,) or slot.message.startswith("Kiwi full"):
            slot.message = ""
        return True

    def set_preset(self, index: int, label: str) -> None:
        """Fill the standard FT8 or FT4 dial for ``label``."""
        slot = self._slot(index)
        found = dial_for(label)
        if slot is None or found is None:
            return
        slot.mode, slot.band, slot.freq_mhz = found
        if slot.message == FREQ_RANGE_MESSAGE:
            slot.message = ""

    def set_freq_mhz(self, index: int, freq_mhz: float) -> bool:
        """Set a typed frequency.  Returns False if it is out of range."""
        slot = self._slot(index)
        if slot is None:
            return False
        try:
            freq = float(freq_mhz)
        except (TypeError, ValueError):
            slot.message = FREQ_RANGE_MESSAGE
            return False
        if not MIN_FREQ_MHZ <= freq <= MAX_FREQ_MHZ:
            slot.message = FREQ_RANGE_MESSAGE
            return False
        slot.freq_mhz = freq
        label = preset_for_freq(freq)
        if label != CUSTOM_LABEL:
            mode, band, matched = dial_for(label)
            slot.mode, slot.band, slot.freq_mhz = mode, band, matched
        else:
            # Keep the last mode so a later standard-dial match can use it.
            pass
        if slot.message == FREQ_RANGE_MESSAGE:
            slot.message = ""
        return True

    def mark_too_busy(self, index: int) -> None:
        slot = self._slot(index)
        if slot is None:
            return
        slot.status = "error"
        slot.message = self.busy_message()

    def mark_no_answer(self, index: int, message: str = "") -> None:
        """The Kiwi took the connection but never answered.  A full Kiwi is
        the usual reason, so say so when its numbers agree."""
        slot = self._slot(index)
        if slot is None:
            return
        slot.status = "error"
        if self.users is not None and self.users >= self.users_max:
            slot.message = self.busy_message()
        elif self.users is not None:
            slot.message = ("%s  (%d of %d in use)"
                            % (message or "The KiwiSDR did not answer.",
                               self.users, self.users_max))
        else:
            slot.message = message or "The KiwiSDR did not answer."

    def apply_status(self, info: dict) -> None:
        """Take ``users_max`` and ``users`` from :func:`parse_kiwi_status`."""
        if info.get("users_max"):
            self.set_users_max(info["users_max"])
        if "users" in info:
            self.set_users(info["users"])

    def mark_connecting(self, index: int) -> None:
        slot = self._slot(index)
        if slot is None:
            return
        slot.status = "connecting"
        slot.message = ""

    def mark_receiving(self, index: int) -> None:
        slot = self._slot(index)
        if slot is None:
            return
        slot.status = "receiving"
        slot.message = ""

    def mark_off(self, index: int) -> None:
        slot = self._slot(index)
        if slot is None:
            return
        slot.status = "off"
        slot.message = ""

    def mark_error(self, index: int, message: str) -> None:
        slot = self._slot(index)
        if slot is None:
            return
        slot.status = "error"
        slot.message = message or "The KiwiSDR could not be reached."

    def enabled_indices(self) -> list[int]:
        return [i for i, s in enumerate(self.visible_slots()) if s.enabled]

    def primary_index(self) -> int | None:
        """The first enabled visible slot, which feeds the main decoder."""
        enabled = self.enabled_indices()
        return enabled[0] if enabled else None

    def reconcile(self, running: dict[int, float] | None = None) -> list[SlotAction]:
        """Return start, stop and retune actions to match this plan.

        ``running`` maps a live slot index to the frequency it is tuned to.
        Slots past ``users_max`` are stopped even if they were left enabled.
        """
        running = dict(running or {})
        actions: list[SlotAction] = []
        wanted = set(self.enabled_indices())
        for index in range(MAX_SLOTS):
            slot = self.slots[index]
            is_wanted = index in wanted
            is_running = index in running
            if is_wanted and not is_running:
                actions.append(SlotAction("start", index, slot.freq_mhz))
            elif not is_wanted and is_running:
                actions.append(SlotAction("stop", index, running[index]))
            elif is_wanted and is_running:
                if abs(float(running[index]) - slot.freq_mhz) > 1e-6:
                    actions.append(SlotAction("retune", index, slot.freq_mhz))
        return actions

    def to_dict(self) -> dict:
        return {
            "host": self.host,
            "port": int(self.port),
            "users_max": int(self.users_max),
            "layout": PLAN_LAYOUT,
            "agc": bool(self.agc),
            "man_gain": int(self.man_gain),
            "slots": [s.to_dict() for s in self.slots],
        }

    @classmethod
    def from_dict(cls, data: dict | None) -> "KiwiSlotPlan":
        if not isinstance(data, dict):
            return cls()
        slots_data = data.get("slots") or []
        slots = [KiwiSlot.from_dict(item, index=i) for i, item in enumerate(slots_data)]
        try:
            layout = int(data.get("layout", 1))
        except (TypeError, ValueError):
            layout = 1
        if layout < PLAN_LAYOUT:
            # Plain FT8 dials from an older version become the centred slot
            # for that band, so the whole FT8 (and FT4) sub-band is in view.
            for slot in slots:
                label = preset_for_freq(slot.freq_mhz, "FT8")
                if label.endswith(" FT8") and slot.mode == "FT8":
                    centred = dial_for(label.replace(" FT8", " centred"))
                    if centred is not None:
                        slot.mode, slot.band, slot.freq_mhz = centred
        if "agc" in data:
            agc = bool(data.get("agc"))
        else:
            agc = DEFAULT_AGC
        return cls(
            host=str(data.get("host") or DEFAULT_HOST),
            port=data.get("port", DEFAULT_PORT),
            password=str(data.get("password") or ""),
            tlimit_password=str(data.get("tlimit_password") or ""),
            agc=agc,
            man_gain=data.get("man_gain", DEFAULT_MAN_GAIN),
            users_max=data.get("users_max", MAX_SLOTS),
            slots=slots,
        )


def parse_kiwi_status(text: str) -> dict:
    """Read ``users_max``, ``users`` and ``mode`` from a Kiwi ``/status`` body."""
    out: dict = {}
    for raw in (text or "").replace(";", "\n").splitlines():
        line = raw.strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if key == "users_max":
            try:
                out["users_max"] = max(1, min(MAX_SLOTS, int(value)))
            except ValueError:
                pass
        elif key == "users":
            # "1" or "1/8"
            try:
                out["users"] = int(value.split("/", 1)[0])
            except ValueError:
                pass
        elif key == "mode":
            out["mode"] = value
    if "users_max" not in out:
        mode = str(out.get("mode") or "")
        # e.g. rx8.wf3 → 8 receive slots
        if mode.startswith("rx"):
            digits = []
            for ch in mode[2:]:
                if ch.isdigit():
                    digits.append(ch)
                else:
                    break
            if digits:
                out["users_max"] = max(1, min(MAX_SLOTS, int("".join(digits))))
    return out


def fetch_kiwi_status(host: str, port: int, timeout: float = 2.0) -> dict:
    """Read the Kiwi's ``/status`` page (it does not take a channel).

    Returns ``{}`` when the Kiwi cannot be reached.
    """
    from urllib.request import urlopen
    try:
        with urlopen(f"http://{host}:{int(port)}/status", timeout=timeout) as resp:
            return parse_kiwi_status(resp.read().decode("utf-8", "replace"))
    except Exception:
        return {}
