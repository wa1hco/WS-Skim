"""Choose the band and dial frequency before an SDR Manager slice is created."""
from __future__ import annotations

import math

from .bands import BANDS_BY_MODE, MSK144_BANDS

#: Approximate amateur band limits (MHz), used to match the radio's centre.
BAND_RANGES = {
    "160m": (1.8, 2.0), "80m": (3.5, 4.0), "60m": (5.06, 5.45),
    "40m": (7.0, 7.3), "30m": (10.1, 10.15), "20m": (14.0, 14.35),
    "17m": (18.068, 18.168), "15m": (21.0, 21.45), "12m": (24.89, 24.99),
    "10m": (28.0, 29.7), "6m": (50.0, 54.0), "2m": (144.0, 148.0),
    "1¼m": (222.0, 225.0), "70cm": (420.0, 450.0),
}


def positive(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) and f > 0 else None


def normalize_band(band) -> str:
    b = str(band or "").strip().lower().replace(" ", "")
    return {"1.25m": "1¼m", "1.25": "1¼m", "222": "1¼m"}.get(b, b)


def band_at(mhz: float) -> str | None:
    for name, (lo, hi) in BAND_RANGES.items():
        if lo <= mhz <= hi:
            return name
    return None


def launch_spec(win) -> dict | None:
    spec = getattr(win, "_sdrmanager_launch", None)
    return spec if isinstance(spec, dict) and spec else None


def fixed_center_mhz(win) -> float | None:
    spec = launch_spec(win)
    hz = positive(spec.get("center_hz")) if spec else None
    return hz / 1e6 if hz is not None else None


def locked_center_mhz(win) -> float | None:
    """The slice centre assigned by Skimmer Manager, if this run has one."""
    center = fixed_center_mhz(win)
    if center is not None:
        return center
    return positive(getattr(win, "_launch_band_center_mhz", None))


def _dials(band: str, mode: str | None = None) -> list[float]:
    modes = [mode] if mode else list(BANDS_BY_MODE)
    out = []
    for m in modes:
        for label, freq, _src in BANDS_BY_MODE.get(m, ()):
            if label.split()[0] == band and freq not in out:
                out.append(float(freq))
    return out


def assigned_dial(win, spec: dict, mode: str | None = None) -> tuple[str | None, float | None]:
    """(band, decoder dial) for a Skimmer Manager launch."""
    mode = mode or getattr(win, "mode", "MSK144")
    hz = positive(spec.get("center_hz"))
    band = normalize_band(spec.get("band")) or None
    if hz is None:
        if not band:
            return None, None
        dials = _dials(band, mode) or _dials(band)
        return band, (dials[0] if dials else None)
    center = hz / 1e6
    band = band or band_at(center)
    from ..sources import rates
    rate = positive(spec.get("rate_hz")) or rates.wanted_rate(win, "sdrmanager")
    half = 0.45 * rate
    own = _dials(band, mode) if band else []
    for f in own:
        if abs(f - center) < 1e-9:
            return band, f

    def fits(f: float) -> bool:
        off = (f - center) * 1e6
        if mode == "MSK144":
            return abs(off) <= half
        return off + 200 >= -half and off + 3200 <= half

    fitting = [f for f in own if fits(f)]
    if fitting:
        return band, min(fitting, key=lambda f: abs(f - center))
    others = [f for f in (_dials(band) if band else []) if fits(f)]
    if mode in ("FT8", "FT4") and others:
        # For example, FT8 is selected on the 10 m FT4 profile. Use a dial
        # that is actually inside the assigned slice.
        ft = [f for m in ("FT8", "FT4") for f in _dials(band, m) if f in others]
        if ft:
            return band, min(ft, key=lambda f: abs(f - center))
    return band, center


def apply_launch(win, mode: str | None = None) -> bool:
    """Set the window's band and frequencies from the assigned launch.

    Only changes local state; never creates or starts a source.
    """
    spec = launch_spec(win)
    if not spec:
        return False
    from ..sources.control.sdrmanager import _LAUNCH
    # Per-run connection settings are applied before the source is created.
    if spec.get("sdr_url"):
        _LAUNCH["url"] = str(spec["sdr_url"]).strip()
    if spec.get("channel") is not None:
        _LAUNCH["channel"] = int(spec["channel"])
    if positive(spec.get("bandwidth_hz")):
        _LAUNCH["bandwidth_hz"] = float(spec["bandwidth_hz"])
    if positive(spec.get("rate_hz")):
        _LAUNCH["rate_hz"] = int(float(spec["rate_hz"]))

    mode = mode or getattr(win, "mode", "MSK144")
    band, dial = assigned_dial(win, spec, mode)
    if dial is None:
        return False
    center = locked_center_mhz(win)
    if center is None:
        # Launched with only --band: keep the first dial chosen on that band.
        center = dial
        win._launch_band_center_mhz = dial
    _set_window_band(win, mode, band, dial, center)
    if not getattr(win, "_launch_applying", False):
        win._launch_applying = True
        try:
            from .ft8_window import update_msk144_action, update_average_labels
            update_msk144_action(win)
            update_average_labels(win)
        finally:
            win._launch_applying = False
    return True


def _set_window_band(win, mode: str, band: str | None, dial: float, center: float,
                     rebuild_list: bool = True) -> None:
    combo = getattr(win, "_band_combo", None)
    if combo is not None:
        from ..sources import receiver_context as rc
        full = BANDS_BY_MODE.get(mode, MSK144_BANDS)
        bands = rc.reachable_bands(full, "sdrmanager") or list(full)
        combo.blockSignals(True)
        try:
            if rebuild_list and list(getattr(win, "_bands", [])) != bands:
                combo.clear()
                for label, _f, _s in bands:
                    combo.addItem(label)
                win._bands = bands
            current = list(getattr(win, "_bands", bands))
            idx = next((i for i, b in enumerate(current) if b[0].split()[0] == band), None)
            if idx is not None:
                combo.setCurrentIndex(idx)
        finally:
            combo.blockSignals(False)
    changed = (abs(float(getattr(win, "calling_freq_mhz", 0) or 0) - dial) > 1e-9
               or abs(float(getattr(win, "center_freq_mhz", 0) or 0) - center) > 1e-9)
    win.calling_freq_mhz = dial
    win.center_freq_mhz = center
    if changed:
        win._rebuild_channelizer_state()
        win.display_center_freq_mhz = -1.0
    from .status_panel import sync_band_controls
    src = getattr(win, "source_mode", "idle")
    sync_band_controls(win, "sdrmanager" if src in (None, "idle", "") else src)


def radio_status(win) -> dict | None:
    """SDR Manager's status, or None when it is unavailable or the radio is stopped."""
    from ..sources import sdrmanager_source as sm
    from ..sources.control.sdrmanager import _sdrmanager_settings
    try:
        cfg = _sdrmanager_settings()
        url = sm.normalize_url(cfg["url"]) or sm.discover_url()[0]
        st = sm._request(url, "GET", "/api/status", timeout=1.5)
    except Exception:
        return None
    if not isinstance(st, dict) or not st:
        return None
    if "running" in st and not st.get("running"):
        return None
    return st


def radio_center_hz(st: dict, channel: int = 0) -> float | None:
    """Centre of the selected tuner.  SDR Manager reports config.center_hz
    as a list with one entry per channel."""
    cfg = st.get("config")
    candidates = []
    if isinstance(cfg, dict):
        candidates.append(cfg.get("center_hz"))
    candidates.append(st.get("center_hz"))
    channels = st.get("channels")
    if isinstance(channels, list):
        for i, c in enumerate(channels):
            if isinstance(c, dict) and int(c.get("channel", i) or 0) == channel:
                candidates.append(c.get("center_hz"))
    for value in candidates:
        if isinstance(value, (list, tuple)):
            value = value[channel] if 0 <= channel < len(value) else None
        hz = positive(value)
        if hz is not None:
            return hz
    return None


def match_radio_band(win, st: dict) -> tuple[str, float] | None:
    """The WS Skim band and dial that fit the radio's current passband."""
    from ..sources import rates
    from ..sources.control.sdrmanager import _sdrmanager_settings
    channel = int(_sdrmanager_settings().get("channel") or 0)
    hz = radio_center_hz(st, channel)
    if hz is None:
        return None
    center = hz / 1e6
    cfg = st.get("config") if isinstance(st.get("config"), dict) else {}
    radio_rate = positive(st.get("sample_rate_hz")) or positive(cfg.get("sample_rate_hz"))
    mode = getattr(win, "mode", "MSK144")
    slice_rate = rates.wanted_rate(win, "sdrmanager")
    slice_half = 0.4 * slice_rate / 1e6

    def covered(f: float, rate_half: float = slice_half) -> bool:
        if not radio_rate:
            return True
        usable = 0.4 * radio_rate / 1e6
        return abs(f - center) + rate_half <= usable + 1e-9

    band = band_at(center)
    # The radio centre may sit outside a band (moved to avoid DC) while its
    # passband still covers that band's dials.
    all_bands = []
    for table in BANDS_BY_MODE.values():
        for label, _f, _s in table:
            b = label.split()[0]
            if b not in all_bands:
                all_bands.append(b)

    def score(b: str):
        own = _dials(b, mode)
        every = _dials(b)
        return (
            0 if any(covered(f) for f in own) else
            1 if any(covered(f) for f in every) else
            2 if b == band else 3,
            0 if b == band else 1,
            min((abs(f - center) for f in every), default=float("inf")),
        )

    # A wide radio can cover several bands: the band at its centre wins when
    # one of that band's dials fits.
    if band and score(band)[0] <= 1:
        chosen = band
    else:
        options = sorted(all_bands, key=score)
        if options and score(options[0])[0] <= 2:
            chosen = options[0]
        else:
            return None

    own = _dials(chosen, mode)
    fitting = [f for f in own if covered(f)]
    if fitting:
        return chosen, min(fitting, key=lambda f: abs(f - center))
    every = [f for f in _dials(chosen) if covered(f)]
    if every:
        # The current mode has no dial in this passband (MSK144 on HF, or the
        # other 10 m segment): subscribe to a dial the radio does cover.
        msk = _dials(chosen, "MSK144")
        if mode == "MSK144" and msk:
            return chosen, msk[0]
        return chosen, min(every, key=lambda f: abs(f - center))
    fallback = own or _dials(chosen)
    return (chosen, fallback[0]) if fallback else None


def follow_radio(win) -> bool:
    """Standalone SDR Manager: pick the band the radio is tuned to.

    Returns False and leaves the restored band alone when SDR Manager is not
    running or reports no usable centre.
    """
    if launch_spec(win):
        return False
    st = radio_status(win)
    if st is None:
        return False
    try:
        match = match_radio_band(win, st)
    except (TypeError, ValueError, IndexError):
        return False
    if match is None:
        return False
    band, dial = match
    mode = getattr(win, "mode", "MSK144")
    from .visualizer import _SETTINGS
    from .bands import band_setting_key
    from ..sources import receiver_context as rc

    # Remember the followed band for every mode, so changing modes stays on
    # the radio's band.
    for m in BANDS_BY_MODE:
        ds = _dials(band, m)
        if not ds:
            continue
        f = dial if dial in ds else min(ds, key=lambda x: abs(x - dial))
        if m != mode and abs(f - dial) > 0.04:
            continue
        _SETTINGS.setValue(band_setting_key(m), f)
        rc.save_band("sdrmanager", m, f)
    _set_window_band(win, mode, band, dial, dial)
    from .ft8_window import update_msk144_action, update_average_labels
    update_msk144_action(win)
    update_average_labels(win)
    return True
