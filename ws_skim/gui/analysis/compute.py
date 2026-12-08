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
"""Computation behind the Analysis Window that needs no widgets: finding a
capture's launch record, its period offset, and the audio spectrogram.
"""

import numpy as np


def _find_launch_for_wav(wav_path) -> dict | None:
    """Locate the launches.jsonl entry that produced this saved-burst WAV.

    Match keys (all parsed from the filename):
        timestamp date + HH:MM:SS == launch entry's timestamp prefix
        radio_khz                 == rounded int of launch entry's radio_khz
        message (post-safe-quote) == launch entry's message (safe-quoted)

    Returns the parsed dict from launches.jsonl, or None if not matched.
    Used by the analysis window to overlay the live detector's verdict on
    the offline plots — what the runtime decided, where it placed the
    detection, what metrics it computed.  msk144_detection.py format:
        {YYYY}{MM}{DD}_{HH}{MM}{SS}Z_{khz}kHz_{msg_safe}.wav
    """
    import re as _re
    import json as _json
    name = str(wav_path.name)
    m = _re.match(r'^(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})Z_(\d+)kHz_(.+)\.wav$', name)
    if not m:
        return None
    yyyy, MM, dd, hh, mm, ss, khz, msg_safe = m.groups()
    target_ts_prefix = f"{yyyy}-{MM}-{dd}_{hh}:{mm}:{ss}"
    target_radio_khz = int(khz)
    launches = wav_path.parent / 'launches.jsonl'
    if not launches.exists():
        return None
    hits = []
    with launches.open() as f:
        for line in f:
            try:
                r = _json.loads(line)
            except Exception:
                continue
            if not str(r.get('timestamp', '')).startswith(target_ts_prefix):
                continue
            try:
                r_khz = int(round(float(r.get('radio_khz', 0))))
            except (TypeError, ValueError):
                continue
            if r_khz != target_radio_khz:
                continue
            r_msg_safe = _re.sub(r'[^A-Za-z0-9]+', '_',
                                 str(r.get('message', ''))).strip('_')
            if r_msg_safe == msg_safe:
                hits.append(r)
    return hits[0] if hits else None


def _wav_start_within_period(wav_path, duration_s: float) -> float | None:
    """Compute the WAV's first-sample time within its 15-s WSJT period.

    Two filename conventions are handled:

      Map144 burst save  ``YYYYMMDD_HHMMSSZ_<msg>.wav``
        HHMMSS is the BURST-DETECTION time (decoder-fire time), rounded
        to the second.  The WAV's first sample sits a pre-window before:
            SPD save  (~1.9 s WAV): pre = pad + pre_n     = 0.6 s
            jt9 save  (~2.9 s WAV): pre = pad + pre_n_jt9 = 1.6 s
        so wav_start_within_period = (burst_sec_of_day % 15) - pre.

      WSJT-X period save  ``YYMMDD_HHMMSS.wav``
        HHMMSS is the PERIOD START (always on a 15-s boundary), the WAV
        covers the full 15-s period, so wav_start_within_period = 0.

    Returns the offset in seconds (may be negative if the WAV straddles a
    period boundary), or ``None`` if the filename doesn't match either.
    """
    import re as _re
    name = str(wav_path.name)
    # Map144 burst save format
    m = _re.search(r'(\d{8})_(\d{2})(\d{2})(\d{2})Z', name)
    if m:
        hh, mm, ss = int(m.group(2)), int(m.group(3)), int(m.group(4))
        burst_sec_of_day = hh * 3600 + mm * 60 + ss
        burst_within_period = burst_sec_of_day % 15
        pre = 0.6 if duration_s < 2.5 else 1.6   # SPD vs jt9 save
        return float(burst_within_period) - pre
    # WSJT-X period save format (15-s full-period WAV; t=0 is period start)
    if _re.match(r'^\d{6}_\d{6}\.wav$', name):
        return 0.0
    return None


def _audio_spectrogram(audio: np.ndarray, win_size: int = 256, hop: int = 128) -> np.ndarray:
    """Return noise-floor-relative spectrogram (n_frames, n_bins) in dB.

    Each bin's 25th percentile across all frames is treated as the noise
    floor and subtracted, so noise averages to 0 dB and burst peaks appear
    as positive values.  This matches the per-bin pct25 convention TFMF
    and sq_det use, so the three rows render with a common visual scale
    and the pre-burst noise region looks the same in all of them.
    pct25 (rather than median) tolerates up to 75 % signal contamination
    per bin — useful when a bin happens to fall inside the carrier band.

    Typical MSK144 burst peaks land at +10 to +30 dB above floor.
    """
    n = len(audio)
    if n < win_size:
        return np.full((1, win_size // 2 + 1), 0.0, dtype=np.float32)
    window = np.hanning(win_size).astype(np.float32)
    n_frames = (n - win_size) // hop + 1
    s0, s1 = audio.strides[0] * hop, audio.strides[0]
    frames = np.lib.stride_tricks.as_strided(
        audio, shape=(n_frames, win_size), strides=(s0, s1)
    )
    mag = np.abs(np.fft.rfft(frames * window[np.newaxis, :], axis=1))
    spec = (20.0 * np.log10(np.maximum(mag, 1e-10))).astype(np.float32)
    # Subtract per-bin 25th percentile (noise floor) so noise ≈ 0 dB everywhere.
    noise_floor = np.percentile(spec, 25, axis=0).astype(np.float32)
    return spec - noise_floor[np.newaxis, :]
