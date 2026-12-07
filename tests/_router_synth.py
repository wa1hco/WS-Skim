"""Synthetic Q65 / JT65 / JT4 periods for the decoder-router tests.

Same signal model as the WSJT-X simulators: unit-variance white noise at
12 kHz, sine amplitude sqrt(2*2500/6000)*10**(snr/20) (SNR in 2500 Hz),
continuous-phase FSK starting at the mode's nominal start.  Tone sequences
come from the fork's q65code / jt65code / jt4code next to jt9.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import numpy as np

from ws_skim.decode import modes

MSG = "K1ABC W9XYZ EN37"
FS = 12000

_JT65_NPRC = [
    1, 0, 0, 1, 1, 0, 0, 0, 1, 1, 1, 1, 1, 1, 0, 1, 0, 1, 0, 0, 0, 1, 0, 1, 1, 0, 0, 1, 0, 0, 0, 1, 1, 1, 0, 0, 1, 1, 1, 1,
    0, 1, 1, 0, 1, 1, 1, 1, 0, 0, 0, 1, 1, 0, 1, 0, 1, 0, 1, 1, 0, 0, 1, 1, 0, 1, 0, 1, 0, 1, 0, 0, 1, 0, 0, 0, 0, 0, 0, 1,
    1, 0, 0, 0, 0, 0, 0, 0, 1, 1, 0, 1, 0, 0, 1, 0, 1, 1, 0, 1, 0, 1, 0, 1, 0, 0, 1, 1, 0, 0, 1, 0, 0, 1, 0, 0, 0, 0, 1, 1,
    1, 1, 1, 1, 1, 1]


def _ints(binary: Path, header: str) -> list[int]:
    out = subprocess.run([str(binary), MSG], capture_output=True, text=True, timeout=10).stdout
    return [int(x) for x in re.findall(r"-?\d+", out.split(header, 1)[1])]


def tone_tool(jt9: str, family: str) -> Path | None:
    name = {"Q65": "q65code", "JT65": "jt65code", "JT4": "jt4code"}[family]
    p = Path(jt9).parent / name
    return p if p.is_file() else None


def tones(jt9: str, family: str) -> np.ndarray:
    tool = tone_tool(jt9, family)
    if family == "Q65":
        return np.array(_ints(tool, "Channel symbols (85 total)")[:85])
    if family == "JT4":
        return np.array(_ints(tool, "Channel symbols")[:206])
    data = iter(_ints(tool, "Information-carrying channel symbols")[:63])
    return np.array([0 if p else next(data) + 2 for p in _JT65_NPRC])


def period(mode_name: str, it: np.ndarray, snr_db: float, f0: float,
           rng: np.random.Generator) -> np.ndarray:
    m = modes.get(mode_name)
    n = int(m.period_s * FS)
    x = rng.standard_normal(n)
    amp = np.sqrt(2 * 2500 / 6000) * 10 ** (0.05 * snr_db)
    k0 = int(m.nominal_start_s * FS)
    nsig = int(len(it) / m.baud * FS)
    t = np.arange(nsig) / FS
    isym = np.minimum((t * m.baud).astype(int), len(it) - 1)
    phase = 2 * np.pi * np.cumsum(f0 + it[isym] * m.tone_spacing_hz) / FS
    end = min(n, k0 + nsig)
    x[k0:end] += amp * np.sin(phase[: end - k0])
    return x.astype(np.float32)
