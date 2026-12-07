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
"""Band tables per mode and the main window's band selector list.
"""



# MSK144 calling frequencies (US convention) and compatible source modes.
# All frequencies are North American (US) convention per WSJT-X defaults.
# Airspy HF+ tops out at ~31 MHz so it appears in no entry here.
# Flex Radio follows the panadapter and is limited to its hardware band plan
# (used exclusively for 6m in this installation).
MSK144_BANDS = [
    # (display label,    freq MHz,  compatible source_mode values)
    ("6m   50.260 MHz",   50.260, {'usrp', 'rtlsdr', 'radio', 'sdrangel', 'sdrconnect'}),
    ("2m  144.150 MHz",  144.150, {'usrp', 'rtlsdr', 'sdrangel', 'sdrconnect'}),
    ("1¼m 222.090 MHz",  222.090, {'usrp', 'rtlsdr', 'sdrangel', 'sdrconnect'}),
]


#: MSK144 (meteor scatter) is offered only on these bands, MHz (6 m, 2 m,
#: 1.25 m).  WSJT-X's default list also has 432.360 and Region 1's 70.230,
#: but no 10 m entry (28.145 is a HamSCI/Ping Jockey convention).
MSK144_BAND_RANGES = ((50.0, 54.0), (144.0, 148.0), (222.0, 225.0))


def msk144_allowed(freq_mhz) -> bool:
    """True when ``freq_mhz`` is on a band where MSK144 is offered."""
    try:
        f = float(freq_mhz)
    except (TypeError, ValueError):
        return False
    return any(lo <= f <= hi for lo, hi in MSK144_BAND_RANGES)


def msk144_band_for(freq_mhz):
    """The MSK144 calling frequency on the same band as ``freq_mhz``, or None."""
    try:
        f = float(freq_mhz)
    except (TypeError, ValueError):
        return None
    for lo, hi in MSK144_BAND_RANGES:
        if lo <= f <= hi:
            return next((bf for _l, bf, _s in MSK144_BANDS if lo <= bf <= hi), None)
    return None


# FT8 / FT4 dial frequencies (WSJT-X defaults, USB).  HF is reachable with the
# Flex (it follows the SmartSDR pan; the pick here sets the dial the decode
# list measures offsets from), the Airspy HF+ and SDRangel.
# SDRplay radios (via SDRconnect) cover 1 kHz – 2 GHz, so every band.
_HF  = {'radio', 'airspy', 'sdrangel', 'sdrconnect', 'kiwi'}


_6M  = {'usrp', 'rtlsdr', 'radio', 'sdrangel', 'sdrconnect'}


_VHF = {'usrp', 'rtlsdr', 'sdrangel', 'sdrconnect'}


FT8_BANDS = [
    ("160m   1.840 MHz",   1.840, _HF),
    ("80m    3.573 MHz",   3.573, _HF),
    ("60m    5.357 MHz",   5.357, _HF),
    ("40m    7.074 MHz",   7.074, _HF),
    ("30m   10.136 MHz",  10.136, _HF),
    ("20m   14.074 MHz",  14.074, _HF),
    ("17m   18.100 MHz",  18.100, _HF),
    ("15m   21.074 MHz",  21.074, _HF),
    ("12m   24.915 MHz",  24.915, _HF),
    ("10m   28.074 MHz",  28.074, _HF),
    ("6m    50.313 MHz",  50.313, _6M),
    ("2m   144.174 MHz", 144.174, _VHF),
    ("70cm 432.174 MHz", 432.174, _VHF),
]


FT4_BANDS = [
    ("80m    3.575 MHz",   3.575, _HF),
    ("40m    7.0475 MHz",  7.0475, _HF),
    ("30m   10.140 MHz",  10.140, _HF),
    ("20m   14.080 MHz",  14.080, _HF),
    ("17m   18.104 MHz",  18.104, _HF),
    ("15m   21.140 MHz",  21.140, _HF),
    ("12m   24.919 MHz",  24.919, _HF),
    ("10m   28.180 MHz",  28.180, _HF),
    ("6m    50.318 MHz",  50.318, _6M),
    ("2m   144.170 MHz", 144.170, _VHF),
]


BANDS_BY_MODE = {"MSK144": MSK144_BANDS, "FT8": FT8_BANDS, "FT4": FT4_BANDS}


def band_setting_key(mode: str) -> str:
    """Settings key for the saved band of ``mode`` (MSK144 keeps the old key)."""
    return 'calling_freq_mhz' if mode == 'MSK144' else f'dial_freq_mhz_{mode}'


def _bands(self):
    return getattr(self, '_bands', MSK144_BANDS)


def set_band_list(self, mode: str, source: str | None = None,
                  force: bool = False) -> None:
    """Fill the Band pulldown with the bands the receiver can reach in ``mode``.

    ``source`` is a receiver being picked (its remembered band is restored
    and nothing already running is retuned); by default the active one.
    Idle and the WAV file list every band.  When the program moves the band
    on its own it says why in the status line.
    """
    from ..sources import receiver_context as rc
    from .visualizer import _SETTINGS as _VS
    rc.update_labels(self, mode)
    full = BANDS_BY_MODE.get(mode, MSK144_BANDS)
    combo = getattr(self, '_band_combo', None)
    if combo is None:
        return
    switching = source is not None
    src = source if switching else getattr(self, 'source_mode', 'idle')
    reach = rc.reachable_bands(full, src)
    nothing = src in rc.RECEIVERS and not reach
    bands = reach or full            # a receiver with no band here keeps the full list
    if bands == _bands(self) and not force:
        return
    try:
        saved = float(_VS.value(band_setting_key(mode), full[0][1]))
    except (ValueError, TypeError):
        saved = full[0][1]
    prev = getattr(self, 'calling_freq_mhz', None)
    remembered = rc.saved_band(src, mode) is not None
    idx = rc.pick_index(bands, src, mode, prev, saved, switching)
    self._bands = bands
    combo.blockSignals(True)
    combo.clear()
    for label, _f, _s in bands:
        combo.addItem(label)
    combo.setCurrentIndex(idx)
    combo.blockSignals(False)
    if switching:
        from .source_select import _apply_band   # lazy: source_select imports this module
        _apply_band(self, idx, switching_to=src)
    else:
        self.on_band_changed(idx)
    if src in rc.RECEIVERS:
        _explain_band_move(self, src, mode, prev, bands[idx][0], nothing, remembered)


def _explain_band_move(self, src, mode, prev, new_label, nothing, remembered) -> None:
    """Tell the user, in the status line, when the band moved on its own."""
    from ..sources import receiver_context as rc
    old_id = rc.band_id(prev)
    new_id = new_label.split()[0]
    full = BANDS_BY_MODE.get(mode, MSK144_BANDS)
    here = {b[0].split()[0] for b in rc.reachable_bands(full, src)}
    in_mode = {b[0].split()[0] for b in full}
    if nothing:
        msg = rc.explain_move(src, mode, None, new_label, False, False)
    elif old_id and old_id not in here:
        msg = rc.explain_move(src, mode, old_id, new_label, True, remembered,
                              old_id in in_mode)
    elif remembered and old_id != new_id:
        msg = rc.explain_move(src, mode, None, new_label, True, True)
    else:
        return
    bar = getattr(self, 'statusBar', None)
    if bar is not None:
        bar().showMessage(msg, 12000)
