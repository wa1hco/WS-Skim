# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# Licensed under GPL-3.0-or-later.
"""R4.2 graph builder ``(mode, gpu)`` topology switch + the BlockPipeline component."""
from __future__ import annotations

from unittest import mock

import numpy as np
import pytest

from ws_skim.blocks import Runtime
from ws_skim.blocks.topology import (
    TOPOLOGY_CPU, TOPOLOGY_GPU, TOPOLOGY_NONE, GraphSpec, build_graph, select_topology,
)


@pytest.mark.parametrize("mode,gpu,prefer,want", [
    ("MSK144", False, False, TOPOLOGY_CPU),
    ("MSK144", True, False, TOPOLOGY_CPU),      # CPU is the default even with a GPU
    ("MSK144", False, True, TOPOLOGY_CPU),      # asked for GPU, none present
    ("MSK144", True, True, TOPOLOGY_GPU),
    ("FT8", True, True, TOPOLOGY_NONE),
    ("FT4", False, False, TOPOLOGY_NONE),
])
def test_select_topology(mode, gpu, prefer, want):
    assert select_topology(mode, gpu, prefer_gpu=prefer) == want


def _spec(topology, tmp_path, consumers=()):
    return GraphSpec(topology=topology, sample_rate_hz=48_000, channel_offset_hz=1500.0,
                     center_freq_mhz=50.260, blanker_name="Bypass", nb_factor=4.0,
                     output_dir=str(tmp_path), decode_events_jsonl=str(tmp_path / "d.jsonl"),
                     tfmf_candidates_jsonl=str(tmp_path / "t.jsonl"),
                     decode_consumers=list(consumers))


def test_cpu_graph_is_the_block_primary_wiring(tmp_path):
    rt = Runtime()
    iq_in = build_graph(rt, _spec(TOPOLOGY_CPU, tmp_path))
    assert iq_in is not None
    assert {b.name for b in rt.blocks} == {"nb", "iq_tee", "chan", "det", "dec", "dec_tee", "decode_sink"}


def test_gpu_graph_adds_tfmf_shadow(tmp_path):
    rt = Runtime()
    build_graph(rt, _spec(TOPOLOGY_GPU, tmp_path))
    names = {b.name for b in rt.blocks}
    assert {"chan", "det", "dec"} <= names          # CPU chain still drives decodes
    assert {"tfmf", "tfmf_sink"} <= names


def test_none_graph_builds_nothing(tmp_path):
    rt = Runtime()
    assert build_graph(rt, _spec(TOPOLOGY_NONE, tmp_path)) is None
    assert rt.blocks == ()


def test_decode_consumers_are_attached(tmp_path):
    from ws_skim.block_pipeline import _make_engine_bridge_sink_class
    cls, cfg = _make_engine_bridge_sink_class()
    rt = Runtime()
    build_graph(rt, _spec(TOPOLOGY_CPU, tmp_path,
                          [(cls("engine_bridge", object()), cfg(input_port_name="events"))]))
    bridge = next(b for b in rt.blocks if b.name == "engine_bridge")
    assert "events" in bridge.inputs


# ── BlockPipeline in the Engine ──────────────────────────────────────────────

def _engine(tmp_path, monkeypatch, mode="MSK144"):
    monkeypatch.setenv("MAP144_OUTPUT_DIR", str(tmp_path))
    from ws_skim.engine import Engine
    e = Engine(center_freq_mhz=50.260, calling_freq_mhz=50.260, sample_rate=48_000, fft_size=2048)
    e.source_mode = "radio"
    e.mode = mode
    e.use_blocks = True
    return e


def _noise(n):
    r = np.random.default_rng(0)
    return ((r.standard_normal(n) + 1j * r.standard_normal(n)) * 1e-3).astype(np.complex64)


def test_ft8_mode_runs_no_block_graph(tmp_path, monkeypatch):
    e = _engine(tmp_path, monkeypatch, mode="FT8")
    try:
        e.process_iq_data(_noise(4096), 0, 0)
        assert e.block_pipeline.topology == TOPOLOGY_NONE
        assert e._block_runtime is None
    finally:
        e._stop_block_runtime()


def test_mode_switch_tears_graph_down(tmp_path, monkeypatch):
    e = _engine(tmp_path, monkeypatch)
    try:
        e.process_iq_data(_noise(4096), 0, 0)
        assert e.block_pipeline.topology == TOPOLOGY_CPU and e._block_runtime is not None
        e.mode = "FT4"
        e.process_iq_data(_noise(4096), 0, 0)
        assert e._block_runtime is None and e.block_pipeline.topology == TOPOLOGY_NONE
    finally:
        e._stop_block_runtime()


def test_rate_change_stops_the_old_runtime(tmp_path, monkeypatch):
    """Regression: a rate change used to drop the Runtime reference without
    stopping it, leaving its block threads running."""
    e = _engine(tmp_path, monkeypatch)
    try:
        e.process_iq_data(_noise(4096), 0, 0)
        rt = e._block_runtime
        assert rt is not None
        with mock.patch.object(rt, "stop", wraps=rt.stop) as stop:
            e.set_sample_rate(96_000)
        stop.assert_called_once()
        assert e._block_runtime is None
    finally:
        e._stop_block_runtime()


def test_compat_properties_alias_the_component(tmp_path, monkeypatch):
    e = _engine(tmp_path, monkeypatch)
    e._block_iq_sample_counter = 1234
    assert e.block_pipeline.sample_counter == 1234
    assert "_block_runtime" not in vars(e)


def test_tfmf_block_survives_a_quiet_input():
    """A get() timeout must not stop MSK144TFMFDetectorBlock (it used to propagate)."""
    from ws_skim.blocks.msk144_tfmf_detector_block import MSK144TFMFDetectorBlock, MSK144TFMFDetectorBlockConfig
    b = MSK144TFMFDetectorBlock("tfmf")
    b.configure(MSK144TFMFDetectorBlockConfig(name="tfmf", get_timeout_s=0.0))

    class _Quiet:
        def get(self, timeout=None):
            raise TimeoutError

    b.inputs["iq"] = _Quiet()
    b.tick()                                   # no exception
    assert not b._stopping.is_set()


def test_operator_switch_off_stops_runtime_on_radio_thread(tmp_path, monkeypatch):
    e = _engine(tmp_path, monkeypatch)
    try:
        e.process_iq_data(_noise(4096), 0, 0)
        assert e._block_runtime is not None
        e.set_block_pipeline_enabled(False)       # GUI thread: only flips the flag
        assert e._block_runtime is not None
        e.process_iq_data(_noise(4096), 0, 0)     # radio thread: tears it down
        assert e._block_runtime is None
        e.set_block_pipeline_enabled(True)
        e.process_iq_data(_noise(4096), 0, 0)
        assert e._block_runtime is not None
    finally:
        e._stop_block_runtime()
