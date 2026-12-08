"""IQ sample rate per receiver.

FT8 and FT4 only search Costas sync across the IQ band, so a receiver runs
at 96 kHz where the source can: a 40 m window centred on FT8 7.074 then
also holds FT4 7.0475, and on 6 m one window holds MSK144 50.260, FT8 50.313
and FT4 50.318.

MSK144's channelizer, matched filters and display panes are built for
48 kHz.  It does not need a 48 kHz *receiver* any more:

* MSK144 alongside FT8/FT4 (Mode menu) keeps the receiver at 96 kHz and
  gives MSK144 its own 48 kHz slice of that stream, centred on its calling
  frequency (``msk_subband``: shift, anti-alias low-pass, decimate by 2),
  decoded by a separate MSK144 engine (``msk_alongside``).  On 6 m a second
  48 kHz slice, 30 kHz higher, is decoded beside the first, so MSK144 is
  searched over 50.239-50.307 MHz; a single slice only reaches 39 kHz of
  dial range (50.239-50.278), not the whole segment.
* MSK144 on its own still runs the receiver at 48 kHz centred on its
  calling frequency (:func:`needs_base_rate`), exactly as before: the
  other 48 kHz would carry nothing WS Skim decodes, and the MSK144 panes
  (heatmap, sync detection, fast graph) show the main receiver directly.

The source sets the rate and stamps it on every packet; the engine follows
the packets (``Engine.set_sample_rate``), so the rate never changes under
samples already queued at the old one.
"""
from __future__ import annotations

#: The rate every source starts at, and the rate MSK144 itself runs at.
BASE_RATE = 48_000
#: The rate used whenever FT8/FT4 run, on sources that can deliver it
#: (with or without MSK144 alongside).
WIDE_RATE = 96_000
#: Sources whose rate can switch between the two at run time.  The Flex
#: ("radio") joins them only when WS Skim makes its own panadapter (then it
#: owns the DAX IQ stream and may set its rate); following the operator's
#: SmartSDR panadapter it stays at 48 kHz.  The others restart to change
#: rate and stay at 48 kHz for now.
WIDE_SOURCES = ("sdrconnect",)


def is_wide_source(eng, source: str | None = None) -> bool:
    """True when ``source`` can run ``eng`` at 96 kHz right now."""
    src = source if source is not None else getattr(eng, "source_mode", "")
    if src in WIDE_SOURCES:
        return True
    return src == "radio" and bool(getattr(eng, "_flex_own_pan", False))


def needs_base_rate(eng) -> bool:
    """True when ``eng`` runs MSK144 on its own (no FT8/FT4).

    MSK144 alongside FT8/FT4 does not count: it takes a 48 kHz slice of
    the 96 kHz stream instead (``msk_alongside``).
    """
    from ..decode.ft8_engine import enabled_period_modes
    if enabled_period_modes(eng):
        return False
    return getattr(eng, "mode", "MSK144") == "MSK144"


def wanted_rate(eng, source: str | None = None) -> int:
    """The IQ rate ``eng`` should run at on ``source`` (default its own)."""
    src = source if source is not None else getattr(eng, "source_mode", "")
    if is_wide_source(eng, src) and not needs_base_rate(eng):
        return WIDE_RATE
    return BASE_RATE
