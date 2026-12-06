"""Where WS Skim's own Flex panadapter goes, and what rate it runs at.

Used when "WS Skim makes its own panadapter" is ticked in the Flex Radio
window (setting ``flex_own_pan``).  The pan centre holds the dial of every
FT8/FT4 mode being decoded on the selected band (40 m: FT8 7.074 and FT4
7.0475) with the centre itself (DC) off every sub-band.  WS Skim's own slice (and WSJT-X for
WS Skim, which follows it) does not sit on the centre: it sits on the dial
of the mode being decoded (:func:`home_dial_mhz`).  With MSK144
alongside FT8/FT4 (6 m, 2 m) the centre also holds MSK144's 48 kHz slice
(``msk_alongside.fit_center_mhz``).  MSK144 on its own runs at 48 kHz
centred on its calling frequency.
"""
from __future__ import annotations

from . import rates

SETTING_KEY = "flex_own_pan"


def own_pan_enabled(eng) -> bool:
    return bool(getattr(eng, "_flex_own_pan", False))


def band_dials_mhz(eng) -> tuple[float, list[float]]:
    """(primary dial, every dial to keep inside the pan) for ``eng``'s band."""
    from .ui import BANDS_BY_MODE
    from .wsjtx_udp import band_label
    primary = float(getattr(eng, "calling_freq_mhz", 0.0) or 0.0)
    band = band_label(primary * 1e6)
    dials = [primary]
    modes = list(getattr(eng, "period_modes", ()) or ())
    mode = getattr(eng, "mode", "")
    if mode in ("FT8", "FT4") and mode not in modes:
        modes.append(mode)
    for m in modes:
        if m == "MSK144":
            continue
        for _label, f, _src in BANDS_BY_MODE.get(m, ()):
            if band_label(f * 1e6) == band:
                dials.append(float(f))
    return primary, dials


def home_dial_mhz(eng) -> float | None:
    """The dial WS Skim's own slice (and WSJT-X for WS Skim, which follows it)
    sits on: the dial of the FT8/FT4 mode being decoded on this band, which is
    the one the operator last used for that mode (or the standard one), as the
    Band pulldown keeps it in ``calling_freq_mhz``.  It can differ from the pan
    centre, which is put where all the sub-bands fit.  None for MSK144 on its
    own: its slice sits at the centre, which is its calling frequency."""
    mode = getattr(eng, "mode", "")
    modes = [m for m in (getattr(eng, "period_modes", ()) or ()) if m in ("FT8", "FT4")]
    if mode not in ("FT8", "FT4") and not modes:
        return None
    f = float(getattr(eng, "calling_freq_mhz", 0.0) or 0.0)
    return round(f, 6) if f > 0 else None


def wanted_center_mhz(eng, rate: int | None = None) -> float:
    """Pan centre for ``eng``'s band and modes at ``rate``."""
    from flexclient.owned_pan import choose_center_mhz
    primary, dials = band_dials_mhz(eng)
    if rates.needs_base_rate(eng):
        return round(primary, 6)
    r = int(rate or rates.wanted_rate(eng, "radio"))
    from . import msk_alongside
    c = msk_alongside.wanted_center_mhz(eng, r)
    if c is not None:
        return c
    return choose_center_mhz(dials, r, primary_mhz=primary)


def stream_rate(rc, fallback: int) -> int:
    """The owned stream's rate now in effect (the radio may grant less than
    asked when its DAX IQ capacity is short), else ``fallback``."""
    owned = getattr(rc, "owned", None)
    r = getattr(owned, "rate", None) if owned is not None else None
    try:
        return int(r) if r else int(fallback)
    except (TypeError, ValueError):
        return int(fallback)


def reconcile(eng) -> None:
    """Push the wanted centre and rate to the owned pan (cheap; call often)."""
    rc = getattr(eng, "radio_client", None)
    if rc is None or not getattr(rc, "own_pan", False) or not hasattr(rc, "retune"):
        return
    want_rate = rates.wanted_rate(eng, "radio")
    if getattr(rc, "wanted_rate", None) != want_rate:
        rc.set_target_rate(want_rate)
    # The dial first: the worker parks the slice on it when the centre moves.
    home = home_dial_mhz(eng)
    if hasattr(rc, "set_home_dial") and getattr(rc, "wanted_home_mhz", None) != home:
        rc.set_home_dial(home)
    try:
        c = wanted_center_mhz(eng, stream_rate(rc, want_rate))
    except Exception:
        return
    cur = getattr(rc, "wanted_center_mhz", None)
    if cur is None or abs(cur - c) > 1e-6:
        rc.retune(c)
