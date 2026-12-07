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
"""A radio-agnostic description of the wideband stream that feeds WS Skim.

Every source is reduced to a centre frequency, a bandwidth, who owns those
(``follow`` if the radio or operator sets them, ``control`` if WS Skim does)
and a small set of capabilities.  Click-to-work uses this to decide whether
a station is on the same band as the transceiver; it never retunes the
stream itself.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from ..wsjtx import wsjtx_udp as wu

FOLLOW = "follow"
CONTROL = "control"

#: Fraction of the sample rate treated as usable either side of centre
#: (keeps the edges, where the filter rolls off, out of the span).
COVER_FRACTION = 0.45


@dataclass(frozen=True)
class Capabilities:
    can_set_centre: bool = False
    can_set_rate: bool = False
    allowed_rates: tuple[int, ...] = ()
    streams: int = 1
    follows_transceiver: bool = False
    timestamps: str = "wall"          # "vita", "uhd", "gps" or "wall"
    # True when this stream is not the transceiver (e.g. a KiwiSDR).
    # Click-to-work then uses only the hamlib / WSJT-X band, not this span.
    separate_from_transceiver: bool = False


@dataclass(frozen=True)
class StreamState:
    centre_hz: int
    bandwidth_hz: int
    control: str
    capabilities: Capabilities = field(default_factory=Capabilities)
    source: str = ""

    @property
    def span_lo_hz(self) -> int:
        return int(self.centre_hz - COVER_FRACTION * self.bandwidth_hz)

    @property
    def span_hi_hz(self) -> int:
        return int(self.centre_hz + COVER_FRACTION * self.bandwidth_hz)

    def covers_hz(self, freq_hz: int) -> bool:
        """True if ``freq_hz`` sits inside the usable IQ span."""
        hz = int(freq_hz)
        return self.span_lo_hz <= hz <= self.span_hi_hz

    def covers_band(self, freq_hz: int) -> bool:
        """True if the usable span overlaps the amateur band of ``freq_hz``."""
        lo, hi = _band_range(freq_hz)
        if lo is None:
            return False
        return self.span_lo_hz <= hi and self.span_hi_hz >= lo


def same_band(a_hz: int, b_hz: int) -> bool:
    """True when both frequencies are in the same named amateur band."""
    a, b = wu.band_label(a_hz), wu.band_label(b_hz)
    return bool(a and b and a != "?" and a == b)


def _band_range(freq_hz: int) -> tuple[int, int] | tuple[None, None]:
    hz = int(freq_hz or 0)
    edges = list(wu._BANDS)
    lo = None
    for low, _name in edges:
        if hz >= low:
            lo = low
        else:
            return (lo, low - 1) if lo is not None else (None, None)
    if lo is None:
        return (None, None)
    return (lo, lo * 2)


def _mhz_to_hz(value) -> int | None:
    if value is None:
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if v <= 0:
        return None
    # Values already in Hz are much larger than any ham band in MHz.
    return int(round(v if v > 10000 else v * 1e6))


def _rate_of(obj) -> int | None:
    for name in ("sample_rate", "target_rate", "dev_sample_rate"):
        raw = getattr(obj, name, None)
        if raw:
            try:
                rate = int(raw)
            except (TypeError, ValueError):
                continue
            if rate > 0:
                return rate
    return None


def _centre_of(obj) -> int | None:
    dax = getattr(obj, "_dax_setup", None)
    if dax is not None:
        hz = _mhz_to_hz(getattr(dax, "pan_frequency_mhz", None))
        if hz:
            return hz
    for name in ("center_freq_mhz_actual", "center_freq_mhz",
                 "calling_freq_mhz", "pan_center_mhz"):
        hz = _mhz_to_hz(getattr(obj, name, None))
        if hz:
            return hz
    return None


def classify(source_mode: str, obj=None) -> tuple[str, Capabilities]:
    """``(control, capabilities)`` for a named source kind."""
    mode = (source_mode or "").strip().lower()
    own_pan = bool(obj is not None and getattr(obj, "own_pan", False))
    if mode in ("radio", "flex"):
        if own_pan:
            return (CONTROL, Capabilities(
                can_set_centre=True, can_set_rate=True,
                allowed_rates=(48000, 96000, 192000),
                follows_transceiver=False, timestamps="vita"))
        return (FOLLOW, Capabilities(
            can_set_centre=False, can_set_rate=True,
            allowed_rates=(48000, 96000, 192000),
            follows_transceiver=True, timestamps="vita"))
    if mode == "sdrconnect":
        return (FOLLOW, Capabilities(
            can_set_centre=True, can_set_rate=False,
            follows_transceiver=True, timestamps="wall"))
    if mode == "usrp":
        return (CONTROL, Capabilities(
            can_set_centre=True, can_set_rate=True,
            allowed_rates=(48000, 96000, 192000),
            streams=2, timestamps="uhd"))
    if mode in ("airspy", "rtlsdr", "sdrangel"):
        return (CONTROL, Capabilities(
            can_set_centre=True, can_set_rate=mode == "sdrangel",
            timestamps="wall"))
    if mode == "kiwi":
        return (CONTROL, Capabilities(
            can_set_centre=True, can_set_rate=False,
            timestamps="gps", separate_from_transceiver=True))
    if mode == "wav":
        return (FOLLOW, Capabilities(timestamps="wall"))
    return (FOLLOW, Capabilities())


def describe_source(obj, *, source_mode: str = "", source: str = "") -> StreamState | None:
    """Build a :class:`StreamState` from a source object’s usual attributes."""
    centre = _centre_of(obj)
    rate = _rate_of(obj)
    bw = getattr(obj, "bandwidth_hz", None)
    if centre is None or (rate is None and not bw):
        return None
    control, caps = classify(source_mode, obj)
    return StreamState(centre_hz=int(centre), bandwidth_hz=int(bw or rate),
                       control=control, capabilities=caps, source=source or source_mode)


def describe(app) -> StreamState | None:
    """The stream currently feeding ``app``, or None if it is not known yet."""
    injected = getattr(app, "_stream_state", None)
    if isinstance(injected, StreamState):
        return injected
    mode = str(getattr(app, "source_mode", "") or "")
    source_obj = None
    label = mode
    if mode in ("radio", "flex") or getattr(app, "radio_client", None) is not None:
        source_obj = getattr(app, "radio_client", None)
        if not mode:
            mode = "radio"
        label = "Flex"
    elif mode == "airspy":
        source_obj = getattr(app, "airspy_client", None)
        label = "Airspy HF+"
    elif mode == "rtlsdr":
        source_obj = getattr(app, "rtlsdr_client", None)
        label = "RTL-SDR"
    elif mode == "usrp":
        source_obj = getattr(app, "usrp_client", None)
        label = "USRP B210"
    elif mode == "sdrangel":
        source_obj = getattr(app, "sdrangel_client", None)
        label = "SDRangel"
    elif mode == "sdrconnect":
        source_obj = getattr(app, "sdrconnect_client", None)
        label = "SDRplay"
    elif mode == "kiwi":
        source_obj = getattr(app, "kiwi_client", None)
        label = "KiwiSDR"
    if source_obj is not None:
        st = describe_source(source_obj, source_mode=mode, source=label)
        if st is not None:
            return st
    if hasattr(app, "_get_tuned_frequency_mhz"):
        try:
            freq, _label, pan_bw = app._get_tuned_frequency_mhz()
        except Exception:
            freq, _label, pan_bw = (None, None, None)
        hz = _mhz_to_hz(freq)
        rate = int(pan_bw) if pan_bw else _rate_of(app)
        if hz and rate:
            control, caps = classify(mode, source_obj or app)
            return StreamState(centre_hz=hz, bandwidth_hz=int(rate),
                               control=control, capabilities=caps,
                               source=_label or label)
    hz = _mhz_to_hz(getattr(app, "center_freq_mhz", None) or getattr(app, "calling_freq_mhz", None))
    rate = _rate_of(app)
    if hz and rate:
        control, caps = classify(mode, app)
        return StreamState(centre_hz=int(hz), bandwidth_hz=int(rate),
                           control=control, capabilities=caps, source=label)
    return None


def set_centre(obj, centre_hz: int, source_mode: str = "") -> bool:
    """Ask a *control-mode* source to move its centre.  Not used by click-to-work."""
    retune = getattr(obj, "retune", None)
    if not callable(retune):
        return False
    mode = source_mode or str(getattr(obj, "source_mode", "") or "")
    _control, caps = classify(mode, obj)
    if mode and not caps.can_set_centre:
        return False
    retune(int(centre_hz) / 1e6)
    return True


class StreamWatch:
    """Calls ``on_change(new_state)`` when centre or bandwidth changes."""

    def __init__(self, on_change: Callable[[StreamState], None]):
        self._on_change = on_change
        self.last: StreamState | None = None

    def update(self, state: StreamState | None) -> bool:
        if state is None:
            return False
        prev = self.last
        self.last = state
        if prev is None:
            return False
        if prev.centre_hz == state.centre_hz and prev.bandwidth_hz == state.bandwidth_hz:
            return False
        self._on_change(state)
        return True
