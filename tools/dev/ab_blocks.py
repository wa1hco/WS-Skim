#!/usr/bin/env python3
# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# Licensed under GPL-3.0-or-later.
"""A/B bake-in: legacy MSK144 decode path vs the block pipeline.

The default flip to the block pipeline (docs/TODO.md §13.7 / R3) is gated on
this comparison.  Two modes:

Capture replay (apples to apples)
    Replays one IQ WAV capture through a headless Engine twice — legacy
    detect+decode, then block-primary — each into its own output folder,
    and compares launches, decodes and decoded messages::

        python tools/dev/ab_blocks.py capture.wav [more.wav ...]

    With no arguments a file picker opens and the report is shown in a
    window (double-click friendly).

Live log (alternating sessions)
    Summarises a live ``launches.jsonl`` per pipeline (block launches carry
    ``"pipeline": "blocks"``; untagged launches are legacy) and per UTC hour::

        python tools/dev/ab_blocks.py --live [path/to/launches.jsonl]

Pass/fail rule (capture mode): the block pipeline must decode at least every
message the legacy path decodes (``block ⊇ legacy`` on message text), with no
IQ dropped inside the block graph.  The report says PASS / FAIL per capture.
Needs the MSK144 decoders (msk144 SPD / jt9) to produce decodes; without
them only launch counts are compared.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))


# ── capture replay ───────────────────────────────────────────────────────────

def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _wait_quiet(eng, use_blocks: bool, timeout_s: float = 60.0) -> None:
    """Wait for outstanding decodes: legacy jt9 threads / block decoder pool."""
    deadline = time.monotonic() + timeout_s
    for t in list(getattr(eng, "_jt9_threads", []) or []):
        t.join(timeout=max(0.0, deadline - time.monotonic()))
    if use_blocks:
        rt = eng.block_pipeline.runtime
        quiet_since = None
        while rt is not None and time.monotonic() < deadline:
            busy = any(s.stats().get("depth", 0) for s in rt.streams)
            dec = next((b for b in rt.blocks if b.name == "dec"), None)
            if dec is not None:
                busy = busy or any(t.is_alive() for t in getattr(dec, "_workers", []) or [])
            if busy:
                quiet_since = None
            elif quiet_since is None:
                quiet_since = time.monotonic()
            elif time.monotonic() - quiet_since > 3.0:
                break
            time.sleep(0.1)
    time.sleep(0.5)


def _pace(eng, max_depth: int = 4, timeout_s: float = 5.0) -> None:
    """Hold the replay so the block graph's IQ queues never overflow (an
    overflow would drop IQ and handicap the block side unfairly)."""
    rt = eng.block_pipeline.runtime
    if rt is None:
        return
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if all(s.stats().get("depth", 0) <= max_depth for s in rt.streams):
            return
        time.sleep(0.005)


def replay(wav: Path, use_blocks: bool, out_dir: Path,
           center_freq_mhz: float = 50.260, calling_freq_mhz: float = 50.260) -> dict:
    """Replay ``wav`` through one path; return its counts."""
    os.environ["WS_SKIM_OUTPUT_DIR"] = str(out_dir)
    os.environ["WS_SKIM_OUTPUT_DIR"] = str(out_dir)
    import numpy as np
    from ws_skim.engine import Engine
    from ws_skim.sources.control.wav import _load_wav_complex, _polarization_combine, _reset_wav_timeline
    from ws_skim.sources.control.common import _set_dual_pol

    eng = Engine(center_freq_mhz=center_freq_mhz, calling_freq_mhz=calling_freq_mhz,
                 sample_rate=48_000, fft_size=2048)
    eng.display_center_freq_mhz = float(center_freq_mhz)
    eng.use_blocks = bool(use_blocks)
    samples, _ = _load_wav_complex(str(wav), eng.sample_rate)
    _set_dual_pol(eng, samples.ndim == 2 and samples.shape[1] == 2)
    _reset_wav_timeline(eng)
    eng.source_mode = "wav"
    eng.selected_wav_path = str(wav)
    eng._wav_run_start_time = datetime.now(timezone.utc)
    t0 = time.monotonic()
    chunk = eng.fft_size * 4
    n_dropped = 0
    try:
        for pos in range(0, len(samples), chunk):
            blk = _polarization_combine(samples[pos:pos + chunk].astype(np.complex64))
            ws = float(eng._wav_time_cursor)
            ti = int(ws)
            eng.process_iq_data(blk, ti, int((ws - ti) * 1e12))
            if use_blocks:
                _pace(eng)
        _wait_quiet(eng, use_blocks)
        rt = eng.block_pipeline.runtime
        if rt is not None:
            n_dropped = sum(int(s.stats().get("n_dropped", 0)) for s in rt.streams)
        block_failed = use_blocks and not eng.use_blocks   # auto-disabled on error
    finally:
        eng.stop_background_workers(timeout_s=10.0)
    launches = _read_jsonl(out_dir / "launches.jsonl")
    decodes = _read_jsonl(out_dir / "decodes.jsonl")
    msgs = Counter(d.get("message", "").strip() for d in decodes if d.get("message"))
    return {
        "path": "blocks" if use_blocks else "legacy",
        "launches": len(launches),
        "decodes": len(decodes),
        "messages": dict(msgs),
        "iq_dropped": n_dropped,
        "block_failed": bool(block_failed),
        "seconds": round(time.monotonic() - t0, 1),
    }


def capture_center_mhz(wav: Path, default: float = 50.260) -> float:
    """Centre frequency from a WS Skim capture's JSON sidecar, if present."""
    side = Path(wav).with_suffix(".json")
    try:
        return float(json.loads(side.read_text())["center_freq_mhz"])
    except Exception:
        return default


def compare_capture(wav: Path, work: Path, calling_freq_mhz: float = 50.260) -> dict:
    fc = capture_center_mhz(wav)
    a = replay(wav, False, work / "legacy", center_freq_mhz=fc, calling_freq_mhz=calling_freq_mhz)
    b = replay(wav, True, work / "blocks", center_freq_mhz=fc, calling_freq_mhz=calling_freq_mhz)
    la, lb = set(a["messages"]), set(b["messages"])
    missing = sorted(la - lb)
    ok = not missing and not b["iq_dropped"] and not b["block_failed"]
    return {"capture": str(wav), "legacy": a, "blocks": b,
            "shared": sorted(la & lb), "legacy_only": missing,
            "blocks_only": sorted(lb - la), "pass": ok}


def format_capture(r: dict) -> str:
    a, b = r["legacy"], r["blocks"]
    lines = [f"Capture: {Path(r['capture']).name}",
             f"  {'':10s}{'launches':>10s}{'decodes':>10s}{'messages':>10s}",
             f"  {'legacy':10s}{a['launches']:>10d}{a['decodes']:>10d}{len(a['messages']):>10d}",
             f"  {'blocks':10s}{b['launches']:>10d}{b['decodes']:>10d}{len(b['messages']):>10d}",
             f"  shared messages: {len(r['shared'])}"]
    if r["legacy_only"]:
        lines.append("  decoded by legacy only: " + ", ".join(r["legacy_only"]))
    if r["blocks_only"]:
        lines.append("  decoded by blocks only: " + ", ".join(r["blocks_only"]))
    if b["iq_dropped"]:
        lines.append(f"  WARNING: block graph dropped {b['iq_dropped']} IQ records")
    if b["block_failed"]:
        lines.append("  WARNING: the block pipeline raised and switched itself off")
    lines.append("  RESULT: " + ("PASS" if r["pass"] else "FAIL"))
    return "\n".join(lines)


# ── live log ─────────────────────────────────────────────────────────────────

def summarise_live(launches_jsonl: Path) -> dict:
    """Launch/decode counts per pipeline and per UTC hour from launches.jsonl."""
    per = defaultdict(lambda: defaultdict(lambda: Counter()))
    for e in _read_jsonl(launches_jsonl):
        pipe = e.get("pipeline", "legacy")
        ts = str(e.get("detect_ts") or e.get("timestamp") or e.get("launch_ts") or "")
        hour = ts[:13] if len(ts) >= 13 else "unknown"
        per[pipe][hour]["launches"] += 1
        if e.get("outcome") == "decoded":
            per[pipe][hour]["decodes"] += 1
    return {p: {h: dict(c) for h, c in sorted(hours.items())} for p, hours in per.items()}


def format_live(s: dict) -> str:
    lines = []
    for pipe in ("legacy", "blocks"):
        hours = s.get(pipe, {})
        tot_l = sum(h.get("launches", 0) for h in hours.values())
        tot_d = sum(h.get("decodes", 0) for h in hours.values())
        rate = f"{100.0 * tot_d / tot_l:.1f}%" if tot_l else "—"
        lines.append(f"{pipe}: {len(hours)} hour(s), {tot_l} launches, {tot_d} decodes, "
                     f"decode rate {rate}")
        for h, c in hours.items():
            lines.append(f"    {h}  launches {c.get('launches', 0):5d}  decodes {c.get('decodes', 0):4d}")
    return "\n".join(lines)


# ── entry points ─────────────────────────────────────────────────────────────

def run_captures(wavs: list[Path], json_out: Path | None = None,
                 calling_freq_mhz: float = 50.260) -> tuple[str, bool]:
    reports, texts = [], []
    with tempfile.TemporaryDirectory(prefix="ws_skim_ab_") as td:
        for i, w in enumerate(wavs):
            r = compare_capture(Path(w), Path(td) / f"c{i}", calling_freq_mhz)
            reports.append(r)
            texts.append(format_capture(r))
    ok = all(r["pass"] for r in reports)
    texts.append(f"\nOVERALL: {'PASS' if ok else 'FAIL'} ({sum(r['pass'] for r in reports)}/{len(reports)} captures)")
    if json_out:
        json_out.write_text(json.dumps(reports, indent=1))
    return "\n\n".join(texts), ok


def _gui() -> int:
    from PyQt5 import QtCore, QtWidgets
    _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)  # noqa: F841
    start = str(Path.home())
    try:
        from ws_skim import user_paths as _up
        for name in ("captures_dir", "recordings_dir"):
            if hasattr(_up, name):
                start = str(getattr(_up, name)())
                break
    except Exception:
        pass
    ask = QtWidgets.QMessageBox()
    ask.setWindowTitle("WS Skim A/B test")
    ask.setText("Compare the current MSK144 decoder with the new pipeline.")
    rec_btn = ask.addButton("Compare on recordings…", QtWidgets.QMessageBox.AcceptRole)
    live_btn = ask.addButton("Summarise live sessions", QtWidgets.QMessageBox.ActionRole)
    ask.addButton(QtWidgets.QMessageBox.Cancel)
    ask.exec_()
    if ask.clickedButton() is live_btn:
        from ws_skim.decode.msk144_detection import production_output_dir
        text = format_live(summarise_live(production_output_dir() / "launches.jsonl"))
        box = QtWidgets.QMessageBox()
        box.setWindowTitle("WS Skim A/B test — live sessions")
        box.setText(text.split("\n")[0] + "\n" + next(
            (ln for ln in text.splitlines() if ln.startswith("blocks:")), "blocks: no sessions yet"))
        box.setDetailedText(text)
        box.exec_()
        print(text)
        return 0
    if ask.clickedButton() is not rec_btn:
        return 1
    files, _ = QtWidgets.QFileDialog.getOpenFileNames(
        None, "Pick IQ captures for the A/B test", start, "IQ WAV (*.wav)")
    if not files:
        return 1
    QtWidgets.QApplication.setOverrideCursor(QtWidgets.QCursor(QtCore.Qt.WaitCursor))
    try:
        text, ok = run_captures([Path(f) for f in files])
    finally:
        QtWidgets.QApplication.restoreOverrideCursor()
    box = QtWidgets.QMessageBox()
    box.setWindowTitle("WS Skim A/B test — " + ("PASS" if ok else "FAIL"))
    box.setText("PASS" if ok else "FAIL")
    box.setDetailedText(text)
    box.exec_()
    print(text)
    return 0 if ok else 2


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("wav", nargs="*", type=Path, help="IQ WAV capture(s)")
    ap.add_argument("--live", nargs="?", const="", default=None,
                    help="summarise a live launches.jsonl (default: production log)")
    ap.add_argument("--json", type=Path, help="also write the capture report as JSON")
    ap.add_argument("--calling-freq-mhz", type=float, default=50.260,
                    help="MSK144 calling frequency the capture was made on (default 50.260)")
    args = ap.parse_args(argv)
    if args.live is not None:
        if args.live:
            path = Path(args.live)
        else:
            from ws_skim.decode.msk144_detection import production_output_dir
            path = production_output_dir() / "launches.jsonl"
        print(format_live(summarise_live(path)))
        return 0
    if not args.wav:
        return _gui()
    text, ok = run_captures(args.wav, args.json, args.calling_freq_mhz)
    print(text)
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
