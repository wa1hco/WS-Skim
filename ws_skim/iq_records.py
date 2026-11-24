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
"""Typed records passed between the ``process_iq_data`` stream stages.

The stream-oriented refactor (docs/TODO.md R2/R3) splits the legacy
per-chunk monolith into stages::

    source → blank → ring → channelize → detect → display

Each stage consumes / produces one of the records below instead of sharing
function locals.  They are deliberately tiny, immutable and free of the
``blocks/`` runtime so the default (legacy-scheduled) path stays import-light;
the same records map 1:1 onto ``blocks.types.Record`` payloads when a stage
moves into a Block.

Dual-clock contract (block-stream-design §3.5): :class:`ChunkRecord` carries
the sample clock (``start_sample``) and the wall clock (``wall``) as two
independent fields, both read **once** by the source stage.  Downstream
stages read time from the record and never re-derive it.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class ChunkRecord:
    """One IQ chunk as it enters the pipeline (R2: Source emits timestamped records).

    ``wall`` is the UTC of the chunk's first sample: for live sources
    ``timebase.utc_at(start_sample)`` (re-pegged per 15-s period); for WAV
    replay the 0-based file-relative cursor (WAV's internal period grid —
    docs/TODO.md R1 "WAV has two time roles").
    """

    h: np.ndarray                 # complex64 (N,) — H / single channel
    v: np.ndarray | None          # complex64 (N,) — V when dual-pol, else None
    dual_pol: bool
    n_input: int                  # len() of the caller's array (rows)
    start_sample: int             # IQ-ring sample index of h[0] (after gap fill)
    wall: float                   # UTC (live) / file-relative s (WAV) of h[0]
    is_wav: bool


@dataclass(frozen=True)
class BlankedChunk:
    """Noise-blanker output (blank stage → ring / channelize / display)."""

    cleaned_h: np.ndarray
    cleaned_v: np.ndarray | None
    blank_mask: np.ndarray        # float32 {0 keep, 1 blank} (H)
    blank_mask_v: np.ndarray      # V mask, or the H mask for single-pol
    mag_h: np.ndarray             # pre-blanker |H| for the scope trace
    mag_v: np.ndarray | None      # pre-blanker |V| (display), or None


@dataclass(frozen=True)
class ChannelChunk:
    """Channelizer output (channelize stage → detect stage).

    The samples themselves have already been appended to the engine's
    detection accumulators (``_ch_buf`` / ``_sync_buf``); ``loop_wall`` is
    the wall-clock time of ``_ch_buf[0]`` for this call.
    """

    channels_h: np.ndarray        # complex64 (N_CHANNELS, n)
    channels_v: np.ndarray | None
    loop_wall: float
