"""Receiver-first selection: coverage labels, band filtering and each
receiver's remembered band.

The Receiver section's Source picker lists every receiver all the time.  What a receiver can reach
comes from the band tables in :mod:`ws_skim.gui.ui` (the third entry of each
band is the set of receivers that can tune it), so the menu text, the Band
pulldown and the status messages here cannot drift from those tables.

Each receiver remembers the band it last used, per Mode, under
``rx_<receiver>_band_<mode>`` in QSettings.  Picking the receiver again goes
back to that band.
"""
from __future__ import annotations

#: Receivers that appear in the Source picker (the WAV file is not one of them).
RECEIVERS = ("radio", "usrp", "airspy", "rtlsdr", "sdrangel", "sdrconnect", "kiwi")

#: Menu name of each receiver (before the coverage text).
NAMES = {
    "radio": "Flex Radio",
    "usrp": "USRP B210",
    "airspy": "Airspy HF+",
    "rtlsdr": "NESDR Smart (RTL-SDR)",
    "sdrangel": "SDRangel",
    "sdrconnect": "SDRplay (SDRconnect)",
    "kiwi": "KiwiSDR",
}

#: What each receiver is, for its tooltip.
DESCRIPTIONS = {
    "radio": "A FlexRadio, through SmartSDR.",
    "usrp": "An Ettus USRP B210.",
    "airspy": "An Airspy HF+.",
    "rtlsdr": "An RTL-SDR dongle such as the NESDR Smart.",
    "sdrangel": "SDRangel, running on this or another computer.",
    "sdrconnect": ("SDRplay radios such as the RSPduo, through SDRplay's "
                   "SDRconnect program."),
    "kiwi": ("A KiwiSDR on the network. WS Skim sets its frequency; each "
             "channel is about 12 kHz wide."),
}

#: Band groups from lowest to highest, as written in menu text.
GROUPS = ("HF", "6 m", "2 m", "1¼ m", "70 cm")


def action_name(source: str) -> str:
    """Attribute of the main window holding the menu action for ``source``."""
    return f"source_{source}_action"


def band_group(freq_mhz: float) -> str:
    """The band group (``"HF"``, ``"6 m"``, …) a frequency falls in."""
    f = float(freq_mhz)
    if f < 30.0:
        return "HF"
    if f < 100.0:
        return "6 m"
    if f < 200.0:
        return "2 m"
    if f < 300.0:
        return "1¼ m"
    return "70 cm"


def reachable_bands(bands, source) -> list:
    """The entries of ``bands`` that receiver ``source`` can tune.

    Anything that is not a listed receiver (idle, the WAV file) reaches all.
    """
    if source not in RECEIVERS:
        return list(bands)
    return [b for b in bands if source in b[2]]


def coverage_text(bands, source: str) -> str:
    """Plain-words coverage of ``source`` in ``bands``: ``HF, 6 m``,
    ``6 m and up``, ``all bands``; empty when it reaches none of them."""
    present = [g for g in GROUPS if any(band_group(b[1]) == g for b in bands)]
    got = [g for g in present
           if any(band_group(b[1]) == g for b in reachable_bands(bands, source))]
    if not got:
        return ""
    if got == present and len(present) > 1:
        return "all bands"
    top = present[present.index(got[0]):]
    if got == top and len(got) >= 2 and got[0] != "HF":
        return f"{got[0]} and up"
    return ", ".join(got)


def menu_text(source: str, mode: str, bands) -> str:
    """Menu label: the name and what it covers in ``mode``."""
    cov = coverage_text(bands, source) or f"no {mode} bands"
    name = NAMES[source]
    if name.endswith(")"):                    # one pair of brackets, not two
        return f"{name[:-1]}, {cov})"
    return f"{name} ({cov})"


def tooltip_text(source: str, mode: str, bands) -> str:
    cov = coverage_text(bands, source)
    if cov:
        reach = f"Covers {cov} for {mode}."
    else:
        reach = (f"Cannot receive any {mode} band. Choose another Mode "
                 f"to use it.")
    return (f"{DESCRIPTIONS[source]}\n{reach}\n"
            "Picking it goes back to the band you last used with it.")


def update_labels(win, mode: str | None = None) -> None:
    """Rewrite every receiver's picker tooltip (and any legacy action) for mode."""
    from PyQt5 import QtCore
    from ..gui.bands import BANDS_BY_MODE, MSK144_BANDS
    mode = mode or getattr(win, "mode", "MSK144")
    bands = BANDS_BY_MODE.get(mode, MSK144_BANDS)
    for source in RECEIVERS:
        act = getattr(win, action_name(source), None)
        if act is not None:
            act.setText(menu_text(source, mode, bands))
            act.setToolTip(tooltip_text(source, mode, bands))
    combo = getattr(win, "_source_combo", None)
    if combo is not None:
        for i in range(combo.count()):
            src = combo.itemData(i)
            if src in RECEIVERS:
                combo.setItemText(i, menu_text(src, mode, bands))
                combo.setItemData(i, tooltip_text(src, mode, bands), QtCore.Qt.ToolTipRole)


# ── remembered band per receiver and Mode ──────────────────────────────────

def band_key(source: str, mode: str) -> str:
    return f"rx_{source}_band_{mode}"


def saved_band(source: str, mode: str):
    """The receiver's last band (MHz) in ``mode``, or None."""
    from ..gui.visualizer import _SETTINGS
    if source not in RECEIVERS:
        return None
    raw = _SETTINGS.value(band_key(source, mode), None)
    try:
        return None if raw in (None, "") else float(raw)
    except (TypeError, ValueError):
        return None


def save_band(source: str, mode: str, freq_mhz: float) -> None:
    from ..gui.visualizer import _SETTINGS
    if source in RECEIVERS:
        _SETTINGS.setValue(band_key(source, mode), float(freq_mhz))


def _index_of(bands, freq, tol=1e-4):
    if freq is None:
        return None
    try:
        f = float(freq)
    except (TypeError, ValueError):
        return None
    return next((i for i, b in enumerate(bands) if abs(b[1] - f) < tol), None)


def band_id(freq_mhz) -> str | None:
    """The band's name (``"40m"``, ``"6m"``) for any listed dial frequency,
    whatever the Mode; None for a frequency in no table."""
    from ..gui.bands import BANDS_BY_MODE
    try:
        f = float(freq_mhz)
    except (TypeError, ValueError):
        return None
    for table in BANDS_BY_MODE.values():
        for label, freq, _s in table:
            if abs(freq - f) < 1e-4:
                return label.split()[0]
    return None


def pick_index(bands, source, mode, current_mhz, global_saved, switching: bool) -> int:
    """Which entry of ``bands`` to land on.

    The receiver's own remembered band wins.  A receiver with none keeps
    you on the band you are on when it can reach it (when you pick the
    receiver), then the Mode's last band, then the first band it reaches.
    """
    i = _index_of(bands, saved_band(source, mode))
    if i is not None:
        return i
    if switching:
        here = band_id(current_mhz)
        i = next((k for k, b in enumerate(bands) if here and b[0].split()[0] == here), None)
        if i is not None:
            return i
    i = _index_of(bands, global_saved)
    return i if i is not None else 0


def band_text(label: str) -> str:
    """``"40m   7.074 MHz"`` with the padding squeezed out, for the status line."""
    return " ".join(label.split())


def explain_move(source: str, mode: str, old_id, new_label: str,
                 reachable: bool, remembered: bool, old_in_mode: bool = True) -> str:
    """The status-line sentence for a band the program chose by itself.

    ``old_id`` is the band you were on when the receiver cannot be on it;
    ``old_in_mode`` says whether ``mode`` has that band at all.
    """
    name = NAMES[source]
    if not reachable:
        return (f"{name} cannot receive any {mode} band. "
                f"Choose another Mode or receiver.")
    new = band_text(new_label)
    if old_id and not old_in_mode:
        return f"{old_id} is not available in {mode}; {name} moved to {new}."
    if old_id:
        return f"{name} cannot receive {old_id}; moved to {new}."
    if remembered:
        return f"{name}: back on {new}, where you last used it."
    return f"{name}: now on {new}."


# ── which receiver the program is following ───────────────────────────────
#
# The radio thread keeps writing the band of the receiver it is reading
# (KiwiSDR slot 1: calling/centre frequency) into the main engine.  When the
# operator picks another receiver the window restores that receiver's band
# first and only then switches the source, and in that gap a late KiwiSDR
# block used to put 40 m back (MSK144 alongside then ran on "no 6 m or 2 m
# band" and was never restarted).  The window now says which receiver was
# picked, under a lock, before it restores the band; a receiver thread writes
# the band only while it is still the picked one.
import threading as _threading

_FOLLOW_LOCK = _threading.RLock()


def select_receiver(main, source: str) -> None:
    """Record that 'source' was just picked (call before restoring its band)."""
    with _FOLLOW_LOCK:
        main._receiver_selected = source


def follow_receiver(main, source: str, **fields) -> bool:
    """Set 'fields' on 'main' unless another receiver has been picked.

    Returns False (and writes nothing) when 'source' is no longer the picked
    receiver; the caller then stops feeding the main engine from it.
    """
    with _FOLLOW_LOCK:
        picked = getattr(main, "_receiver_selected", None)
        if picked is not None and picked != source:
            return False
        for k, v in fields.items():
            setattr(main, k, v)
        return True
