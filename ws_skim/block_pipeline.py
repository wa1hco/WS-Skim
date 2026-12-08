# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# Licensed under GPL-3.0-or-later.
"""``BlockPipeline`` — the block-primary runtime as its own component.

First piece of the Engine split (docs/TODO.md "Engine split plan"): the
block runtime's state used to be five loose ``Engine`` attributes and three
``Engine`` methods.  It now lives here; ``Engine`` holds one
``self.block_pipeline`` and keeps thin compatibility shims
(``_ensure_block_runtime`` / ``_block_pump_iq`` / ``_stop_block_runtime`` and
the ``_block_*`` attributes as properties) while callers migrate.

Wiring is delegated to the R4.2 graph builder
(:mod:`ws_skim.blocks.topology`); the topology is re-selected every chunk, so
an MSK144 ↔ FT8/FT4 mode switch tears the graph down (FT8/FT4 → no graph).

The ``blocks/`` subpackage is imported lazily, so with the flag off (the
default) it never enters the import graph.
"""
from __future__ import annotations

import logging
import time

import numpy as np

from . import env as _ws_env

log = logging.getLogger(__name__)

#: Dev override for the topology switch: ``WS_SKIM_BLOCKS_TOPOLOGY=gpu`` asks
#: for the GPU TFMF shadow graph when a GPU is present.  Default: CPU graph.
_TOPOLOGY_ENV = "BLOCKS_TOPOLOGY"


def _make_engine_bridge_sink_class():
    """Factory for the engine-bridge sink Block (lazy: keeps ``blocks/`` out of
    the import graph when the flag is off).

    The bridge consumes ``Event(kind="decode")`` records from the DecoderBlock
    and pushes the payload into ``engine._decode_queue`` in the legacy dict
    shape, so the GUI decode panel and PSKReporter / WSJT-X UDP / DXcluster
    reporting work unchanged.  Heatmap launch-marker correlation is not
    carried yet (block decodes have no matching ``_jt9_markers`` entry).
    """
    from dataclasses import dataclass
    from .blocks.block import Block
    from .blocks.types import BlockConfig, Event

    @dataclass
    class _EngineBridgeSinkConfig(BlockConfig):
        input_port_name: str = "events"
        get_timeout_s: float = 0.250

    class _EngineBridgeSink(Block):
        """Forward DecoderBlock decode events to ``engine._decode_queue``."""

        config_type = _EngineBridgeSinkConfig

        def __init__(self, name: str, engine):
            super().__init__(name)
            self._engine = engine

        def tick(self) -> None:
            cfg: _EngineBridgeSinkConfig = self.config  # type: ignore[assignment]
            port = cfg.input_port_name
            if port not in self.inputs:
                raise RuntimeError(f"{self.name}: input port {port!r} not connected")
            try:
                item = self.inputs[port].get(timeout=cfg.get_timeout_s)
            except TimeoutError:
                return
            if not isinstance(item, Event):
                return
            payload = dict(item.payload or {})
            payload.setdefault("outcome", "decoded")
            try:
                self._engine._decode_queue.put(payload)
            except Exception:
                log.exception("%s: failed to push decode dict to engine queue", self.name)

    return _EngineBridgeSink, _EngineBridgeSinkConfig


class BlockPipeline:
    """Owns the block-primary Runtime, its IQ input stream and its clocks."""

    def __init__(self) -> None:
        self.runtime = None                # blocks.Runtime when running
        self.iq_in = None                  # IQ input Stream
        self.sample_counter: int = 0       # gap-free sample clock of iq_in
        self.anchor_wall: float = 0.0      # WAV-only outward-stamp anchor
        self.prev_tx_settle: int = 0       # TX→RX edge detector
        self.topology: str | None = None   # topology of the running graph

    # ── topology ──────────────────────────────────────────────────────────
    @staticmethod
    def wanted_topology(engine) -> str:
        from .blocks.topology import gpu_available, select_topology
        prefer_gpu = (_ws_env.getenv(_TOPOLOGY_ENV, "") or "").strip().lower() == "gpu"
        return select_topology(getattr(engine, "mode", "MSK144"),
                               gpu_available() if prefer_gpu else False,
                               prefer_gpu=prefer_gpu)

    # ── lifecycle ─────────────────────────────────────────────────────────
    def ensure(self, engine) -> None:
        """Start (or re-select) the graph for the engine's current mode."""
        if getattr(engine, "_background_stopping", False):
            return
        topo = self.wanted_topology(engine)
        if self.runtime is not None and topo == self.topology:
            return
        if self.runtime is not None:
            log.info("BlockPipeline: topology %s → %s; rebuilding", self.topology, topo)
            self.stop(timeout_s=1.0)
        self.topology = topo
        from .blocks.topology import TOPOLOGY_NONE, GraphSpec, build_graph
        if topo == TOPOLOGY_NONE:
            return
        from .blocks import Runtime
        from .decode.msk144_detection import production_output_dir
        from .dsp.noise_blanker import NB_FACTOR

        out_dir = production_output_dir()
        out_dir.mkdir(parents=True, exist_ok=True)
        block_dir = out_dir / "blocks"
        block_dir.mkdir(parents=True, exist_ok=True)
        bridge_cls, bridge_cfg = _make_engine_bridge_sink_class()
        rt = Runtime()
        iq_in = build_graph(rt, GraphSpec(
            topology=topo,
            sample_rate_hz=int(engine.sample_rate),
            channel_offset_hz=(engine.calling_freq_mhz - engine.center_freq_mhz) * 1e6 + 1500.0,
            center_freq_mhz=engine.center_freq_mhz,
            # Same blanker the operator selected (incl. the QSettings-restored
            # GUI default), so block detect/decode sees the legacy-cleaned IQ.
            blanker_name=engine.blanker.name,
            nb_factor=float(getattr(engine, "nb_factor", NB_FACTOR)),
            output_dir=str(out_dir),
            decode_events_jsonl=str(block_dir / "decode_events.jsonl"),
            tfmf_candidates_jsonl=str(block_dir / "tfmf_candidates.jsonl"),
            decode_consumers=[(bridge_cls("engine_bridge", engine),
                               bridge_cfg(input_port_name="events", get_timeout_s=0.05))],
        ))
        rt.start()
        self.runtime, self.iq_in = rt, iq_in
        self.sample_counter, self.anchor_wall = 0, 0.0
        log.info("BlockPipeline: started %s graph; WAVs/decodes.jsonl → %s", topo, out_dir)

    def stop(self, timeout_s: float = 2.0) -> None:
        """Tear the runtime down.  Idempotent."""
        rt = self.runtime
        if rt is None:
            return
        try:
            rt.stop(timeout_s=timeout_s)
        except Exception:
            log.exception("BlockPipeline: runtime stop raised")
        self.runtime = None
        self.iq_in = None
        self.sample_counter = 0
        self.anchor_wall = 0.0

    # ── per-chunk ─────────────────────────────────────────────────────────
    def after_legacy_chunk(self, engine, iq_samples, settle_at_entry: int) -> None:
        """Run after the legacy stages for one chunk (flag on).

        Mirrors legacy's TX→RX purge by tearing the runtime down on the TX→RX
        edge (lazy rebuild after settle), honours the post-TX settle gate, then
        pumps the chunk.  Raises on a pump failure (the Engine clears the flag).
        """
        prev = self.prev_tx_settle
        self.prev_tx_settle = settle_at_entry
        if prev == 0 and settle_at_entry > 0 and self.runtime is not None:
            log.info("BlockPipeline: TX→RX transition; tearing down to mirror "
                     "the legacy state purge")
            self.stop(timeout_s=1.0)
        if settle_at_entry > 0:
            return
        self.pump(engine, iq_samples)

    def pump(self, engine, iq_samples) -> None:
        """Push one chunk of raw IQ (H only — the block graph is mono)."""
        from .blocks import Record
        from .blocks.types import StreamClosed

        self.ensure(engine)
        if self.iq_in is None:
            return
        data = np.asarray(iq_samples)
        if data.ndim == 2 and data.shape[1] >= 1:
            data = data[:, 0]
        data = np.ascontiguousarray(data, dtype=np.complex64)
        if data.size == 0:
            return
        if self.anchor_wall == 0.0:
            self.anchor_wall = time.time()
        # R2 — the wall clock is the source stage's TimeBase stamp for this
        # chunk (re-pegged per 15-s period); the stream keeps its own gap-free
        # sample counter (§3.1; the runtime is rebuilt after TX).  WAV keeps
        # the replay-now anchor for outward stamps (TODO R1 "two time roles").
        src = getattr(engine, "_last_chunk_record", None)
        metadata = {}
        if src is not None and not src.is_wav:
            wall = float(src.wall)
            metadata["iq_abs_sample"] = int(src.start_sample)
        else:
            wall = self.anchor_wall + self.sample_counter / float(engine.sample_rate)
        rec = Record(data=data, sample_rate_hz=int(engine.sample_rate),
                     start_sample=int(self.sample_counter),
                     wall_clock_at_production=wall, metadata=metadata)
        self.sample_counter += data.size
        try:
            self.iq_in.put(rec)
        except StreamClosed:
            log.warning("BlockPipeline: IQ stream closed; skipping push")


def ab_tool_path():
    """Path of the A/B bake-in tool (ships with the app under tools/dev/)."""
    from pathlib import Path
    return Path(__file__).resolve().parents[1] / "tools" / "dev" / "ab_blocks.py"


def launch_ab_tool():
    """Start the A/B tool in its own process (file picker → report window).

    Used by Diagnostics → "Compare decoder pipelines on recordings…".  A
    separate process keeps the replay's CPU load and Qt dialogs off the live
    GUI.  Returns the ``Popen`` (or None if the tool is missing).
    """
    import subprocess
    import sys
    tool = ab_tool_path()
    if not tool.exists():
        log.warning("A/B tool not found at %s", tool)
        return None
    return subprocess.Popen([sys.executable, str(tool)], cwd=str(tool.parents[2]))
