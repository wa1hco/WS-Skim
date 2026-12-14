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
"""DSP engine — no Qt imports.  Base class for WSSkimVisualizer(Engine, QMainWindow)."""

from . import env as _ws_env
import datetime
import logging
import queue
import threading
import time
import weakref

import numpy as np

from .dsp.channelizer import design_channelizer_filter, make_channelizer_state, N_CHANNELS
from .timebase import TimeBase
# The block runtime (incl. the engine-bridge sink) is its own component now.
from .block_pipeline import BlockPipeline, _make_engine_bridge_sink_class  # noqa: F401
from .processing import (
    process_iq_data as _process_iq_data,
    advance_iq_silence as _advance_iq_silence,
    N_SNR_HIST, CH_DETECT_SIZE, _METRIC_HIST_DEPTH,
)

log = logging.getLogger(__name__)

# Live Engine instances, so tests and process-exit can join leftover
# background workers (TFMF display, extract_and_decode / jt9).
_LIVE_ENGINES: weakref.WeakSet = weakref.WeakSet()


# Phase 4 cut-over feature flag.  Semantics changed 2026-05-17:
#
#   ``WS_SKIM_USE_BLOCKS=1``  → **block-primary mode** (Option 2).
#       Legacy ``_process_iq_data`` runs only its noise blanker +
#       channelizer + waterfall sections; the detect+decode hop loop
#       is bypassed (see processing.py around the
#       ``while self._ch_buf_end >= CH_DETECT_SIZE`` gate).  The Block
#       runtime is authoritative for detection + decode, writes
#       WAVs / decodes.jsonl / launches.jsonl to the legacy location
#       (``MSK144/detections/``), and pushes decode dicts into
#       ``engine._decode_queue`` so the existing GUI decode panel +
#       PSKReporter + WSJT-X UDP + DXcluster reporting keep working.
#
#   ``WS_SKIM_USE_BLOCKS=0`` (default) → legacy detect+decode owns the
#       run, no Block runtime is started.  Used as a kill-switch
#       during the cut-over debug window: flip back to 0 if the Block
#       path misbehaves and the engine reverts to the historical path
#       with no code change required.
#
# This is the Option 2 cut-over — previously the flag enabled shadow
# mode where both paths ran in parallel.  Shadow mode is gone; the
# block-primary semantics replace it.  Phase 5 cleanup (#13–#16)
# eventually removes the legacy detect/decode code and the flag
# becomes a no-op.
#
# See:
#   - docs/TODO.md §13.7 cut-over strategy options
#   - project_map144_parity_roadmap memory for the parity goal
_USE_BLOCKS_ENV = "USE_BLOCKS"   # WS_SKIM_USE_BLOCKS or MAP144_USE_BLOCKS


def _env_use_blocks() -> bool:
    raw = _ws_env.getenv(_USE_BLOCKS_ENV, "")
    if not raw:
        return False
    return raw.strip().lower() in ("1", "true", "yes", "on")


class Engine:
    """DSP engine: holds all numpy state and the IQ processing pipeline.

    No PyQt5 imports.  ``WSSkimVisualizer`` subclasses this for the GUI; IQ
    ingress calls ``process_iq_data`` (implemented in ``processing.py``).

    Phase 4 cut-over (option 1, shadow mode)
    ----------------------------------------
    When ``self.use_blocks`` is True (set via ``WS_SKIM_USE_BLOCKS=1`` env var
    or directly by callers / tests), an internal Block runtime is started
    on first IQ tick and runs *alongside* the legacy DSP path.  Both
    consume the same IQ; the legacy path remains authoritative for GUI
    state / decode reporting; the Block path writes its own decodes.jsonl
    into ``MSK144/detections/blocks/`` for offline comparison.

    This is the lowest-risk first step toward full cut-over — easy rollback,
    no behaviour change when the flag is off.
    """

    # Class-level default.  ``__init__`` overrides from the env var so a
    # process started with ``WS_SKIM_USE_BLOCKS=1`` automatically enables
    # shadow mode without any code change.
    use_blocks: bool = False

    def __init__(self, center_freq_mhz=50.260, sample_rate=48000, fft_size=2048,
                 bind_client_id=None, nb_factor=6.0, calling_freq_mhz=50.260):
        self.center_freq_mhz = center_freq_mhz
        self.calling_freq_mhz = calling_freq_mhz
        self.sample_rate = sample_rate
        self.fft_size = fft_size
        self.bind_client_id = bind_client_id
        self.nb_factor   = nb_factor   # K threshold, H channel
        self.nb_factor_v = nb_factor   # K threshold, V channel (dual-pol)
        self.history_secs = 15
        self.blocks_per_sec = self.sample_rate / (self.fft_size // 2)
        self.max_history = int(round(self.history_secs * self.blocks_per_sec))
        self.max_time = self.history_secs
        self.running = True
        self.source_mode = "idle"
        self.selected_wav_path = None
        self._radio_started = False
        self._wav_samples = None
        self._wav_path_loaded = None
        self._wav_index = 0
        self._wav_time_cursor = 0.0
        self._wav_done = False
        self._wav_load_nonce = 0
        self._wav_nonce_loaded = -1
        self._wav_run_start_time = None
        self.radio_client = None
        self.airspy_client = None
        self._airspy_started = False
        self.rtlsdr_client = None
        self._rtlsdr_started = False
        self.sdrangel_client   = None
        self.sdrangel_client_v = None
        self._sdrangel_started = False
        self.sdrconnect_client = None
        self._sdrconnect_started = False

        # Overlap-add buffer for waterfall FFT (H, and V for dual-pol)
        _sbuf_cap = self.fft_size * 6
        self._sbuf = np.zeros(_sbuf_cap, dtype=np.complex64)
        self._sbuf_end = 0
        self._sbuf_t0  = 0.0   # wall-clock time of _sbuf[0], anchored to VITA timestamps
        self._sbuf_v = np.zeros(_sbuf_cap, dtype=np.complex64)
        self._sbuf_v_end = 0

        # Noise blanker state — H channel
        self._nb_env           = None   # running mean magnitude (signal+noise, display)
        self._nb_floor         = None   # noise floor from per-bin mean (display)
        self._nb_wideband_floor = None  # noise floor from median across bins (robust estimator)
        self._nb_lowlevel_frac  = 0.75  # fraction of bins below threshold (estimate quality)
        self._nb_spec_avg = None   # per-bin running average power, shape (NB_FFT_SIZE,)
        self._nb_last_P   = None   # per-bin power of the most recent block (display)
        self._nb_last_hot = 0      # hot-bin count of the most recent block (display)
        self._nb_blanked_count = 0
        self._nb_total_count = 0
        # Running median of per-block RMS amplitudes — updated unconditionally from every
        # block (impulse or noise) so it converges to the true noise RMS regardless of how
        # many impulse blocks are present.  Used as the broadband-gate reference and TD
        # amplitude threshold; immune to the per-bin average inflation problem.
        self._nb_blkrms_median = None

        # Noise blanker state — V channel (dual-pol, independent detection).
        # Mirrors every per-channel field above with a ``_v`` suffix so the
        # Linrad and NR0V backends can run parallel H and V detection
        # pipelines without hidden state sharing.
        self._nb_env_v            = None
        self._nb_floor_v          = None
        self._nb_wideband_floor_v = None
        self._nb_lowlevel_frac_v  = 0.75
        self._nb_spec_avg_v       = None
        self._nb_last_P_v         = None
        self._nb_last_hot_v       = 0
        self._nb_blkrms_median_v  = None
        self._nb_last_blanked_P_v = None

        # Selected noise-blanker backend.  State above is owned by the engine
        # so display/reset paths are unchanged across backends; the backend
        # itself is swappable at runtime via ``set_blanker(name)``.
        from .dsp.noise_blanker import LinradBlanker
        self.blanker = LinradBlanker()

        # Operating mode (ft8_engine.MODES).  MSK144 runs the burst
        # detect/decode path; FT8/FT4 skip it and search each UTC period
        # for Costas sync instead.  Switch with set_mode().
        # ``mode`` is the primary mode (it picks the Band list and blanker);
        # ``period_modes`` are the FT8/FT4 modes decoded side by side from
        # the one receiver, each on its own period clock and worker thread.
        self.mode = "MSK144"
        self.period_modes: tuple[str, ...] = ()
        self._ft8_result = None        # newest ft8_engine.PeriodResult, any mode
        self._ft8_results: dict = {}   # mode -> newest PeriodResult of that mode
        self._ft8_busy_by: dict = {}   # mode -> worker running
        self._ft8_last_by: dict = {}   # mode -> last dispatched period index
        self._ft8_threads: dict = {}   # mode -> newest worker thread
        self._ft8_histories: dict = {}  # mode -> ft8_engine.DecodeHistory
        self._ft8_thread: threading.Thread | None = None

        # Time-domain magnitude display buffer (200 ms circular) — H and V
        # _td_mag_buf*     : post-blanker (cleaned signal, for waveform display)
        # _td_mag_buf_raw* : pre-blanker  (raw ADC amplitude, for peak/headroom display)
        _td_n = int(0.200 * self.sample_rate)
        self._td_mag_buf     = np.zeros(_td_n, dtype=np.float32)
        self._td_mag_pos     = 0
        self._td_mag_buf_raw = np.zeros(_td_n, dtype=np.float32)
        self._td_mag_pos_raw = 0
        self._td_mag_buf_v   = np.zeros(_td_n, dtype=np.float32)
        self._td_mag_pos_v   = 0
        self._td_mag_buf_raw_v = np.zeros(_td_n, dtype=np.float32)
        self._td_mag_pos_raw_v = 0

        current_time = datetime.datetime.now().timestamp()
        self.time_in_window = current_time % self.history_secs
        self.next_boundary = current_time + (self.history_secs - self.time_in_window)

        # Accumulated spectrogram buffers — H (and V for dual-pol)
        self.spectrogram_data = np.full((self.max_history, self.fft_size), -130.0)
        self.spec_staging = np.full((self.max_history, self.fft_size), -130.0)
        self.spec_boundary = int(current_time / self.history_secs)
        self.spec_staging_filled = False
        self.spectrogram_data_v = np.full((self.max_history, self.fft_size), -130.0)
        self.spec_staging_v     = np.full((self.max_history, self.fft_size), -130.0)

        # Real-time spectrogram buffers — H (and V for dual-pol)
        self.realtime_data = np.full((self.max_history, self.fft_size), -130.0)
        self.realtime_time = self.history_secs
        self.realtime_filled = False
        self._realtime_dirty = False
        self._realtime_boundary = self.spec_boundary
        self.realtime_data_v = np.full((self.max_history, self.fft_size), -130.0)

        # Gap-fill cursors — track last written row index for each spectrogram.
        # Reset to None at each boundary so gap-fill doesn't bridge across windows.
        self._prev_staging_idx = None   # accumulated spectrogram
        self._prev_rt_idx      = None   # real-time spectrogram

        # Noise floor arrays
        self.accumulated_noise_floor = np.full(self.fft_size, -125.0)
        self.realtime_noise_floor = np.full(self.fft_size, -125.0)

        # Channelizer state.
        # channel_offset_hz = (calling_freq - pan_center) + 1500 Hz.
        #
        # In USB radio, signal energy is 1500 Hz above the dial frequency.
        # A station with dial at calling_freq + k kHz transmits at
        # calling_freq + k*1000 + 1500 Hz.  The +1500 places each channel NCO
        # exactly where that energy arrives in the IF.
        #
        # (calling_freq - pan_center) compensates when the panadapter isn't
        # exactly on the calling frequency.
        #
        # If center_freq_mhz is updated at runtime (Flex pan moves), call
        # _rebuild_channelizer_state() to recompute the NCO.
        # dual_pol: True when the source delivers H and V channels.
        # Set by the source adapter before IQ ingress begins.
        self.dual_pol = False

        self._ch_taps = design_channelizer_filter(self.sample_rate)
        _ch_offset_hz = (self.calling_freq_mhz - self.center_freq_mhz) * 1e6 + 1500.0
        self._ch_state = make_channelizer_state(
            N_CHANNELS, self._ch_taps, self.sample_rate,
            channel_offset_hz=_ch_offset_hz,
        )
        self._ch_state_v = make_channelizer_state(
            N_CHANNELS, self._ch_taps, self.sample_rate,
            channel_offset_hz=_ch_offset_hz,
        )
        # Room for one chunk's channelizer output on top of a detect block;
        # scales with the IQ rate (the channelizer decimates by a fixed 4).
        _ch_buf_cap = CH_DETECT_SIZE + 2048 * max(1, -(-int(self.sample_rate) // 48000))
        self._ch_buf   = np.zeros((N_CHANNELS, _ch_buf_cap), dtype=np.complex64)
        self._ch_buf_end = 0
        self._ch_buf_v = np.zeros((N_CHANNELS, _ch_buf_cap), dtype=np.complex64)
        self._ch_buf_v_end = 0

        # --- live audio export to WSJT-X (per-RF-port PipeWire sinks) --------
        # Read-only tap of each RF port's calling channel (row 0).  The exporters
        # are created by sources.control.common._setup_wsjtx_audio_export when the B210 starts
        # (default-on on Linux), keyed by RF-port index:
        #     0 -> ch_out   (RX0)        sink 'map144_RF0'
        #     1 -> ch_out_v (RX1)        sink 'map144_RF1'  (dual-channel only)
        # Empty for sources/platforms where the bridge isn't active.  See
        # wsjtx_audio_export.py.
        self._calling_ch_idx = 0          # ch_signed=0 = calling channel = row 0
        self._wsjtx_exports  = {}         # {rf_port_idx: WsjtxAudioExporter}

        # Metric history (rolling 25th-percentile baseline) — independent per pol
        self._metric_hist_buf   = np.zeros((_METRIC_HIST_DEPTH, N_CHANNELS), dtype=np.float32)
        self._metric_hist_idx   = 0
        self._metric_hist_cnt   = 0
        self._metric_hist_buf_v = np.zeros((_METRIC_HIST_DEPTH, N_CHANNELS), dtype=np.float32)
        self._metric_hist_idx_v = 0
        self._metric_hist_cnt_v = 0

        # Coherent-sync detector state (Step 1 of sensitivity-improvement plan).
        # Runs in parallel with the squared-FFT detector; pair_metric is the
        # max of (squared-domain dB, sync-correlator dB) so a hit on either
        # path triggers the cluster gate.  Coherent integration over the
        # 16-chip MSK144 sync buys ~6 dB over the squared-domain ±1 kHz tone
        # detector at low SNR (closes the 6 dB gap measured against WSJT-X
        # in the ramp-test framework).
        # Dedicated per-channel rolling ring of NSPM samples for the sync
        # correlator.  Updated each input chunk (FIFO shift-and-append) so it
        # always holds the most recent 72 ms regardless of how the per-channel
        # detection buffer (_ch_buf) is being drained.  This is essential for
        # live sources with small chunks (Flex VITA packets, ~60 channelized
        # samples per call): _ch_buf never accumulates NSPM samples before the
        # hop loop drains it, so reading directly from _ch_buf would skip the
        # sync correlator entirely under live operation — leaving stale
        # cached metrics that render as horizontal bands in the sync heatmap.
        # The channelizer already places signal energy at DC in each channel
        # output, so no pre-mix is needed before correlation.
        from .decode.msk144_spd import NSPM as _SYNC_NSPM
        self._sync_buf       = np.zeros((N_CHANNELS, _SYNC_NSPM), dtype=np.complex64)
        self._sync_buf_v     = np.zeros((N_CHANNELS, _SYNC_NSPM), dtype=np.complex64)
        self._sync_metric_hist_buf   = np.zeros((_METRIC_HIST_DEPTH, N_CHANNELS), dtype=np.float32)
        self._sync_metric_hist_idx   = 0
        self._sync_metric_hist_cnt   = 0
        self._sync_metric_hist_buf_v = np.zeros((_METRIC_HIST_DEPTH, N_CHANNELS), dtype=np.float32)
        self._sync_metric_hist_idx_v = 0
        self._sync_metric_hist_cnt_v = 0
        # Per-hop sync metric history for the dedicated sync-detector heatmap
        # (mirrors _ch_snr_history_h/v which the squared-FFT detector writes).
        # Same axes: rows = hops, cols = channels; row index is the hop count
        # modulo N_SNR_HIST.  Hop counter resets to 0 at each 15-s boundary
        # cross so a fresh period always starts filling at row 0.
        self._sync_snr_history_h = np.full((N_SNR_HIST, N_CHANNELS), -999.0, dtype=np.float32)
        self._sync_snr_history_v = np.full((N_SNR_HIST, N_CHANNELS), -999.0, dtype=np.float32)
        self._ch_snr_hop_count = 0

        # TFMF display state — surface and candidates produced once per 15-s
        # boundary from the post-blanker 48 kHz IQ ring (see _build_tfmf_display_surface
        # in processing.py).  No accumulation buffer here — the ring already
        # holds the wideband IQ.  The wideband CPU compute is heavy (~7 s) so it
        # runs in a background thread; `_tfmf_worker_busy` gates re-entry so we
        # drop the next period rather than queuing back-to-back computes.
        self._tfmf_surface_h      = None   # float32 (n_win, n_bins) SNR dB, freq-axis fftshifted
        self._tfmf_candidates_h   = []
        self._tfmf_surface_dirty_h = False
        self._tfmf_surface_v      = None
        self._tfmf_candidates_v   = []
        self._tfmf_surface_dirty_v = False
        self._tfmf_worker_busy    = False
        # Wall-clock timestamp of the last TFMF compute dispatch.  Used by
        # the periodic-trigger gate in process_iq_data to throttle redisplays
        # to ~_TFMF_REDISPLAY_INTERVAL_S.
        self._tfmf_last_dispatch_time = 0.0
        # Time in seconds into the current 15-s period at which the first
        # sample of each polarisation's surface was captured.  Non-zero only
        # when the engine started mid-period and we don't have IQ all the
        # way back to the period boundary; displays.py shifts the image
        # rect right by this much so it lands at the correct period-relative
        # time.
        self._tfmf_surface_offset_s_h = 0.0
        self._tfmf_surface_offset_s_v = 0.0
        # Accumulating candidate list for the current period.  Each dispatch
        # extends this with candidates whose time_s falls in the
        # newly-covered region (past _tfmf_period_max_t_*); already-published
        # circles do NOT move when the surface is re-rendered with a longer
        # median window.  Cleared on period rollover.
        self._tfmf_period_candidates_h = []
        self._tfmf_period_candidates_v = []
        self._tfmf_period_max_t_h = 0.0   # seconds-into-period covered so far
        self._tfmf_period_max_t_v = 0.0
        self._tfmf_period_idx_h   = -1    # period index of the current accum
        self._tfmf_period_idx_v   = -1

        # Pre-computed FFT window
        self._fft_window = np.hanning(self.fft_size).astype(np.float32)
        self._window_gain = float(np.sqrt(np.mean(self._fft_window ** 2)))

        # Per-channel SNR history for detection heatmap — independent H and V.
        self._ch_snr_history_h = np.full((N_SNR_HIST, N_CHANNELS), -999.0, dtype=np.float32)
        self._ch_snr_history_v = np.full((N_SNR_HIST, N_CHANNELS), -999.0, dtype=np.float32)
        self._ch_snr_write_idx = 0
        self._ch_snr_boundary  = int(current_time / self.history_secs)

        # IQ ring buffer — shape (ring_n, 2): col 0 = H, col 1 = V.
        # Single-pol sources write zeros to col 1; the ring read is shape-agnostic.
        # 30 seconds covers current 15s window + previous 15s window so both
        # Fast Graph panes can trigger analysis.
        _ring_n = int(30 * self.sample_rate)
        self._iq_ring = np.zeros((_ring_n, 2), dtype=np.complex64)
        self._iq_ring_pos = 0
        self._iq_abs_sample = 0
        # Averaging history (history_ring.HistoryRing): allocated only when a
        # Q65 / JT65 / JT4 mode is enabled (history_ring.configure_engine_history);
        # None otherwise, so FT8 / FT4 / MSK144 runs carry no extra memory.
        self._history = None
        self._history_modes = ()
        # Averaging modes the hook detects.  ``average_menu`` is the Mode
        # menu's choice ("Q65-60", "JT65"; see set_average_modes),
        # ``average_submodes`` the operator's letters ({"Q65": "C"}), and
        # ``average_modes`` the mode-table names those resolve to
        # ("Q65-60C").  Empty by default, so FT8 / FT4 / MSK144 behave as
        # before; an empty submodes dict means "use the band default".
        # The hook's other state (_average_busy, _average_router, …) is
        # created on first use so the process_iq golden digest stays
        # unchanged (tuples and dicts are not digested).
        self.average_menu = ()
        self.average_submodes = {}
        self.average_modes = ()
        # Dual-clock owner (block-stream-design §3.5).  Anchored to time.time()
        # and re-anchored on every source open (_timebase_anchor_pending) so a
        # WAV-relative anchor cannot leak into a live run (the 2026-05-31 "1970
        # TFMF timestamp" bug).  Period-marked for live to bound long-run drift.
        self.timebase = TimeBase(self.sample_rate, period_secs=15.0)
        self._timebase_anchor_pending = True
        self._detect_cooldowns   = {}
        self._ch_above_thresh    = {}   # ch_k -> consecutive hops above threshold
        self._iq_ring_gen = 0
        self._jt9_threads = []
        self._jt9_markers = []
        self._jt9_marker_next_id = 0
        # (first, last) signed channel this engine may launch decodes on; None
        # = every channel outside the Nyquist guard (see msk_alongside slices).
        self.launch_channel_window: tuple[int, int] | None = None
        self._decode_queue = queue.SimpleQueue()
        self._tfmf_thread: threading.Thread | None = None
        self._background_stopping = False
        _LIVE_ENGINES.add(self)

        # Phase 4 cut-over (shadow mode).  When the env var is set we
        # turn on the parallel Block runtime; tests / direct callers can
        # set ``self.use_blocks = True`` after construction with the same
        # effect.  The Runtime itself is allocated lazily on first IQ
        # tick (inside _block_pump_iq) so process startup cost is zero
        # when the flag is off and small when on.
        self.use_blocks: bool = _env_use_blocks()
        # Block runtime state is owned by the BlockPipeline component (Engine
        # split, docs/TODO.md); the _block_* names below are compat properties.
        self.block_pipeline = BlockPipeline()
        # R2: the source stage's ChunkRecord for the chunk being processed.
        self._last_chunk_record = None
        if self.use_blocks:
            log.info(
                "Engine: block-primary mode ENABLED (env WS_SKIM_%s); legacy "
                "detect+decode hop loop is bypassed — Block runtime is "
                "authoritative for detection + decode",
                _USE_BLOCKS_ENV,
            )

        # Frequency axis
        self.fft_bin_axis_mhz = np.fft.fftshift(
            np.fft.fftfreq(self.fft_size, 1 / self.sample_rate)
        ) / 1e6
        self.freq_axis = self.fft_bin_axis_mhz + self.center_freq_mhz
        self.display_center_freq_mhz = -1.0  # force report_freq() on first display update

    def _log_tag(self) -> str:
        """' (kiwi slot 3)' for the per-slot engines, empty for the main one, so a
        slot starting does not read as the radio engine changing mode or rate."""
        name = getattr(self, "log_name", "")
        return f" ({name})" if name else ""

    def set_sample_rate(self, sample_rate: int) -> bool:
        """Change the IQ rate at run time (48 kHz <-> 96 kHz, see rates.py).

        Call from the thread that feeds :meth:`process_iq_data`, between
        chunks, when the source starts delivering the new rate.  Everything
        sized by the rate is rebuilt empty: the FFT (scaled so a waterfall
        row and bin keep their width), spectrogram and time-domain buffers,
        channelizer, the 30 s IQ ring and the time base (re-anchored on the
        next chunk).  FT8/FT4 restart their period clocks; a period or two
        is lost.  Returns True if the rate changed.
        """
        rate = int(sample_rate)
        if rate <= 0:
            raise ValueError(f"bad sample rate {sample_rate!r}")
        if rate == int(self.sample_rate):
            return False
        log.info("Engine%s: IQ rate %d -> %d Hz", self._log_tag(), int(self.sample_rate), rate)
        base_fft = getattr(self, "_base_fft_size", None)
        if base_fft is None:
            base_fft = self._base_fft_size = int(self.fft_size * 48000 // int(self.sample_rate))
        self.sample_rate = rate
        self.fft_size = max(256, int(base_fft * rate // 48000))
        self.blocks_per_sec = self.sample_rate / (self.fft_size // 2)
        self.max_history = int(round(self.history_secs * self.blocks_per_sec))

        _sbuf_cap = self.fft_size * 6
        self._sbuf = np.zeros(_sbuf_cap, dtype=np.complex64)
        self._sbuf_v = np.zeros(_sbuf_cap, dtype=np.complex64)
        self._sbuf_end = 0
        self._sbuf_v_end = 0

        _td_n = int(0.200 * self.sample_rate)
        for name in ("_td_mag_buf", "_td_mag_buf_raw", "_td_mag_buf_v", "_td_mag_buf_raw_v"):
            setattr(self, name, np.zeros(_td_n, dtype=np.float32))
        self._td_mag_pos = self._td_mag_pos_raw = 0
        self._td_mag_pos_v = self._td_mag_pos_raw_v = 0

        shape = (self.max_history, self.fft_size)
        for name in ("spectrogram_data", "spec_staging", "spectrogram_data_v",
                     "spec_staging_v", "realtime_data", "realtime_data_v"):
            setattr(self, name, np.full(shape, -130.0))
        self.spec_staging_filled = False
        self.realtime_filled = False
        self._realtime_dirty = False
        self._prev_staging_idx = None
        self._prev_rt_idx = None
        self.accumulated_noise_floor = np.full(self.fft_size, -125.0)
        self.realtime_noise_floor = np.full(self.fft_size, -125.0)
        self._fft_window = np.hanning(self.fft_size).astype(np.float32)
        self._window_gain = float(np.sqrt(np.mean(self._fft_window ** 2)))

        self._ch_taps = design_channelizer_filter(self.sample_rate)
        _ch_buf_cap = CH_DETECT_SIZE + 2048 * max(1, -(-int(self.sample_rate) // 48000))
        self._ch_buf = np.zeros((N_CHANNELS, _ch_buf_cap), dtype=np.complex64)
        self._ch_buf_v = np.zeros((N_CHANNELS, _ch_buf_cap), dtype=np.complex64)
        self._rebuild_channelizer_state()

        self._iq_ring = np.zeros((int(30 * self.sample_rate), 2), dtype=np.complex64)
        self._iq_ring_pos = 0
        self._iq_abs_sample = 0
        self._iq_ring_gen = getattr(self, "_iq_ring_gen", 0) + 1
        if getattr(self, "_history", None) is not None:
            from .dsp.history_ring import configure_engine_history
            self._history = None                  # new rate: reallocate
            configure_engine_history(self, self._history_modes)
        self._iq_gaps = []
        self._status_iq_hist = None
        self.timebase = TimeBase(self.sample_rate, period_secs=15.0)
        self._timebase_anchor_pending = True
        try:
            self.blanker.reset(self)
        except Exception:
            # The blanker keeps its old state at the new rate — worth seeing.
            log.warning("Engine: noise blanker reset failed after a rate change",
                        exc_info=True)
        self._reset_period_state()

        self.fft_bin_axis_mhz = np.fft.fftshift(
            np.fft.fftfreq(self.fft_size, 1 / self.sample_rate)) / 1e6
        self.freq_axis = self.fft_bin_axis_mhz + self.center_freq_mhz
        self.display_center_freq_mhz = -1.0
        if getattr(self, "block_pipeline", None) is not None:
            # Re-created lazily at the new rate.  Stop it rather than drop the
            # reference: dropping it left the old runtime's block threads
            # running (and pushing decodes) after a rate change.
            self.block_pipeline.stop(timeout_s=1.0)
        return True

    def set_mode(self, mode: str) -> None:
        """Switch between MSK144 and one FT8/FT4 period mode at runtime."""
        from .decode.ft8_engine import MODES, is_period_mode
        if mode not in MODES:
            raise ValueError(f"unknown mode {mode!r}; expected one of {MODES}")
        if is_period_mode(mode):
            self.set_period_modes((mode,))
            return
        if mode == self.mode:
            return
        log.info("Engine%s: mode %s -> %s", self._log_tag(), self.mode, mode)
        self.mode = mode
        self.period_modes = ()
        self._reset_period_state()

    def set_period_modes(self, modes) -> None:
        """Decode these FT8/FT4 modes together (e.g. ``("FT8", "FT4")``).

        The primary :attr:`mode` becomes the first of them in FT8, FT4
        order.  Modes newly turned on start with a fresh period clock and
        decode history; modes turned off drop their last result.
        """
        from .decode.ft8_engine import PERIOD_MODES, normalize_period_modes
        want = normalize_period_modes(modes)
        if not want:
            raise ValueError(f"no period mode in {modes!r}; expected some of {PERIOD_MODES}")
        if want == self.period_modes and self.mode == want[0]:
            return
        log.info("Engine%s: mode %s -> %s", self._log_tag(),
                 "+".join(self.period_modes) or self.mode, "+".join(want))
        was_period = bool(self.period_modes)
        old = set(self.period_modes)
        self.mode = want[0]
        self.period_modes = want
        if not was_period:
            self._reset_period_state()
        else:
            for m in old - set(want):
                self._ft8_results.pop(m, None)
                self._ft8_last_by.pop(m, None)
                self._ft8_histories.pop(m, None)
            for m in set(want) - old:
                self._ft8_last_by.pop(m, None)
                self._ft8_histories.pop(m, None)
            r = self._ft8_result
            if r is not None and getattr(r, "mode", None) not in want:
                self._ft8_result = None
        self._ch_buf_end = 0
        if hasattr(self, "_ch_buf_v_end"):
            self._ch_buf_v_end = 0

    def set_average_modes(self, menu_modes, submodes=None) -> tuple:
        """Detect and average these Mode-menu entries (``("Q65-60", "JT65", "JT4")``).

        Turns on the averaging hook and the history buffer for them; an
        empty choice turns both off and frees the buffer.  ``submodes`` is
        the operator's letters (``{"Q65": "C", "JT65": "B", "JT4": "F"}``); omitted
        families keep the current choice, and an empty dict means every
        letter follows the band.  Independent of FT8 / FT4 / MSK144.
        Returns the entries now on.  A submode change takes effect
        immediately and clears that family's averaging state.
        """
        from .gui import average_menu as am
        want = am.normalize(menu_modes)
        if submodes is None:
            chosen = dict(getattr(self, "average_submodes", {}) or {})
        else:
            chosen = am.normalize_submodes(submodes)
        names = am.resolve(want, self.calling_freq_mhz, chosen)
        if (want == self.average_menu
                and chosen == getattr(self, "average_submodes", {})
                and names == self.average_modes):
            return want
        log.info("Engine: averaging modes %s -> %s",
                 "+".join(self.average_modes) or "off", "+".join(names) or "off")
        old_names = tuple(self.average_modes)
        self.average_menu = want
        self.average_submodes = chosen
        self.average_modes = names
        if not want:
            from .dsp import history_ring as hr
            hr.configure_engine_history(self, ())
            self._clear_average_state()
        elif names != old_names:
            self._clear_average_state(keep=names)
        return want

    def set_average_submodes(self, submodes) -> dict:
        """Set the Q65 / JT65 / JT4 submode letters; takes effect without a restart.

        Families omitted from ``submodes`` go back to the band default.
        Returns the letters now stored (empty if every family uses the
        band default).
        """
        self.set_average_modes(self.average_menu, submodes)
        return dict(self.average_submodes)

    def _clear_average_state(self, keep=()) -> None:
        """Drop router results that are no longer enabled (or all of them)."""
        keep = set(keep or ())
        results = getattr(self, "_average_results", None)
        if results:
            for k in list(results):
                if k not in keep:
                    results.pop(k, None)
        rec = getattr(self, "_average_result", None)
        if rec is not None and rec.get("mode") not in keep:
            self._average_result = None
        log = getattr(self, "_average_count_log", None)
        if log:
            for k in list(log):
                if k not in keep:
                    log.pop(k, None)
        router = getattr(self, "_average_router", None)
        if router is not None:
            router.forget()

    def _reset_period_state(self) -> None:
        self._ft8_result = None
        self._ft8_results = {}
        self._ft8_last_by = {}
        self._ft8_histories = {}
        self._ch_buf_end = 0
        if hasattr(self, "_ch_buf_v_end"):
            self._ch_buf_v_end = 0

    def set_blanker(self, name: str) -> None:
        """Switch noise-blanker backend at runtime.

        The previous backend's warm-up state (``_nb_*``) is cleared so the new
        backend starts from a clean baseline on the next chunk.  No sample-
        stream gap is introduced — the next ``process_iq_data`` call simply
        runs under the new backend.
        """
        from .dsp.noise_blanker import make
        new = make(name)
        old = getattr(self, 'blanker', None)
        if old is not None:
            old.reset(self)     # clear prior backend's warm-up state
        self.blanker = new

    def reset_channelizer_state(self) -> None:
        """Fresh channelizer filters and NCOs, on the channel grid of the current
        calling and centre frequencies (calling + k kHz, USB energy at +1500 Hz).

        For a break in the IQ (a transmission, a lost connection) where the
        filter memory is stale but the display buffers are still good.  Never
        build a state with the default offset by hand: without the
        (calling - centre) + 1500 Hz offset every channel sits 1.5 kHz off, the
        detector still fires and jt9 is launched, but nothing decodes.
        """
        offset_hz = (self.calling_freq_mhz - self.center_freq_mhz) * 1e6 + 1500.0
        self._ch_state = make_channelizer_state(
            N_CHANNELS, self._ch_taps, self.sample_rate,
            channel_offset_hz=offset_hz,
        )
        self._ch_state_v = make_channelizer_state(
            N_CHANNELS, self._ch_taps, self.sample_rate,
            channel_offset_hz=offset_hz,
        )
        self._ch_buf_end = 0
        self._ch_buf_v_end = 0

    def _rebuild_channelizer_state(self):
        """Rebuild channelizer NCO after center_freq_mhz or calling_freq_mhz changes.

        Call this whenever the panadapter center is updated from the radio so that
        each channel's NCO stays aligned to the calling_freq + k x 1000 Hz grid.
        The FIR filter state is reset; any signal currently in the channelizer
        buffer will be discarded by the processing pipeline.
        """
        _ch_offset_hz = (self.calling_freq_mhz - self.center_freq_mhz) * 1e6 + 1500.0
        self._ch_state = make_channelizer_state(
            N_CHANNELS, self._ch_taps, self.sample_rate,
            channel_offset_hz=_ch_offset_hz,
        )
        self._ch_state_v = make_channelizer_state(
            N_CHANNELS, self._ch_taps, self.sample_rate,
            channel_offset_hz=_ch_offset_hz,
        )
        self._ch_buf_end   = 0
        self._ch_buf_v_end = 0
        self._sbuf_end   = 0
        self._sbuf_v_end = 0

        # Mirror the rebuild on the shadow side.  The Block-pipeline
        # ChannelizerBlock + MSK144DetectorBlock are configured ONCE at
        # ``_ensure_block_runtime`` time using the THEN-current
        # channel_offset_hz.  When the operator moves the panadapter
        # center, legacy rebuilds its NCO and detector grid; if shadow
        # keeps its old grid, detection events fire on the wrong
        # channels (the 50263 vs 50260 divergence that bug 2 from the
        # 2026-05-09 bake-in audit captured).  Tear down so the next
        # IQ tick lazy-rebuilds shadow with the new offset.
        if self._block_runtime is not None:
            log.info(
                "Engine: channelizer rebuild; tearing down shadow Block "
                "runtime to refresh its channel_offset_hz"
            )
            self._stop_block_runtime(timeout_s=1.0)

    def setup_radio_client(self):
        """No-op base implementation — overridden by WSSkimVisualizer for Qt thread."""
        self.radio_client = None

    # ──────────────────────────────────────────────────────────────────
    # Phase 4 cut-over scaffolding (option 1: shadow Block runtime)
    # ──────────────────────────────────────────────────────────────────

    def advance_iq_silence(self, n_samples, rx_wall=0.0):
        """IQ discarded while transmitting: keep the FT8/FT4 sample clock running."""
        _advance_iq_silence(self, n_samples, rx_wall)

    def process_iq_data(self, iq_samples, timestamp_int, timestamp_frac):
        """IQ ingress dispatch — Option 2 cut-over semantics.

        Behaviour:

        - **Flag off (default):** zero overhead, identical to the
          pre-feature-flag class-level binding ``process_iq_data =
          _process_iq_data``.  Legacy detect+decode owns the run.
        - **Flag on (block-primary):** ``_process_iq_data`` still runs
          to do the noise blanker, IQ ring writes, magnitude display
          buffers, channelizer state updates, and the post-loop
          waterfall FFT — but the detect+decode hop loop is bypassed
          inside processing.py (see the gate around
          ``while self._ch_buf_end >= CH_DETECT_SIZE``).  The Block
          runtime is authoritative for detection + decode; it writes
          WAVs / decodes.jsonl / launches.jsonl to the legacy
          ``MSK144/detections/`` location and pushes decode dicts
          into ``self._decode_queue`` via ``_EngineBridgeSink`` so the
          GUI decode panel + reporter feeds keep working.

        On Block-side exception the flag is auto-cleared, which
        re-engages legacy detect+decode on the next IQ chunk — the
        env-var kill-switch.

        See class docstring + ``project_map144_parity_roadmap`` memory.
        """
        # Snapshot ``_tx_settle_remaining`` BEFORE legacy runs (legacy
        # decrements it by len(iq_samples) per call).  We need both the
        # at-entry value (for the post-TX settle gate) and the previous
        # tick's at-entry value (to detect TX→RX transitions, since
        # ``_tx_settle_remaining`` is set to 24000 in runtime.py BEFORE
        # process_iq_data is called for the first post-TX packet —
        # so by the time we see it here it's already non-zero).
        settle_at_entry = int(getattr(self, '_tx_settle_remaining', 0))
        # Always run legacy first — it owns the engine's GUI state.
        _process_iq_data(self, iq_samples, timestamp_int, timestamp_frac)

        if not self.use_blocks:
            # Switched off (Diagnostics menu, or auto-disabled after a block
            # failure): tear the runtime down here, on the thread that feeds
            # it, so a GUI-thread stop can never race a pump that rebuilds it.
            if self.block_pipeline.runtime is not None:
                self.block_pipeline.stop(timeout_s=1.0)
            return

        # TX→RX purge, post-TX settle gate and the IQ pump live in the
        # BlockPipeline component.  Failures must not disturb the legacy path:
        # log, clear the flag (legacy detect+decode re-engages next chunk).
        try:
            self.block_pipeline.after_legacy_chunk(self, iq_samples, settle_at_entry)
        except Exception:
            log.exception(
                "Engine: Block runtime raised on IQ pump; disabling further "
                "Block-side updates this run (legacy path unaffected)",
            )
            self.use_blocks = False

    def set_block_pipeline_enabled(self, enabled: bool) -> None:
        """Operator switch for the block-pipeline A/B bake-in.

        On: the next IQ chunk starts the block graph and it owns MSK144
        detect + decode (the legacy hop loop keeps only the displays).  Off:
        legacy detect + decode resumes on the next chunk and the radio thread
        stops the block graph.  Not persisted — every launch starts on the
        default (legacy) unless the environment flag is set.
        """
        self.use_blocks = bool(enabled)
        log.info("Engine: block pipeline %s by operator", "ON" if enabled else "OFF")

    # ── BlockPipeline compatibility shims (Engine split, docs/TODO.md) ──────

    def _stop_block_runtime(self, timeout_s: float = 2.0) -> None:
        """Tear down the block runtime if running.  Idempotent."""
        self.block_pipeline.stop(timeout_s=timeout_s)

    def _bp_attr(name):  # noqa: N805 — class-body helper, not a method
        def _get(self):
            return getattr(self.block_pipeline, name)

        def _set(self, value):
            setattr(self.block_pipeline, name, value)
        return property(_get, _set)

    _block_runtime = _bp_attr("runtime")
    _block_iq_in_stream = _bp_attr("iq_in")
    _block_iq_sample_counter = _bp_attr("sample_counter")
    _block_iq_anchor_wall = _bp_attr("anchor_wall")
    _block_prev_tx_settle = _bp_attr("prev_tx_settle")
    del _bp_attr

    def stop_background_workers(self, timeout_s: float = 15.0) -> None:
        """Stop starting new workers and join any that are still running.

        The TFMF display thread and ``extract_and_decode`` / jt9 threads
        are daemons and were previously left running when the window
        closed or a test finished. Native work still in flight at
        interpreter shutdown can abort the process (exit 134,
        ``terminate called without an active exception``).
        """
        self._background_stopping = True
        if getattr(self, "_msk_companion", None) is not None:
            from .decode.msk_alongside import stop as _stop_msk_alongside
            _stop_msk_alongside(self)
        self._stop_block_runtime(timeout_s=min(5.0, timeout_s))
        threads: list[threading.Thread] = []
        for t in (self._tfmf_thread, getattr(self, "_ft8_thread", None),
                  *getattr(self, "_ft8_threads", {}).values()):
            if t is not None and t.is_alive():
                threads.append(t)
        threads.extend(
            th for th in list(self._jt9_threads) if th.is_alive()
        )
        deadline = time.monotonic() + timeout_s
        still_alive = []
        for th in threads:
            remaining = max(0.0, deadline - time.monotonic())
            th.join(timeout=remaining)
            if th.is_alive():
                still_alive.append(th.name)
        tfmf = self._tfmf_thread
        if tfmf is None or not tfmf.is_alive():
            self._tfmf_worker_busy = False
            self._tfmf_thread = None
        self._jt9_threads = [th for th in self._jt9_threads if th.is_alive()]
        if still_alive:
            log.warning(
                "Engine: %d background worker(s) still alive after "
                "%.1f s: %s",
                len(still_alive), timeout_s, ", ".join(still_alive),
            )

    # ──────────────────────────────────────────────────────────────────
    # Diagnostic state dump — operator-triggered snapshot of all the
    # internal arrays that contribute to the detection-spectrum display.
    # Used when the displayed banding doesn't match what offline tests
    # produce, so we can analyse the live system's actual state offline.
    # ──────────────────────────────────────────────────────────────────

    def dump_diagnostic_state(self, path: str) -> None:
        """Save a snapshot of every internal array that feeds the
        detection / sync displays.  Output is a single ``.npz`` file
        suitable for offline analysis.

        Captures:
        - ``ch_snr_history_h/v``: the buffer the heatmap displays
        - ``sync_snr_history_h/v``: same for the sync-detector panel
        - ``metric_hist_buf{_v}``: rolling pct25 history (squared-FFT)
        - ``sync_metric_hist_buf{_v}``: rolling pct25 history (sync)
        - ``pct25{_v}``, ``sync_pct25{_v}``: current baseline values
        - ``nb_spec_avg{_v}``: noise-blanker per-bin running average
        - Engine counters (``pct25_ctr``, ``metric_hist_cnt/idx``,
          ``ch_snr_hop_count``, ``iq_abs_sample``, etc.)
        - Wall-clock timestamp + sample-clock anchor for cross-referencing.
        """
        import time as _time
        snapshot = {
            "wall_clock":              _time.time(),
            "sample_rate":             self.sample_rate,
            "iq_abs_sample":           int(self._iq_abs_sample),
            "iq_t0_wall":              float(self.timebase.utc_at(0)
                                             if self.timebase.is_anchored() else 0.0),
            "ch_snr_history_h":        self._ch_snr_history_h.copy(),
            "ch_snr_history_v":        self._ch_snr_history_v.copy(),
            "ch_snr_write_idx":        int(self._ch_snr_write_idx),
            "ch_snr_hop_count":        int(self._ch_snr_hop_count),
            "sync_snr_history_h":      self._sync_snr_history_h.copy(),
            "sync_snr_history_v":      self._sync_snr_history_v.copy(),
            "metric_hist_buf":         self._metric_hist_buf.copy(),
            "metric_hist_buf_v":       self._metric_hist_buf_v.copy(),
            "metric_hist_cnt":         int(self._metric_hist_cnt),
            "metric_hist_cnt_v":       int(self._metric_hist_cnt_v),
            "metric_hist_idx":         int(self._metric_hist_idx),
            "metric_hist_idx_v":       int(self._metric_hist_idx_v),
            "pct25":                   (self._pct25.copy()
                                        if hasattr(self, "_pct25") else None),
            "pct25_v":                 (self._pct25_v.copy()
                                        if hasattr(self, "_pct25_v") else None),
            "pct25_ctr":               int(getattr(self, "_pct25_ctr", 0)),
            "pct25_ctr_v":             int(getattr(self, "_pct25_ctr_v", 0)),
            "sync_metric_hist_buf":    self._sync_metric_hist_buf.copy(),
            "sync_metric_hist_buf_v":  self._sync_metric_hist_buf_v.copy(),
            "sync_metric_hist_cnt":    int(self._sync_metric_hist_cnt),
            "sync_metric_hist_cnt_v":  int(self._sync_metric_hist_cnt_v),
            "sync_pct25":              (getattr(self, "_sync_pct25", None).copy()
                                        if getattr(self, "_sync_pct25", None) is not None else None),
            "sync_pct25_v":            (getattr(self, "_sync_pct25_v", None).copy()
                                        if getattr(self, "_sync_pct25_v", None) is not None else None),
            # Noise-blanker state.
            "nb_spec_avg":             (self._nb_spec_avg.copy()
                                        if self._nb_spec_avg is not None else None),
            "nb_spec_avg_v":           (self._nb_spec_avg_v.copy()
                                        if self._nb_spec_avg_v is not None else None),
            "nb_blkrms_median":        float(self._nb_blkrms_median
                                              if self._nb_blkrms_median is not None else 0.0),
            "nb_blanked_count":        int(self._nb_blanked_count),
            "nb_total_count":          int(self._nb_total_count),
            # Diagnostic toggle + blanker class.
            "show_raw_power":          bool(getattr(self, "_show_raw_power", False)),
            "blanker_class":           type(self.blanker).__name__,
            "dual_pol":                bool(getattr(self, "dual_pol", False)),
            "source_mode":             str(getattr(self, "source_mode", "unknown")),
            "center_freq_mhz":         float(self.center_freq_mhz),
            "calling_freq_mhz":        float(self.calling_freq_mhz),
        }
        # Drop None values (numpy savez complains).
        snapshot = {k: v for k, v in snapshot.items() if v is not None}
        np.savez(path, **snapshot)
        log.info("Engine: diagnostic state dumped to %s", path)


def stop_all_background_workers(timeout_s: float = 15.0) -> None:
    """Join leftover Engine workers on every live instance."""
    for engine in list(_LIVE_ENGINES):
        engine.stop_background_workers(timeout_s=timeout_s)
