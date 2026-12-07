# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# Licensed under GPL-3.0-or-later.
"""HistoryBlock — feeds a :class:`~ws_skim.dsp.history_ring.HistoryRing` from an
IQ stream.

A sink on one Tee output of the block graph.  Each IQ ``Record`` is written
at its ``start_sample`` (the stream's gap-free counter; dropped records leave
zero-filled gaps) with ``wall_clock_at_production`` as the UTC of its first
sample, which is the source stage's TimeBase stamp, so the ring's own time
anchors locate old periods.  The decoder router reads periods from the ring
through :class:`~ws_skim.dsp.history_ring.BufferAudioSource`.

Only wired when :class:`~ws_skim.blocks.topology.GraphSpec` carries a
history ring, which nothing does by default.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import numpy as np

from .block import Block
from .types import BlockConfig, Record

log = logging.getLogger(__name__)


@dataclass
class HistoryBlockConfig(BlockConfig):
    input_port_name: str = "iq"
    #: The HistoryRing to fill (shared with its readers).
    history: Any = None
    get_timeout_s: float = 0.25


class HistoryBlock(Block):
    config_type = HistoryBlockConfig

    def __init__(self, name: str):
        super().__init__(name)
        self.n_records = 0

    def configure(self, config: HistoryBlockConfig) -> None:  # type: ignore[override]
        super().configure(config)
        if config.history is None:
            raise ValueError(f"{self.name}: HistoryBlockConfig.history is required")

    def tick(self) -> None:
        cfg: HistoryBlockConfig = self.config  # type: ignore[assignment]
        port = cfg.input_port_name
        if port not in self.inputs:
            raise RuntimeError(f"{self.name}: input port {port!r} not connected")
        try:
            rec = self.inputs[port].get(timeout=cfg.get_timeout_s)
        except TimeoutError:
            return
        if not isinstance(rec, Record):
            return
        data = np.asarray(rec.data)
        if data.size == 0:
            return
        cfg.history.write(data, int(rec.start_sample), float(rec.wall_clock_at_production))
        self.n_records += 1
