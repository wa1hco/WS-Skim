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
"""WAV file source: load and resample IQ WAVs, replay them step by step, and the
legacy-vs-WSJT-X comparison run.
"""

from .. import rates
import logging
import time
import numpy as np
from scipy.signal import hilbert
import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from .common import _set_dual_pol

logger = logging.getLogger(__name__)


def _resample_linear(samples: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    if src_rate == dst_rate:
        return samples.astype(np.complex64)
    if samples.size == 0:
        return np.array([], dtype=np.complex64)

    out_len = int(round(samples.size * (dst_rate / src_rate)))
    old_x = np.arange(samples.size, dtype=np.float64)
    new_x = np.linspace(0, samples.size - 1, out_len, dtype=np.float64)

    re = np.interp(new_x, old_x, np.real(samples).astype(np.float64))
    im = np.interp(new_x, old_x, np.imag(samples).astype(np.float64))
    return (re + 1j * im).astype(np.complex64)


def _load_wav_complex(path: str, target_rate: int) -> tuple[np.ndarray, int]:
    """Load a WAV file and return complex IQ samples resampled to target_rate.

    Supports both PCM (fmt_code=1) and IEEE float32 (fmt_code=3) WAV files,
    including capture files written by capture.save_capture().
    """
    import struct as _struct

    with open(path, 'rb') as f:
        file_data = f.read()

    if file_data[:4] != b'RIFF' or file_data[8:12] != b'WAVE':
        raise ValueError(f"Not a RIFF/WAVE file: {path}")

    pos = 12
    fmt_code = channels = src_rate = sample_width = None
    audio_bytes = None
    while pos < len(file_data) - 8:
        chunk_id   = file_data[pos:pos+4]
        chunk_size = _struct.unpack_from('<I', file_data, pos+4)[0]
        pos += 8
        if chunk_id == b'fmt ':
            fmt_code    = _struct.unpack_from('<H', file_data, pos)[0]
            channels    = _struct.unpack_from('<H', file_data, pos+2)[0]
            src_rate    = _struct.unpack_from('<I', file_data, pos+4)[0]
            sample_width = _struct.unpack_from('<H', file_data, pos+14)[0] // 8
        elif chunk_id == b'data':
            audio_bytes = file_data[pos:pos+chunk_size]
        pos += chunk_size

    if audio_bytes is None or fmt_code is None:
        raise ValueError(f"Malformed WAV file: {path}")

    if fmt_code == 3:
        # IEEE float32 — capture files written by capture.save_capture()
        raw = np.frombuffer(audio_bytes, dtype=np.float32)
        data = raw.astype(np.float32)
    elif fmt_code == 1:
        # PCM integer
        if sample_width == 1:
            data = np.frombuffer(audio_bytes, dtype=np.uint8).astype(np.float32)
            data = (data - 128.0) / 128.0
        elif sample_width == 2:
            data = np.frombuffer(audio_bytes, dtype=np.int16).astype(np.float32) / 32768.0
        elif sample_width == 4:
            data = np.frombuffer(audio_bytes, dtype=np.int32).astype(np.float32) / 2147483648.0
        else:
            raise ValueError(f"Unsupported PCM sample width {sample_width}: {path}")
    else:
        raise ValueError(f"Unsupported WAV format code {fmt_code}: {path}")

    if channels == 1:
        # Convert real mono to analytic (single-sideband) IQ.
        # Setting Q=0 leaves a symmetric spectrum whose squared version produces
        # mirror-image tone pairs at negative frequencies, causing the detector to
        # recover a negative fc and mix the signal to the wrong frequency.
        iq0 = hilbert(data.astype(np.float64)).astype(np.complex64)
        iq0 = _resample_linear(iq0, src_rate, target_rate)
        return iq0.reshape(-1, 1).astype(np.complex64), target_rate
    elif channels == 2:
        # Standard single-channel IQ WAV: left=I, right=Q.
        frames = data.reshape(-1, 2)
        iq0 = (frames[:, 0] + 1j * frames[:, 1]).astype(np.complex64)
        iq0 = _resample_linear(iq0, src_rate, target_rate)
        return iq0.reshape(-1, 1).astype(np.complex64), target_rate
    elif channels == 4:
        # Dual-channel IQ WAV: ch0_I, ch0_Q, ch1_I, ch1_Q interleaved per frame.
        frames = data.reshape(-1, 4)
        iq0 = (frames[:, 0] + 1j * frames[:, 1]).astype(np.complex64)
        iq1 = (frames[:, 2] + 1j * frames[:, 3]).astype(np.complex64)
        iq0 = _resample_linear(iq0, src_rate, target_rate)
        iq1 = _resample_linear(iq1, src_rate, target_rate)
        return np.column_stack((iq0, iq1)).astype(np.complex64), target_rate
    else:
        raise ValueError(f"Unsupported WAV channel count {channels} (expected 1, 2, or 4): {path}")


def _polarization_combine(samples: np.ndarray) -> np.ndarray:
    """Pass IQ samples to process_iq_data.

    For dual-pol sources, ``samples`` is shape ``(N, 2)`` complex64 (col 0 = H,
    col 1 = V).  process_iq_data detects the shape and handles both channels.
    For single-pol sources, ``samples`` is ``(N, 1)`` or ``(N,)``.
    """
    return samples


def _reset_wav_timeline(self):
    self._wav_time_cursor = 0.0
    self._sbuf_end   = 0
    self._sbuf_v_end = 0
    self._ch_buf_end = 0
    self._metric_hist_idx = 0
    self._metric_hist_cnt = 0
    self.raw_buffer    = np.array([], dtype=np.complex64)

    # Fill in-place rather than replacing array objects.  pyqtgraph ImageItem
    # may hold a zero-copy raw C pointer into the numpy buffer for deferred
    # QImage rendering; replacing the Python object frees the old buffer while
    # Qt may still be reading it (dangling pointer → segfault on paint event).
    self.spectrogram_data[:]   = -130.0
    self.spec_staging[:]       = -130.0
    self.realtime_data[:]      = -130.0
    # Always clear V spectrograms too — on single-pol WAVs this ensures
    # stale V data from a previous dual-pol run doesn't linger in the panes.
    self.spectrogram_data_v[:] = -130.0
    self.spec_staging_v[:]     = -130.0
    self.realtime_data_v[:]    = -130.0

    self.spec_staging_filled = False
    self.realtime_filled = False
    self.accumulated_noise_floor[:] = -125.0
    self.realtime_noise_floor[:]    = -125.0

    self.spec_boundary = 0
    self._realtime_boundary = 0
    self._sbuf_t0 = 0.0
    self._prev_staging_idx = None
    self._prev_rt_idx      = None

    self.time_in_window = 0.0
    self.next_boundary = self.history_secs

    # Reset ring buffer, detection state, and SNR heatmap history
    self._ch_snr_history_h[:] = 0.0
    self._ch_snr_history_v[:] = 0.0
    self._ch_snr_write_idx  = 0
    self._ch_snr_boundary   = 0
    self._ch_snr_hop_count  = 0
    self._iq_ring[:] = 0
    self._iq_ring_pos = 0
    self._iq_abs_sample = 0
    if getattr(self, '_history', None) is not None:
        self._history.reset(0)
    # Re-anchor the dual-clock TimeBase on WAV (re)load with this run's policy.
    # (The old _iq_t0_wall anchor is gone — TimeBase owns sample→UTC now.)
    self._timebase_anchor_pending = True
    if hasattr(self, '_sync_buf'):
        self._sync_buf[:]   = 0
        self._sync_buf_v[:] = 0
    self._detect_cooldowns = {}
    self._iq_ring_gen = getattr(self, '_iq_ring_gen', 0) + 1
    if hasattr(self, '_jt9_markers'):
        self._jt9_markers.clear()
    # Drain stale queued decode results from the previous WAV (so they don't
    # arrive after _jt9_markers has been cleared), THEN enqueue a clear
    # sentinel.  This runs on the WAV worker thread; decode_panel is a
    # QListWidget and must never be touched off the GUI thread.  The queue is
    # the clean DSP->UI interface — the GUI drain loop in displays.py performs
    # the actual clear on the GUI thread.  The sentinel goes in AFTER the
    # drain so we don't discard it.
    dq = getattr(self, '_decode_queue', None)
    if dq is not None:
        import queue as _q
        while True:
            try:
                dq.get_nowait()
            except _q.Empty:
                break
        dq.put({'clear': True})

    # Reset percentile baseline so the first frames of a new WAV are not
    # compared against a stale noise floor from the previous run.
    # _pct25_ctr drives the gated recompute; resetting to 0 forces an
    # immediate recompute on the very first detection frame.
    self._pct25_ctr = 0
    if hasattr(self, '_pct25'):
        del self._pct25
    self._nb_spec_avg = None   # reset blanker per-bin averages too


def _process_wav_source_step(self):
    wav_path = self.selected_wav_path
    if not wav_path:
        time.sleep(0.1)
        return

    nonce = getattr(self, '_wav_load_nonce', 0)
    nonce_loaded = getattr(self, '_wav_nonce_loaded', -1)

    if self._wav_samples is None or self._wav_path_loaded != wav_path or nonce_loaded != nonce:
        try:
            samples, _ = _load_wav_complex(wav_path, rates.BASE_RATE)
            self._wav_samples = samples
            self._wav_path_loaded = wav_path
            self._wav_index = 0
            self._wav_done = False
            self._wav_nonce_loaded = nonce
            self._wav_run_start_time = datetime.now(timezone.utc)
            _set_dual_pol(self, samples.ndim == 2 and samples.shape[1] == 2)
            # _set_dual_pol already calls _rebuild_channelizer_state which
            # resets _ch_buf_end, _ch_buf_v_end, _sbuf_end, _sbuf_v_end.
            _reset_wav_timeline(self)
            print(f"Loaded WAV source: {wav_path} ({len(samples)} samples @ {self.sample_rate} Hz)"
                  f"{' [dual-pol]' if self.dual_pol else ''}", flush=True)
        except Exception as exc:
            print(f"WAV load error: {exc}", flush=True)
            time.sleep(0.5)
            return

    if self._wav_samples is None or len(self._wav_samples) == 0:
        time.sleep(0.1)
        return

    # Pause when playback has finished (play once, no wrap)
    if getattr(self, '_wav_done', False):
        time.sleep(0.1)
        return

    chunk_size = self.fft_size * 4
    start = self._wav_index
    end = start + chunk_size

    if end > len(self._wav_samples):
        # Final partial chunk
        chunk = self._wav_samples[start:]
        self._wav_index = len(self._wav_samples)
        if chunk.size > 0:
            chunk = _polarization_combine(chunk.astype(np.complex64))
            wav_seconds = float(self._wav_time_cursor)
            ts_int = int(wav_seconds)
            ts_frac = int((wav_seconds - ts_int) * 1e12)
            self.process_iq_data(chunk, ts_int, ts_frac)
        # Mark done and trigger comparison
        self._wav_done = True
        print(f"WAV playback complete: {wav_path}", flush=True)
        threading.Thread(
            target=_run_wav_comparison,
            args=(wav_path, getattr(self, '_wav_run_start_time', None),
                  list(getattr(self, '_jt9_threads', []))),
            daemon=True,
        ).start()
        return

    chunk = _polarization_combine(self._wav_samples[start:end].astype(np.complex64))
    self._wav_index = end

    # WAV samples are already in [-1, 1] from _load_wav_complex — no ingress scaling needed.
    wav_seconds = float(self._wav_time_cursor)
    ts_int = int(wav_seconds)
    ts_frac = int((wav_seconds - ts_int) * 1e12)
    self.process_iq_data(chunk, ts_int, ts_frac)


def _run_wav_comparison(wav_path: str, run_start: datetime | None,
                        jt9_threads: list | None = None) -> None:
    """Read manifest alongside wav_path, compare against decode log, write report.

    Runs in a daemon thread after WAV playback completes.  Writes a timestamped
    report to the detections recordings folder with a per-simulation-file sequence number.
    """
    # Wait for all jt9 decode threads that were running when WAV finished.
    # jt9 has a 20-second timeout; cap our wait at 25 s to avoid hanging forever.
    if jt9_threads:
        print(f"[compare] Waiting for {len(jt9_threads)} pending jt9 thread(s)...", flush=True)
        for t in jt9_threads:
            t.join(timeout=25.0)

    wav_p = Path(wav_path)
    manifest_p = wav_p.with_suffix('.json')
    if not manifest_p.exists():
        print(f"[compare] No manifest found at {manifest_p}, skipping comparison", flush=True)
        return

    try:
        manifest = json.loads(manifest_p.read_text())
    except Exception as exc:
        print(f"[compare] Failed to read manifest: {exc}", flush=True)
        return

    placements = manifest.get("placements", [])

    # Read decode log and launch log, filtered to entries since run_start
    from ...decode.detection import production_output_dir
    detections_dir = production_output_dir()

    def _read_jsonl(path):
        entries = []
        if not path.exists():
            return entries
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if run_start is not None:
                    ts_str = entry.get("timestamp", "")
                    try:
                        entry_dt = datetime.fromisoformat(ts_str)
                        if entry_dt.tzinfo is None:
                            entry_dt = entry_dt.replace(tzinfo=timezone.utc)
                        if entry_dt < run_start:
                            continue
                    except ValueError:
                        pass
                entries.append(entry)
        return entries

    log_path     = detections_dir / 'decodes.jsonl'
    launch_path  = detections_dir / 'launches.jsonl'
    decodes      = _read_jsonl(log_path)
    launches     = _read_jsonl(launch_path)

    # Build message lookup — index by full line and by each whitespace token
    # so that 13-char free-text messages match regardless of jt9 field prefix.
    decode_by_msg: dict[str, list[dict]] = {}
    for dec in decodes:
        raw = dec.get("message", "").strip()
        decode_by_msg.setdefault(raw, []).append(dec)
        for token in raw.split():
            if token != raw:
                decode_by_msg.setdefault(token, []).append(dec)

    freq_tol_khz = 2.0
    time_tol_s   = 1.5

    def _pos_match(pl):
        centre_khz = pl.get("center_hz", 0.0) / 1000.0
        delay_s    = pl.get("delay_s", 0.0)
        best, best_dist = None, float("inf")
        for dec in decodes:
            df = abs(dec.get("fc_khz", float("inf")) - centre_khz)
            dt = abs(dec.get("t_sec",  float("inf")) - delay_s)
            if df <= freq_tol_khz and dt <= time_tol_s:
                dist = (df / freq_tol_khz) ** 2 + (dt / time_tol_s) ** 2
                if dist < best_dist:
                    best_dist, best = dist, dec
        return best

    def _launch_theta(pl):
        """Return theta_deg from the launch log entry nearest to placement pl."""
        centre_khz = pl.get("center_hz", 0.0) / 1000.0
        delay_s    = pl.get("delay_s", 0.0)
        best, best_dist = None, float("inf")
        for lch in launches:
            df = abs(lch.get("radio_khz", float("inf")) - centre_khz)
            dt = abs(lch.get("t_sec",     float("inf")) - delay_s)
            if df <= freq_tol_khz and dt <= time_tol_s:
                dist = (df / freq_tol_khz) ** 2 + (dt / time_tol_s) ** 2
                if dist < best_dist:
                    best_dist, best = dist, lch
        return best.get("theta_deg") if best else None

    lines = []
    lines.append("MSK144 Comparison Report")
    lines.append(f"Simulation : {wav_p.name}")
    lines.append(f"Manifest   : {manifest_p.name}")
    lines.append(f"Generated  : {manifest.get('generated_at', 'unknown')}")
    lines.append(f"Run start  : {run_start.isoformat() if run_start else 'unknown'}")
    if 'noise_floor_dbfs' in manifest:
        lines.append(f"Noise floor: {manifest['noise_floor_dbfs']} dBFS   "
                     f"Atten: {manifest.get('atten_db', '?')} dB")
    else:
        lines.append(f"AWGN SNR   : {manifest.get('awgn_snr_db', '?')} dB   "
                     f"Atten: {manifest.get('atten_db', '?')} dB")
    n_launched   = len(launches)
    n_no_decode  = sum(1 for l in launches if l.get("outcome") == "no_decode")
    n_timeout    = sum(1 for l in launches if l.get("outcome") == "timeout")
    lines.append(f"Decode log : {log_path}  ({len(decodes)} entries in this run)")
    lines.append(f"jt9 launches: {n_launched} total  "
                 f"({len(decodes)} decoded  {n_no_decode} no_decode  {n_timeout} timeout)")
    lines.append("")
    lines.append("Message: A [P/N] ff ttt [P/N] dd www  — freq±kHz  time-ds  SNR±dB  width-ms")
    lines.append("")

    # Detect whether manifest has polarization data (dual-pol WAV)
    _has_pol = any('theta0_deg' in pl for pl in placements)

    col_w = 13
    _pol_hdr = "  θ_gen  θ_meas" if _has_pol else ""
    lines.append(f"{'#':>3}  {'Message':<{col_w}}  {'t (s)':>6}  {'fc (kHz)':>8}  "
                 f"{'gen SNR':>7}  {'wid ms':>7}{_pol_hdr}  Status")
    lines.append("-" * (70 + (16 if _has_pol else 0)))

    n_decoded = n_no_decode = n_missed = 0
    matched_ids: set[int] = set()

    def _snr_str(v):
        if v is None:
            return "      ?"
        # Accept either int or float (older ramp manifests stored snr_db as float).
        return f"{int(round(v)):>+4d} dB"

    def _pol_str(theta_gen, theta_meas):
        if not _has_pol:
            return ""
        g = f"{theta_gen:>5.0f}°" if theta_gen is not None else "    ?"
        m = f"{theta_meas:>5.0f}°" if theta_meas is not None else "    ?"
        return f"  {g}  {m}"

    placements = sorted(placements, key=lambda p: p.get("delay_s", 0.0))

    for i, pl in enumerate(placements):
        msg       = pl.get("msg", "")
        c_khz     = pl.get("center_hz", 0.0) / 1000.0
        delay_s   = pl.get("delay_s", 0.0)
        snr_db    = pl.get("snr_db")
        width_ms  = pl.get("width_ms")
        theta_gen = pl.get("theta0_deg")
        gen_snr   = _snr_str(snr_db)
        width_str = f"{width_ms:>4d} ms" if width_ms is not None else "     ?"
        prefix    = f"{i+1:>3}  {msg:<{col_w}}  {delay_s:>6.2f}  {c_khz:>8.2f}  {gen_snr}  {width_str}"

        hits = decode_by_msg.get(msg, [])
        if hits:
            dec = hits[0]
            # Mark every decode of this message as matched so repeated detections
            # of the same signal don't appear as false alarms.
            for h in hits:
                matched_ids.add(id(h))
            det_t      = dec.get('t_sec')
            theta_meas = dec.get('theta_deg')
            extra      = f"  ×{len(hits)}" if len(hits) > 1 else ""
            lines.append(f"{prefix}{_pol_str(theta_gen, theta_meas)}  DECODED{extra}   "
                         f"(t={det_t:.2f}s  fc={dec.get('radio_khz', dec.get('fc_khz', float('nan'))):.2f} kHz)")
            n_decoded += 1
        else:
            theta_meas_lch = _launch_theta(pl)
            if theta_meas_lch is not None:
                # Detected (jt9 launched) but jt9 did not return the correct message.
                # Check for a wrong-message decode near this placement (position match).
                near = _pos_match(pl)
                if near and id(near) not in matched_ids:
                    matched_ids.add(id(near))
                    det_t = near.get('t_sec')
                    note  = f"  (wrong msg: '{near.get('message','')}'  t={det_t:.2f}s)"
                else:
                    note  = ""
                lines.append(f"{prefix}{_pol_str(theta_gen, theta_meas_lch)}  NO DECODE{note}")
                n_no_decode += 1
            else:
                # No launch found near this placement — signal never reached the detector.
                lines.append(f"{prefix}{_pol_str(theta_gen, None)}  MISSED")
                n_missed += 1

    false_alarms = [d for d in decodes if id(d) not in matched_ids]

    lines.append("")
    lines.append("─" * 70)
    total = len(placements)
    pct   = 100 * n_decoded / total if total else 0
    lines.append(f"Total signals  : {total}")
    lines.append(f"Decoded        : {n_decoded:>3}  ({pct:.0f}%)")
    lines.append(f"No decode      : {n_no_decode:>3}  (detected, jt9 launched, no correct message)")
    lines.append(f"Missed         : {n_missed:>3}  (never detected — below threshold)")
    lines.append(f"jt9 launches   : {n_launched:>3}  "
                 f"({len(decodes)} decoded  {n_no_decode} no_decode  {n_timeout} timeout)")
    if false_alarms:
        lines.append(f"False alarms   : {len(false_alarms):>3}  (decoded with no matching signal)")
        for dec in false_alarms:
            jsnr  = dec.get('jt9_snr_db')
            snr_s = f"  snr={jsnr:+d} dB" if jsnr is not None else ""
            lines.append(f"    t={dec.get('t_sec',0.0):.3f}s  "
                         f"fc={dec.get('fc_khz',0.0):.3f} kHz"
                         f"{snr_s}  '{dec.get('message','')}'")
    lines.append("")

    report_text = "\n".join(lines)
    print(report_text, flush=True)

    # Write report file: {wav_stem}_run{seq:03d}.txt in detections dir
    detections_dir.mkdir(parents=True, exist_ok=True)
    stem = wav_p.stem
    existing = sorted(detections_dir.glob(f"{stem}_run*.txt"))
    seq = len(existing) + 1
    report_path = detections_dir / f"{stem}_run{seq:03d}.txt"
    report_path.write_text(report_text)
    print(f"[compare] Report written: {report_path}", flush=True)
