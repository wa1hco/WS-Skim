# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# Licensed under GPL-3.0-or-later.
"""Characterisation harness for ``process_iq_data`` (R3 stage-split gate).

The stream-oriented refactor (docs/TODO.md R2/R3) splits the legacy
``process_iq_data`` monolith into typed stages.  Each slice must leave the
engine's observable state **bit-identical** to the pre-split code.  This
module replays a fixed IQ fixture through ``process_iq_data`` under a few
scenarios and reduces the resulting Engine state to a dict of per-attribute
digests, which ``tests/test_process_iq_parity.py`` compares against the
golden file captured from the pre-split code
(``tests/fixtures/process_iq_golden.json``).

Determinism:
  * ``time.time`` is frozen (constant) so any stray wall read is call-count
    independent; live chunks carry an explicit arrival stamp
    (``_chunk_rx_wall``) the way the Flex drain loop does.
  * Background work is captured, not run: ``extract_and_decode`` launches,
    TFMF period dispatches and FT8 period dispatches are replaced by
    recorders, and ``threading.Thread`` in the DSP modules runs its target
    synchronously.

Regenerate the golden file only when a behaviour change is intended::

    WS_SKIM_REGEN_PROCESS_IQ_GOLDEN=1 python -m pytest tests/test_process_iq_parity.py
"""
from __future__ import annotations

import hashlib
import json
import sys
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

import numpy as np

REPO = Path(__file__).resolve().parents[1]
FIXTURE_WAV = REPO / "tests" / "fixtures" / "parity_strong10.wav"
GOLDEN = REPO / "tests" / "fixtures" / "process_iq_golden.json"

FROZEN_WALL = 1_780_000_000.0      # 2026-05-28 — a period boundary multiple of 15 s
SCENARIOS = ("wav_mono", "live_mono", "live_dual", "live_blocks_gate", "live_ft8")

# Modules whose global names the stage split may move code into; recorders are
# patched into every one that defines the name, so the harness keeps working as
# code moves between modules.
_DSP_MODULES = ("ws_skim.processing", "ws_skim.iq_stages")


import datetime as _dt


class _FrozenDatetime(_dt.datetime):
    """``datetime`` whose now() is pinned to FROZEN_WALL (legacy hop loop reads
    datetime.now() for burst-context features)."""

    @classmethod
    def now(cls, tz=None):
        return cls.fromtimestamp(FROZEN_WALL, tz)


class _SyncThread:
    """Drop-in for threading.Thread that runs the target inline on start()."""

    def __init__(self, target=None, args=(), kwargs=None, daemon=None, name=None):
        self._target, self._args, self._kwargs = target, args, kwargs or {}
        self.daemon, self.name = daemon, name

    def start(self):
        if self._target is not None:
            self._target(*self._args, **self._kwargs)

    def is_alive(self):
        return False

    def join(self, timeout=None):
        return None


def _summ(v):
    """Reduce a recorder argument to something stable and JSON-able."""
    if isinstance(v, np.ndarray):
        return ["nd", list(v.shape), str(v.dtype), _sha(v)]
    if isinstance(v, str):
        return "<str>"          # paths / timestamp labels vary run to run
    if isinstance(v, (bool, int)) or v is None:
        return v
    if isinstance(v, float):
        return round(v, 9)
    if isinstance(v, (list, tuple)):
        return [_summ(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _summ(x) for k, x in sorted(v.items(), key=lambda kv: str(kv[0]))}
    return type(v).__name__


def _sha(a: np.ndarray) -> str:
    a = np.ascontiguousarray(a)
    # Exact float bits vary with CPU SIMD (the box has AVX-512; GitHub's
    # Ubuntu 24.04 runners do not), so hash a rounded copy.
    if a.size and np.issubdtype(a.dtype, np.floating):
        a = np.round(np.asarray(a, dtype=np.float64), 5)
    elif a.size and np.issubdtype(a.dtype, np.complexfloating):
        a = np.round(np.asarray(a, dtype=np.complex128), 5)
    return hashlib.sha1(a.view(np.uint8).tobytes() if a.size else b"").hexdigest()[:16]


# Wall-clock / identity fields that legitimately differ run to run.
_SKIP_KWARGS = {"engine", "self", "decode_queue", "detect_ts", "detect_wall",
                "wall_clock", "timestamp", "launch_ts"}


def _load_fixture(sample_rate: int) -> np.ndarray:
    from ws_skim.sources.control.wav import _load_wav_complex
    samples, _ = _load_wav_complex(str(FIXTURE_WAV), sample_rate)
    return np.asarray(samples, dtype=np.complex64).ravel()[: int(8.0 * sample_rate)]


# Engine attributes whose state moved into a component (Engine split); still
# compared, read through the Engine's compatibility property.
RELOCATED = ("_block_iq_anchor_wall", "_block_iq_sample_counter")

# Running SNR / sync reductions: shape and fill count stay in the digest,
# but the exact floats still differ on the Python 3.11 numpy wheel after
# 5-decimal rounding (3.10 and 3.12 match).
_LOOSE_FLOAT_STATE = {
    "_ch_snr_history_h", "_ch_snr_history_v",
    "_sync_metric_hist_buf", "_sync_metric_hist_buf_v",
    "_sync_pct25", "_sync_pct25_v",
    "_sync_snr_history_h", "_sync_snr_history_v",
}


def _state_digest(eng) -> dict:
    out = {}
    attrs = dict(vars(eng))
    for k in RELOCATED:
        attrs.setdefault(k, getattr(eng, k))
    for k in sorted(attrs):
        v = attrs[k]
        if isinstance(v, np.ndarray) and v.dtype != object:
            if k in _LOOSE_FLOAT_STATE:
                out[k] = ["nd", list(v.shape), str(v.dtype), int(np.count_nonzero(v))]
            else:
                out[k] = ["nd", list(v.shape), str(v.dtype), _sha(v)]
        elif isinstance(v, bool) or isinstance(v, int):
            out[k] = int(v)
        elif isinstance(v, float):
            out[k] = None if v != v else round(v, 9)
    return out


def run_scenario(name: str, out_dir: Path) -> dict:
    import os
    from ws_skim import processing
    from ws_skim.engine import Engine
    from ws_skim.sources.control.common import _set_dual_pol
    from ws_skim.sources.control.wav import _reset_wav_timeline

    launches, tfmf, ft8 = [], [], []

    def _rec_decode(*args, **kwargs):
        launches.append({
            "args": [_summ(a) for a in args[1:] if not hasattr(a, "put")],
            "kwargs": {k: _summ(v) for k, v in sorted(kwargs.items())
                       if k not in _SKIP_KWARGS and not hasattr(v, "put")},
        })

    def _rec_tfmf(engine, wb_h, wb_v, offset_s, period_idx, period_start_utc):
        tfmf.append([_summ(wb_h), _summ(wb_v), round(float(offset_s), 9), int(period_idx)])
        engine._tfmf_worker_busy = False

    def _rec_ft8(engine):
        ft8.append(int(engine._iq_abs_sample))

    sr = 48_000
    raw = _load_fixture(sr)
    with ExitStack() as st:
        st.enter_context(mock.patch.dict(os.environ, {"MAP144_OUTPUT_DIR": str(out_dir),
                                                      "WS_SKIM_OUTPUT_DIR": str(out_dir)}))
        st.enter_context(mock.patch("time.time", lambda: FROZEN_WALL))
        for modname in _DSP_MODULES:
            mod = sys.modules.get(modname)
            if mod is None:
                try:
                    __import__(modname)
                except ImportError:
                    continue
                mod = sys.modules[modname]
            for attr, rec in (("extract_and_decode", _rec_decode),
                              ("_tfmf_period_worker", _rec_tfmf)):
                if hasattr(mod, attr):
                    st.enter_context(mock.patch.object(mod, attr, rec))
            if hasattr(mod, "datetime") and isinstance(mod.datetime, type):
                st.enter_context(mock.patch.object(mod, "datetime", _FrozenDatetime))
            if hasattr(mod, "threading"):
                st.enter_context(mock.patch.object(mod, "threading",
                                                   mock.Mock(Thread=_SyncThread,
                                                             Lock=__import__("threading").Lock)))
        import ws_skim.decode.ft8_engine as _ft8e
        st.enter_context(mock.patch.object(_ft8e, "maybe_dispatch_period", _rec_ft8))

        eng = Engine(center_freq_mhz=50.260, calling_freq_mhz=50.260,
                     sample_rate=sr, fft_size=2048)
        eng.display_center_freq_mhz = 50.260
        # Engine.__init__ seeds these from datetime.now(); pin them.
        eng.time_in_window = 0.0
        eng.next_boundary = FROZEN_WALL + eng.history_secs
        eng._ch_snr_boundary = int(FROZEN_WALL / eng.history_secs)
        eng.use_blocks = False
        if name == "live_blocks_gate":
            eng.use_blocks = True          # exercise the block-primary skip in the hop loop
        if name == "live_ft8":
            eng.mode = "FT8"
        if name == "live_dual":
            _set_dual_pol(eng, True)
            v = (raw * np.complex64(np.exp(1j * 0.7)) * np.float32(0.5)).astype(np.complex64)
            data = np.stack([raw, v], axis=1)
        else:
            data = raw

        if name == "wav_mono":
            eng.source_mode = "wav"
            _reset_wav_timeline(eng)
            chunk = eng.fft_size * 4
        else:
            eng.source_mode = "radio"
            chunk = 1024                    # Flex drain-loop batch size
        n = data.shape[0]
        for pos in range(0, n, chunk):
            blk = data[pos:pos + chunk]
            if name == "wav_mono":
                ws = float(eng._wav_time_cursor)
                ti = int(ws)
                processing.process_iq_data(eng, blk, ti, int((ws - ti) * 1e12))
            else:
                eng._chunk_rx_wall = FROZEN_WALL + 3.0 + pos / sr
                processing.process_iq_data(eng, blk, 0, 0)

        result = {"state": _state_digest(eng), "launches": launches,
                  "tfmf": tfmf, "ft8": ft8}
    return json.loads(json.dumps(result))


def _first_diff(x, y, path=""):
    if isinstance(x, dict) and isinstance(y, dict):
        for k in sorted(set(x) | set(y)):
            if x.get(k) != y.get(k):
                return _first_diff(x.get(k), y.get(k), f"{path}.{k}")
    if isinstance(x, list) and isinstance(y, list) and len(x) == len(y):
        for i, (p, q) in enumerate(zip(x, y)):
            if p != q:
                return _first_diff(p, q, f"{path}[{i}]")
    return f"{path}: {x!r} != {y!r}"


def diff(golden: dict, got: dict) -> list[str]:
    msgs = []
    for sec in ("launches", "tfmf", "ft8"):
        a, b = golden.get(sec, []), got.get(sec, [])
        if a != b:
            msgs.append(f"{sec}: golden n={len(a)} got n={len(b)}")
            for i, (x, y) in enumerate(zip(a, b)):
                if x != y:
                    msgs.append(f"  {sec}[{i}]: {_first_diff(x, y)}")
                    break
    gs, ss = golden["state"], got["state"]
    for k in sorted(set(gs) | set(ss)):
        if gs.get(k, "<absent>") != ss.get(k, "<absent>"):
            msgs.append(f"state.{k}: {gs.get(k, '<absent>')} != {ss.get(k, '<absent>')}")
    return msgs
