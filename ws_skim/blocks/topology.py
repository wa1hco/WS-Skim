# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# Licensed under GPL-3.0-or-later.
"""Graph builder with a ``(mode, gpu)`` topology switch — docs/TODO.md R4.2.

One place decides *which* Block graph runs and wires it:

``cpu_parity`` (default)
    ``iq_in → NoiseBlanker → Tee → {Channelizer → Detector(sq+sync) →
    Decoder, Decoder(IQ ring)}`` — the block-primary graph the engine has
    run since the Option 2 cut-over, bit-for-bit the same wiring.

``gpu_tfmf`` (opt-in, needs a GPU)
    ``cpu_parity`` **plus** a ``MSK144TFMFDetectorBlock`` on the cleaned IQ whose
    per-period ``tfmf_candidate`` events go to a shadow JSONL log.  The
    CPU chain still drives decodes: dropping the channelizer + sq_det in
    favour of TFMF-driven decodes waits for the R4.4 GPU-vs-CPU parity
    numbers and a live A/B (TODO R4.2/R4.4).

Either graph can also carry a ``HistoryBlock`` on a third Tee output when
``GraphSpec.history`` is set (averaging history; off by default).

``none``
    No MSK144 graph (FT8 / FT4 period modes, which run in ``ft8_engine``).
    Previously the block runtime ran an MSK144 graph even in FT8/FT4 mode.

The builder is pure wiring: it takes plain values (rate, offsets, paths),
never the Engine, so it is testable without one.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

TOPOLOGY_CPU = "cpu_parity"
TOPOLOGY_GPU = "gpu_tfmf"
TOPOLOGY_NONE = "none"
TOPOLOGIES = (TOPOLOGY_CPU, TOPOLOGY_GPU, TOPOLOGY_NONE)


def gpu_available() -> bool:
    """Capability probe: True when the CuPy TFMF path is usable."""
    try:
        from ..processing import _HAS_CUPY
    except Exception:          # pragma: no cover — processing import failure
        return False
    return bool(_HAS_CUPY)


def select_topology(mode: str, gpu: bool, prefer_gpu: bool = False) -> str:
    """Map ``(mode, gpu capability, operator/dev preference)`` → topology."""
    if str(mode) != "MSK144":
        return TOPOLOGY_NONE
    if prefer_gpu and gpu:
        return TOPOLOGY_GPU
    return TOPOLOGY_CPU


@dataclass
class GraphSpec:
    """Plain-value inputs for :func:`build_graph`."""

    topology: str
    sample_rate_hz: int
    channel_offset_hz: float
    center_freq_mhz: float
    blanker_name: str
    nb_factor: float
    output_dir: str                 # WAVs / decodes.jsonl / launches.jsonl
    decode_events_jsonl: str        # structured decode-event log
    tfmf_candidates_jsonl: str = ""  # gpu_tfmf shadow log
    #: Extra decode-event consumers, each ``(block, config)``; their input
    #: port must be ``config.input_port_name``.  The engine passes its bridge.
    decode_consumers: list[tuple[Any, Any]] = field(default_factory=list)
    #: Optional :class:`~ws_skim.dsp.history_ring.HistoryRing` filled from the
    #: cleaned IQ by a ``HistoryBlock`` on its own Tee output (averaging
    #: modes).  None (default) leaves the graph exactly as before.
    history: Any = None


def build_graph(rt, spec: GraphSpec):
    """Wire ``spec.topology`` into Runtime ``rt``; return the IQ input stream.

    Returns ``None`` for ``none``.  The caller pushes raw IQ ``Record``s onto
    the returned stream (``Stream.POLICY_DROP_OLDEST`` — a slow block side
    must never stall the radio thread) and starts ``rt``.
    """
    if spec.topology not in TOPOLOGIES:
        raise ValueError(f"unknown topology {spec.topology!r}")
    if spec.topology == TOPOLOGY_NONE:
        return None

    from . import (
        ChannelizerBlock, ChannelizerBlockConfig,
        DecoderBlock, DecoderBlockConfig,
        MSK144DetectorBlock, MSK144DetectorBlockConfig,
        JsonlSink, JsonlSinkConfig,
        NoiseBlankerBlock, NoiseBlankerBlockConfig,
        Stream, TeeBlock, TeeBlockConfig,
        make_sample_stream,
    )

    sr = int(spec.sample_rate_hz)
    gpu = spec.topology == TOPOLOGY_GPU

    # Blanker first, as in legacy (blank before ring + channelizer).
    nb = rt.add(NoiseBlankerBlock("nb"), NoiseBlankerBlockConfig(
        input_port_name="iq_in", output_port_name="iq",
        blanker_name=spec.blanker_name, sample_rate_hz=sr,
        nb_factor=float(spec.nb_factor), get_timeout_s=0.05,
    ))
    tee_outs = (["to_chan", "to_dec"] + (["to_tfmf"] if gpu else [])
                + (["to_hist"] if spec.history is not None else []))
    iq_tee = rt.add(TeeBlock("iq_tee"), TeeBlockConfig(
        input_port_name="iq_in", output_port_names=tee_outs, get_timeout_s=0.05,
    ))
    chan = rt.add(ChannelizerBlock("chan"), ChannelizerBlockConfig(
        input_port_name="iq", output_port_name="channels",
        sample_rate_in_hz=sr, channel_offset_hz=spec.channel_offset_hz,
        get_timeout_s=0.05,
    ))
    det = rt.add(MSK144DetectorBlock("det"), MSK144DetectorBlockConfig(
        input_port_name="channels", detection_port_name="detections",
        channel_offset_hz=spec.channel_offset_hz, get_timeout_s=0.05,
    ))
    dec = rt.add(DecoderBlock("dec"), DecoderBlockConfig(
        iq_port_name="iq", detection_port_name="detections",
        decode_port_name="decodes", sample_rate_hz=sr, ring_seconds=15.0,
        max_concurrent_decodes=4, output_dir=str(spec.output_dir),
        center_freq_mhz=spec.center_freq_mhz, get_timeout_s=0.05,
    ))
    consumers = list(spec.decode_consumers)
    sink = rt.add(JsonlSink("decode_sink"), JsonlSinkConfig(
        input_port_name="events", output_path=str(spec.decode_events_jsonl),
        get_timeout_s=0.05,
    ))
    dec_outs = [f"to_c{i}" for i in range(len(consumers))] + ["to_sink"]
    dec_tee = rt.add(TeeBlock("dec_tee"), TeeBlockConfig(
        input_port_name="in", output_port_names=dec_outs, get_timeout_s=0.05,
    ))
    added = [(rt.add(b, c), c) for b, c in consumers]

    iq_in = make_sample_stream(
        "engine_iq_in", queue_depth_seconds=2.0, sample_rate_hz=sr,
        n_samples_per_record=4096, on_full=Stream.POLICY_DROP_OLDEST,
    )
    nb.inputs["iq_in"] = iq_in      # fed externally (no Source block)

    iq_kw = dict(queue_depth_seconds=2.0, sample_rate_hz=sr, n_samples_per_record=4096)
    ev_kw = dict(kind=Stream.KIND_EVENTS, capacity=64, durable=True)
    rt.connect(nb, "iq", iq_tee, "iq_in", **iq_kw)
    rt.connect(iq_tee, "to_chan", chan, "iq", **iq_kw)
    rt.connect(iq_tee, "to_dec", dec, "iq", **iq_kw)
    rt.connect(chan, "channels", det, "channels", queue_depth_seconds=2.0,
               sample_rate_hz=12_000, n_samples_per_record=1024)
    rt.connect(det, "detections", dec, "detections", **ev_kw)
    rt.connect(dec, "decodes", dec_tee, "in", **ev_kw)
    for i, (blk, cfg) in enumerate(added):
        rt.connect(dec_tee, f"to_c{i}", blk, cfg.input_port_name, **ev_kw)
    rt.connect(dec_tee, "to_sink", sink, "events", **ev_kw)

    if spec.history is not None:
        from .history_block import HistoryBlock, HistoryBlockConfig
        hist = rt.add(HistoryBlock("history"), HistoryBlockConfig(
            input_port_name="iq", history=spec.history, get_timeout_s=0.05,
        ))
        rt.connect(iq_tee, "to_hist", hist, "iq", **iq_kw)

    if gpu:
        from .msk144_tfmf_detector_block import MSK144TFMFDetectorBlock, MSK144TFMFDetectorBlockConfig
        tfmf = rt.add(MSK144TFMFDetectorBlock("tfmf"), MSK144TFMFDetectorBlockConfig(
            input_port_name="iq", candidate_port_name="candidates",
            period_secs=15.0, get_timeout_s=0.05,
        ))
        tfmf_sink = rt.add(JsonlSink("tfmf_sink"), JsonlSinkConfig(
            input_port_name="events", output_path=str(spec.tfmf_candidates_jsonl),
            get_timeout_s=0.05,
        ))
        rt.connect(iq_tee, "to_tfmf", tfmf, "iq", **iq_kw)
        rt.connect(tfmf, "candidates", tfmf_sink, "events", **ev_kw)
    return iq_in
