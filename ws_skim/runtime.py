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
"""Radio client setup, background thread runtime loop, and shutdown handling.

This module owns the boundary between raw IQ sources (FlexRadio DAXIQ or WAV
file) and the DSP pipeline in ``processing.py``.  Its functions are mixed into
``WSSkimVisualizer`` and cover three concerns: source lifecycle management,
sample ingress normalisation, and clean shutdown.

Each receiver's connect / start / stop functions live in
``ws_skim/sources/control/`` (one module per receiver, shared helpers in
``common.py``); the WAV loader and replay step are in
``ws_skim/sources/control/wav.py``.  This module keeps the radio thread loop
(``run_radio_source``), the tuned-frequency readout and shutdown.

Signal-level conventions
------------------------
The internal dBFS reference is ±1.0 (0 dBFS = ±1.0 float).  Every source is
normalised to this convention at ingress, close to the hardware driver:

    Flex DAXIQ
        FlexRadio VITA-49 float32 payloads use an ADC full scale of
        approximately ±32768 (16-bit-style values expressed as float32).
        ``FLEX_DAXIQ_FULL_SCALE = 32768.0`` is divided out at ingress in
        ``run_radio_source`` before samples reach the pipeline.

    WAV files
        ``_load_wav_complex`` already normalises to [-1, 1] (int16 ÷ 32768,
        float32 clipped to ±1, etc.).  No further scaling is needed.

    Other SDR sources (AirSpy HF+, RTL-SDR, etc.)
        These deliver float32 in [-1, 1] natively.  Add a new ingress branch
        in ``run_radio_source`` without any additional scaling.

Functions
---------
setup_radio_client(self)
    Imports the ``flexclient`` module at runtime (avoids a hard dependency when
    running in WAV-only mode), instantiates ``FlexDAXIQ`` with the configured
    centre frequency, sample rate, and DAX channel, then starts a
    ``QtCore.QThread`` running ``run_radio_source``.

run_radio_source(self)
    Background thread main loop.  Polls ``source_mode`` on every iteration:

    * **"wav"** mode — stops the radio client if running, then calls
      ``_process_wav_source_step`` which loads (or reloads) the WAV file,
      feeds one chunk per real-time sleep, and wraps the file when exhausted.
    * **"radio"** mode — starts the radio client (once), drains packets from
      ``radio_client.sample_queue``, divides by ``FLEX_DAXIQ_FULL_SCALE``
      to normalise FlexRadio's ±32768 ADC range to the ±1.0 internal
      convention, then calls ``process_iq_data``.

    The loop is tolerant of transient errors (prints traceback, sleeps briefly,
    retries) and exits cleanly when ``self.running`` is set to False by
    ``closeEvent``.

_load_wav_complex(path, target_rate)
    Reads a WAV file of any common format (8-bit unsigned, 16-bit signed,
    32-bit int or 32-bit float) and returns complex64 IQ:

    * **Mono** files — the real (mono) channel is converted to analytic signal
      via ``scipy.signal.hilbert`` to create a single-sideband complex
      representation.  Without this, setting Q=0 produces a symmetric spectrum
      whose squared-domain version yields mirror-image tone pairs at negative
      frequencies, causing the MSK144 detector to recover a negative fc.
    * **Stereo** files — channel 0 is I, channel 1 is Q.

    Sample rate conversion to ``target_rate`` is done by
    ``_resample_linear`` (linear interpolation; adequate for display and
    detection but not for high-fidelity decode — the decimation in
    ``detection.extract_and_decode`` handles that path separately).

_resample_linear(samples, src_rate, dst_rate)
    Resample a complex array by linear interpolation of I and Q independently.
    Fast and allocation-light for moderate rate ratios; passband ripple is
    acceptable for the 48 kHz display pipeline.

_process_wav_source_step(self)
    Called repeatedly by ``run_radio_source`` in WAV mode.  Loads or reloads
    the file when ``selected_wav_path`` changes, feeds ``fft_size × 4``-sample
    chunks (enough for two full FFT blocks with 50 % overlap), wraps the index
    at end-of-file for continuous replay, and sleeps for the real-time
    equivalent of the chunk duration to avoid spinning the CPU.

_reset_wav_timeline(self)
    Clears all spectrogram staging buffers, noise-floor estimates, energy
    buffers, ring buffer, LP-filter state, and boundary counters back to their
    initial sentinel values (−130 dBFS / NaN / 0).  Called whenever a new WAV
    file is loaded so stale data from a previous file does not bleed into the
    new display.

_start_radio_source(self) / _stop_radio_source(self)
    Thin wrappers around ``radio_client.start()`` / ``radio_client.stop()`` with
    error handling and the ``_radio_started`` guard to prevent double-starts.

_get_tuned_frequency_mhz(self)
    Reads the current centre frequency from the radio client's ``_dax_setup``
    object (prefers Slice frequency over Pan centre) and returns a 3-tuple
    ``(freq_mhz, source_label, bandwidth_hz)``.  In WAV mode returns
    ``(center_freq_mhz, "WAV", None)``.  Called by ``displays.py`` on every
    refresh to keep frequency axis labels and the window title current.

closeEvent(self, event)
    Qt close handler: persists window geometry and dB-scale slider values to
    ``QSettings``, sets ``self.running = False`` to stop the background thread,
    stops the display timer, stops the radio client, waits up to 2 s for the
    thread to exit (terminates forcibly if it does not), then accepts the event.
"""

from .sources import rates
import logging
import queue
import time

logger = logging.getLogger(__name__)

import numpy as np

from PyQt5 import QtCore

from .sources.control.common import _teardown_wsjtx_audio_export
from .sources.control.airspy import (_start_airspy_source, _stop_airspy_source)
from .sources.control.rtlsdr import (_start_rtlsdr_source, _stop_rtlsdr_source)
from .sources.control.kiwi import (_primary_kiwi_source, _start_kiwi_source, _stop_kiwi_source)
from .sources.control.sdrconnect import (_reconcile_rate, _reconcile_rx2, _start_sdrconnect_source, _stop_sdrconnect_source)
from .sources.control.sdrangel import (_start_sdrangel_source, _stop_sdrangel_source)
from .sources.control.usrp import (_start_usrp_source, _stop_usrp_source)
from .sources.control.flex import (_check_radio_connection, _reconcile_flex_pan, _restart_radio_client, _start_radio_source, _stop_radio_source)
from .sources.control.wav import (_polarization_combine, _process_wav_source_step)
from .sources import receiver_context as _receiver_ctx


# FlexRadio DAXIQ float32 payloads use ADC full scale ≈ ±32768.
# Dividing by this constant at ingress normalises samples to the ±1.0 internal standard.
FLEX_DAXIQ_FULL_SCALE = 32768.0


def setup_radio_client(self):
    """Start the runtime thread.  The DAXIQ connection is deferred until
    the user picks 'Flex Radio' in the Receiver section's Source list."""
    # Do not overwrite radio_client if setup_ui() already created it
    # (e.g. when restoring a saved radio source mode at startup).
    if not hasattr(self, 'radio_client'):
        self.radio_client = None

    self.client_thread = QtCore.QThread()
    self.client_thread.run = self.run_radio_source
    self.client_thread.setTerminationEnabled(True)
    self.client_thread.start()


def run_radio_source(self):
    """Run selected source (radio or WAV file) and feed processing pipeline."""
    while self.running:
        try:
            # The WSJT-X audio bridge belongs to the B210 only.  The per-source
            # branches below tear it down via _stop_usrp_source, but the Flex
            # ("radio") path is push-based and has no branch here — so guard it
            # centrally: any time we're not in usrp mode but the bridge is still
            # up, drop it.  Otherwise it leaks (kept feeding the *new* source's
            # audio into the B210-named sink).  Idempotent; fires once per switch.
            if self.source_mode != "usrp" and getattr(self, '_wsjtx_exports', None):
                _teardown_wsjtx_audio_export(self)

            # Only SDRconnect, and the Flex with its own panadapter, switch to
            # 96 kHz (FT8/FT4); every other source delivers 48 kHz, so put the
            # engine back there first.
            if not rates.is_wide_source(self) and int(self.sample_rate) != rates.BASE_RATE:
                self.set_sample_rate(rates.BASE_RATE)

            if self.source_mode == "idle":
                if self._radio_started:
                    _stop_radio_source(self)
                if getattr(self, '_sdrconnect_started', False):
                    _stop_sdrconnect_source(self)
                if getattr(self, '_kiwi_started', False):
                    _stop_kiwi_source(self)
                time.sleep(0.1)
                continue

            if self.source_mode == "wav":
                if getattr(self, '_sdrconnect_started', False):
                    _stop_sdrconnect_source(self)
                if self._radio_started:
                    _stop_radio_source(self)
                if getattr(self, '_airspy_started', False):
                    _stop_airspy_source(self)
                if getattr(self, '_rtlsdr_started', False):
                    _stop_rtlsdr_source(self)
                if getattr(self, '_kiwi_started', False):
                    _stop_kiwi_source(self)
                if getattr(self, '_usrp_started', False):
                    _stop_usrp_source(self)
                if getattr(self, '_sdrangel_started', False):
                    _stop_sdrangel_source(self)
                _process_wav_source_step(self)
                continue

            if self.source_mode == "rtlsdr":
                if getattr(self, '_sdrconnect_started', False):
                    _stop_sdrconnect_source(self)
                if self._radio_started:
                    _stop_radio_source(self)
                if getattr(self, '_airspy_started', False):
                    _stop_airspy_source(self)
                if getattr(self, '_usrp_started', False):
                    _stop_usrp_source(self)
                if getattr(self, '_sdrangel_started', False):
                    _stop_sdrangel_source(self)
                if not _start_rtlsdr_source(self):
                    time.sleep(1.0)
                    continue
                try:
                    drained = 0
                    while drained < 64:
                        try:
                            packet = self.rtlsdr_client.sample_queue.get_nowait()
                        except queue.Empty:
                            if drained == 0:
                                try:
                                    packet = self.rtlsdr_client.sample_queue.get(timeout=1.0)
                                except queue.Empty:
                                    break
                            else:
                                break
                        # RTL-SDR outputs ±1.0 float32 after uint8 conversion — no scaling.
                        chunk = _polarization_combine(np.asarray(packet.samples, dtype=np.complex64))
                        self.process_iq_data(chunk, packet.timestamp_int, packet.timestamp_frac)
                        drained += 1
                except Exception as exc:
                    print(f"[rtlsdr] queue/process error: {exc}", flush=True)
                    import traceback; traceback.print_exc()
                continue

            if self.source_mode == "airspy":
                if getattr(self, '_sdrconnect_started', False):
                    _stop_sdrconnect_source(self)
                if self._radio_started:
                    _stop_radio_source(self)
                if getattr(self, '_usrp_started', False):
                    _stop_usrp_source(self)
                if getattr(self, '_sdrangel_started', False):
                    _stop_sdrangel_source(self)
                if getattr(self, '_kiwi_started', False):
                    _stop_kiwi_source(self)
                if not _start_airspy_source(self):
                    time.sleep(1.0)
                    continue
                try:
                    drained = 0
                    while drained < 64:
                        try:
                            packet = self.airspy_client.sample_queue.get_nowait()
                        except queue.Empty:
                            if drained == 0:
                                try:
                                    packet = self.airspy_client.sample_queue.get(timeout=1.0)
                                except queue.Empty:
                                    break
                            else:
                                break
                        # Airspy HF+ outputs ±1.0 float32 — no scaling needed.
                        chunk = _polarization_combine(np.asarray(packet.samples, dtype=np.complex64))
                        self.process_iq_data(chunk, packet.timestamp_int, packet.timestamp_frac)
                        drained += 1
                except Exception as exc:
                    print(f"[airspy] queue/process error: {exc}", flush=True)
                    import traceback; traceback.print_exc()
                continue

            if self.source_mode == "usrp":
                if getattr(self, '_sdrconnect_started', False):
                    _stop_sdrconnect_source(self)
                if self._radio_started:
                    _stop_radio_source(self)
                if getattr(self, '_airspy_started', False):
                    _stop_airspy_source(self)
                if getattr(self, '_rtlsdr_started', False):
                    _stop_rtlsdr_source(self)
                if getattr(self, '_kiwi_started', False):
                    _stop_kiwi_source(self)
                if getattr(self, '_sdrangel_started', False):
                    _stop_sdrangel_source(self)
                if not _start_usrp_source(self):
                    time.sleep(1.0)
                    continue
                try:
                    drained = 0
                    while drained < 64:
                        try:
                            packet = self.usrp_client.sample_queue.get_nowait()
                        except queue.Empty:
                            if drained == 0:
                                try:
                                    packet = self.usrp_client.sample_queue.get(timeout=1.0)
                                except queue.Empty:
                                    break
                            else:
                                break
                        # UHD fc32 stream outputs ±1.0 float32 — no scaling needed.
                        chunk = _polarization_combine(np.asarray(packet.samples, dtype=np.complex64))
                        self.process_iq_data(chunk, packet.timestamp_int, packet.timestamp_frac)
                        drained += 1
                except Exception as exc:
                    logger.exception("[usrp] queue/process error: %s", exc)
                continue

            if self.source_mode == "sdrangel":
                if getattr(self, '_sdrconnect_started', False):
                    _stop_sdrconnect_source(self)
                if self._radio_started:
                    _stop_radio_source(self)
                if getattr(self, '_airspy_started', False):
                    _stop_airspy_source(self)
                if getattr(self, '_rtlsdr_started', False):
                    _stop_rtlsdr_source(self)
                if getattr(self, '_kiwi_started', False):
                    _stop_kiwi_source(self)
                if getattr(self, '_usrp_started', False):
                    _stop_usrp_source(self)
                if not _start_sdrangel_source(self):
                    time.sleep(1.0)
                    continue
                try:
                    sc_v    = getattr(self, 'sdrangel_client_v', None)
                    is_dual = sc_v is not None and getattr(self, 'dual_pol', False)
                    drained = 0
                    while drained < 64:
                        try:
                            packet = self.sdrangel_client.sample_queue.get_nowait()
                        except queue.Empty:
                            if drained == 0:
                                try:
                                    packet = self.sdrangel_client.sample_queue.get(timeout=1.0)
                                except queue.Empty:
                                    # Check whether the SDRangel process is still alive.
                                    import ws_skim.sources.sdrangel_source as _ss
                                    _proc = _ss._sdrangel_proc
                                    if _proc is not None and _proc.poll() is not None:
                                        print(f"[sdrangel] process died (exit {_proc.poll()})"
                                              " — stopping clients and relaunching", flush=True)
                                        _ss._sdrangel_proc = None
                                        # Stop recv threads so sockets are freed before restart.
                                        for _sc in (getattr(self, 'sdrangel_client', None),
                                                    getattr(self, 'sdrangel_client_v', None)):
                                            if _sc is not None:
                                                try: _sc.stop()
                                                except Exception: pass
                                        self._sdrangel_started = False
                                    break
                            else:
                                break
                        # SDRangel S16LE → ±1.0 done in recv_loop — no ingress scaling needed.
                        if is_dual:
                            # Pair H packet with a V packet from the second device set.
                            # Both streams run from the same hardware clock (B210);
                            # timestamps are wall-clock anchored and should match
                            # within a packet duration.  Take one V packet per H packet;
                            # if V queue is empty, fall back to single-pol for this chunk.
                            try:
                                pkt_v = sc_v.sample_queue.get_nowait()
                                n     = min(len(packet.samples), len(pkt_v.samples))
                                h_iq  = np.asarray(packet.samples[:n], dtype=np.complex64)
                                v_iq  = np.asarray(pkt_v.samples[:n],  dtype=np.complex64)
                                chunk = np.column_stack((h_iq.ravel(), v_iq.ravel()))
                            except queue.Empty:
                                chunk = _polarization_combine(
                                    np.asarray(packet.samples, dtype=np.complex64))
                        else:
                            chunk = _polarization_combine(
                                np.asarray(packet.samples, dtype=np.complex64))
                        self.process_iq_data(chunk, packet.timestamp_int, packet.timestamp_frac)
                        drained += 1
                except Exception as exc:
                    print(f"[sdrangel] queue/process error: {exc}", flush=True)
                    import traceback; traceback.print_exc()
                continue

            if self.source_mode == "sdrconnect":
                if self._radio_started:
                    _stop_radio_source(self)
                if getattr(self, '_airspy_started', False):
                    _stop_airspy_source(self)
                if getattr(self, '_rtlsdr_started', False):
                    _stop_rtlsdr_source(self)
                if getattr(self, '_kiwi_started', False):
                    _stop_kiwi_source(self)
                if getattr(self, '_usrp_started', False):
                    _stop_usrp_source(self)
                if getattr(self, '_sdrangel_started', False):
                    _stop_sdrangel_source(self)
                if not _start_sdrconnect_source(self):
                    time.sleep(1.0)
                    continue
                _reconcile_rate(self)
                _reconcile_rx2(self)
                try:
                    drained = 0
                    while drained < 64 and self.source_mode == "sdrconnect":
                        try:
                            packet = self.sdrconnect_client.sample_queue.get_nowait()
                        except queue.Empty:
                            if drained == 0:
                                try:
                                    packet = self.sdrconnect_client.sample_queue.get(timeout=1.0)
                                except queue.Empty:
                                    break
                            else:
                                break
                        # SDRconnect int16 → ±1.0 and 48/96 kHz done in SDRconnectSource;
                        # follow the packets' rate exactly at the switch.
                        _rate = getattr(packet, 'rate', None)
                        if _rate and int(_rate) != int(self.sample_rate):
                            self.set_sample_rate(int(_rate))
                        chunk = _polarization_combine(np.asarray(packet.samples, dtype=np.complex64))
                        self.process_iq_data(chunk, packet.timestamp_int, packet.timestamp_frac)
                        drained += 1
                except Exception as exc:
                    print(f"[sdrconnect] queue/process error: {exc}", flush=True)
                    import traceback; traceback.print_exc()
                continue


            if self.source_mode == "kiwi":
                if getattr(self, '_sdrconnect_started', False):
                    _stop_sdrconnect_source(self)
                if self._radio_started:
                    _stop_radio_source(self)
                if getattr(self, '_airspy_started', False):
                    _stop_airspy_source(self)
                if getattr(self, '_rtlsdr_started', False):
                    _stop_rtlsdr_source(self)
                if getattr(self, '_usrp_started', False):
                    _stop_usrp_source(self)
                if getattr(self, '_sdrangel_started', False):
                    _stop_sdrangel_source(self)
                if not _start_kiwi_source(self):
                    time.sleep(1.0)
                    continue
                kc = _primary_kiwi_source(self)
                if kc is None:
                    time.sleep(0.5)
                    continue
                try:
                    drained = 0
                    while drained < 64:
                        try:
                            packet = kc.sample_queue.get_nowait()
                        except queue.Empty:
                            if drained == 0:
                                try:
                                    packet = kc.sample_queue.get(timeout=1.0)
                                except queue.Empty:
                                    break
                            else:
                                break
                        chunk = _polarization_combine(np.asarray(packet.samples, dtype=np.complex64))
                        # The first enabled slot feeds the main engine; other
                        # enabled slots have their own engines (kiwi_rx).
                        # Only while the KiwiSDR is still the chosen receiver:
                        # once another one is picked its band is restored, and
                        # a late Kiwi block must not put 40 m back (that left
                        # MSK144 alongside off after Kiwi -> Flex).
                        if not _receiver_ctx.follow_receiver(
                                self, "kiwi", center_freq_mhz=kc.center_freq_mhz_actual,
                                calling_freq_mhz=kc.center_freq_mhz_actual):
                            break
                        bw = getattr(kc, "bandwidth_hz", None)
                        if bw:
                            self.bandwidth_hz = int(bw)
                        self.process_iq_data(chunk, packet.timestamp_int, packet.timestamp_frac)
                        drained += 1
                except Exception as exc:
                    print(f"[kiwi] queue/process error: {exc}", flush=True)
                    import traceback; traceback.print_exc()
                continue

            if getattr(self, '_sdrconnect_started', False):
                _stop_sdrconnect_source(self)
            if getattr(self, '_kiwi_started', False):
                _stop_kiwi_source(self)
            if getattr(self, '_flex_restart_pending', False):
                _restart_radio_client(self)
            if not _start_radio_source(self):
                time.sleep(1.0)
                continue
            if not _check_radio_connection(self):
                continue                   # reconnects on the next pass
            _reconcile_flex_pan(self)


            # Drain packets and batch them before calling process_iq_data.
            #
            # FlexRadio sends 128-sample VITA-49 UDP packets at 375 pkt/s.
            # Calling process_iq_data once per packet has two problems:
            #   1. The noise blanker (NB_FFT_SIZE=256) never fires because
            #      128 < 256 → n_blocks=0 every call → all Flex IQ passes
            #      through unblanked, causing excess false detections.
            #   2. Python/numpy call overhead at 375/s is significant.
            # Accumulate packets until the batch reaches _FLEX_BATCH_SAMPLES
            # (1024 = 4 × NB_FFT_SIZE = ~21 ms), then call once with the
            # combined chunk and the timestamp of the first packet in the batch.

            _FLEX_BATCH_SAMPLES = 1024

            try:
                # Time stamping is owned by the source stage (TimeBase, per-
                # period re-peg) from each batch's arrival time
                # (``_chunk_rx_wall``); the old per-drain wall-clock anchor
                # (_drain_t0 / _drain_samples) was dead and is gone (TODO #15).
                drained = 0
                _batch_chunks   = []
                _batch_ts_int   = None
                _batch_ts_frac  = None
                _batch_n        = 0
                _batch_rx_wall  = 0.0   # arrival time of the batch's first packet

                while drained < 64:
                    try:
                        packet = self.radio_client.sample_queue.get_nowait()
                    except queue.Empty:
                        if drained == 0 and _batch_n == 0:
                            # Nothing available — block briefly rather than spinning.
                            try:
                                packet = self.radio_client.sample_queue.get(timeout=1.0)
                            except queue.Empty:
                                break
                        else:
                            break

                    # Owned panadapter: the stream's rate can change (96/48 kHz);
                    # the packet class code says which, so switch exactly here.
                    _prate = getattr(packet, 'rate', None)
                    if (_prate and int(_prate) != int(self.sample_rate)
                            and getattr(self.radio_client, 'own_pan', False)):
                        if _batch_chunks:
                            self._chunk_rx_wall = _batch_rx_wall
                            self.process_iq_data(np.concatenate(_batch_chunks), 0, 0)
                            _batch_chunks, _batch_ts_int, _batch_ts_frac, _batch_n = [], None, None, 0
                        self.set_sample_rate(int(_prate))
                    # Normalise FlexRadio DAXIQ samples from ±32768 ADC scale to ±1.0.
                    # Flex is always single-channel; apply polarization combine (ch0 passthrough).
                    pkt_chunk = (_polarization_combine(np.asarray(packet.samples, dtype=np.complex64))
                                 / FLEX_DAXIQ_FULL_SCALE)
                    drained += 1

                    if _batch_ts_int is None:
                        # Timestamp of the first packet anchors the batch.
                        _batch_ts_int  = packet.timestamp_int
                        _batch_rx_wall = float(getattr(packet, 'rx_wall', 0.0) or 0.0)
                        # Convert timestamp_frac to picoseconds based on the TSF
                        # field carried in each packet.  The Flex may send either:
                        #   TSF=1  sample count within current second
                        #   TSF=2  real-time picoseconds (already correct)
                        # Applying the TSF=1 formula to TSF=2 values multiplies by
                        # ~20 million and makes staging_idx jump across the whole
                        # spectrogram, producing hopping vertical stripes.
                        _tsf = getattr(packet, 'tsf', 1)
                        if _tsf == 2:
                            _batch_ts_frac = int(packet.timestamp_frac)
                        else:
                            _batch_ts_frac = int(
                                packet.timestamp_frac * (1_000_000_000_000 / self.sample_rate)
                            )


                    # Gate processing during transmit — TX leakback floods the
                    # NB and channelizer with false detections.  Discard packets
                    # while TX is active; reset NB state on the TX→RX transition
                    # so it re-learns the noise floor from a clean signal.
                    now_tx = getattr(self.radio_client, 'transmitting', False)
                    was_tx = getattr(self, '_flex_was_tx', False)
                    self._flex_was_tx = now_tx

                    if now_tx:
                        # Drain and discard — don't let the queue fill up during TX.
                        _batch_chunks  = []
                        _batch_ts_int  = None
                        _batch_ts_frac = None
                        _batch_n       = 0
                        # Reset channelizer buffer on TX entry so there's nothing
                        # stale to process when RX resumes.
                        if not was_tx:
                            self._ch_buf_end = 0
                            self._ch_buf[:] = 0
                        # Empty remaining queued packets without processing them.
                        # FT8/FT4 keep the sample clock running over them as
                        # zeros (advance_iq_silence) so UTC stays aligned.
                        _tx_n = len(packet.samples)
                        _tx_wall = float(getattr(packet, 'rx_wall', 0.0) or 0.0)
                        while True:
                            try:
                                _tx_n += len(self.radio_client.sample_queue.get_nowait().samples)
                            except queue.Empty:
                                break
                        self.advance_iq_silence(_tx_n, _tx_wall)
                        break   # exit inner drain loop; outer loop will re-enter

                    if was_tx and not now_tx:
                        # TX just ended — flush queue, purge NB state so it
                        # re-initialises from the first clean RX block.
                        # Also set a settling gate so AGC transients in the first
                        # ~500 ms don't produce broadband false detections.
                        pass  # TX→RX transition: NB state reset (debug)
                        _tx_n = len(packet.samples)
                        _tx_wall = float(getattr(packet, 'rx_wall', 0.0) or 0.0)
                        while True:
                            try:
                                _tx_n += len(self.radio_client.sample_queue.get_nowait().samples)
                            except queue.Empty:
                                break
                        self.advance_iq_silence(_tx_n, _tx_wall)
                        self._nb_spec_avg = None
                        if hasattr(self, '_pct25'):
                            del self._pct25
                        self._pct25_ctr = 0
                        # Reset channelizer buffer and state so stale TX samples
                        # don't overflow the accumulation buffer on re-entry.
                        # With the engine's channel offset: a state built
                        # without it left every channel 1.5 kHz off after the
                        # first transmission (detections, but no decodes).
                        self._ch_buf[:] = 0
                        self.reset_channelizer_state()
                        # 500 ms settling gate at current sample rate
                        self._tx_settle_remaining = int(self.sample_rate * 0.5)
                        _batch_chunks  = []
                        _batch_ts_int  = None
                        _batch_ts_frac = None
                        _batch_n       = 0
                        break   # re-enter outer loop cleanly

                    _batch_chunks.append(pkt_chunk)
                    _batch_n += len(pkt_chunk)

                    if _batch_n >= _FLEX_BATCH_SAMPLES:
                        # Pass timestamp_int=0 to signal "no valid radio clock" —
                        # process_iq_data then falls back to its session-level
                        # sample-clock anchor (_iq_t0_wall + _iq_abs_sample/sr),
                        # which is monotonic across drain cycles and immune to
                        # the wall-clock jitter that the older _drain_t0 +
                        # _drain_samples scheme introduced (a fresh time.time()
                        # per drain meant ~5–20 ms of jitter per drain boundary
                        # during CPU bursts, which manifested as spec_staging
                        # gap-fill and visible 200 ms repeat-banding in the
                        # fast graph during noise bursts).
                        # Arrival wall time of the batch's first sample: the
                        # period re-peg in process_iq_data uses it instead of
                        # time.time(), so a processing backlog does not shift
                        # sample→UTC (FT8 period alignment).
                        self._chunk_rx_wall = _batch_rx_wall
                        self.process_iq_data(np.concatenate(_batch_chunks), 0, 0)
                        _batch_chunks  = []
                        _batch_ts_int  = None
                        _batch_ts_frac = None
                        _batch_n       = 0

                # Flush any remaining samples shorter than a full batch.
                if _batch_chunks and not getattr(self, '_flex_was_tx', False):
                    self._chunk_rx_wall = _batch_rx_wall
                    self.process_iq_data(np.concatenate(_batch_chunks), 0, 0)
            except Exception as exc:
                print(f"Queue get/process error: {exc}", flush=True)
                import traceback
                traceback.print_exc()
                continue

        except Exception as exc:
            print(f"Source loop error: {exc}", flush=True)
            import traceback
            traceback.print_exc()
            time.sleep(0.25)

    _stop_radio_source(self)
    _stop_usrp_source(self)
    _stop_sdrangel_source(self)
    _stop_sdrconnect_source(self)
    _stop_kiwi_source(self)


def _get_tuned_frequency_mhz(self):
    """Return current tuned frequency and source label from radio client status."""
    if self.source_mode == "wav":
        return self.center_freq_mhz, "WAV", None
    if self.source_mode == "airspy":
        ac = getattr(self, 'airspy_client', None)
        freq = ac.center_freq_mhz_actual if ac is not None else self.calling_freq_mhz
        return freq, "Airspy HF+", None
    if self.source_mode == "rtlsdr":
        rc = getattr(self, 'rtlsdr_client', None)
        freq = rc.center_freq_mhz_actual if rc is not None else self.calling_freq_mhz
        return freq, "NESDR Smart", None
    if self.source_mode == "usrp":
        uc = getattr(self, 'usrp_client', None)
        freq = uc.center_freq_mhz_actual if uc is not None else self.calling_freq_mhz
        return freq, "USRP B210", None
    if self.source_mode == "sdrangel":
        # UDP Sink output is centered on calling_freq (lo_offset applied inside SDRangel).
        return self.calling_freq_mhz, "SDRangel", None
    if self.source_mode == "sdrconnect":
        # The LO offset is mixed out in SDRconnectSource: output is centred on
        # calling_freq, or on the MSK144-alongside centre (set_center).
        sc = getattr(self, 'sdrconnect_client', None)
        freq = getattr(sc, 'center_freq_mhz', None) if sc is not None else None
        return (float(freq) if freq else self.calling_freq_mhz), "SDRplay", None
    if self.source_mode == "kiwi":
        kc = getattr(self, 'kiwi_client', None)
        freq = kc.center_freq_mhz_actual if kc is not None else self.calling_freq_mhz
        return freq, "KiwiSDR", getattr(kc, "bandwidth_hz", None)

    tuned_freq_mhz = None
    tuned_source = None
    tuned_bandwidth_hz = None
    if hasattr(self, 'radio_client') and self.radio_client:
        dax_setup = getattr(self.radio_client, '_dax_setup', None)
        if dax_setup:
            slice_freq = getattr(dax_setup, 'slice_frequency_mhz', None)
            pan_freq = getattr(dax_setup, 'pan_frequency_mhz', None)
            pan_bw = getattr(dax_setup, 'pan_bandwidth_hz', None)
            # DAXIQ always delivers IQ centred at the panadapter centre, regardless
            # of where the associated slice is tuned.  The slice dial frequency is a
            # cursor in the pan and does NOT determine the IQ stream centre.
            # Prefer pan_freq; fall back to slice_freq only when pan is unknown.
            if pan_freq is not None:
                tuned_freq_mhz = pan_freq
                tuned_source = 'Pan'
                tuned_bandwidth_hz = pan_bw
            elif slice_freq is not None:
                tuned_freq_mhz = slice_freq
                tuned_source = 'Slice'
    return tuned_freq_mhz, tuned_source, tuned_bandwidth_hz


def closeEvent(self, event):
    """Clean up on window close."""
    from .gui.visualizer import _SETTINGS

    # Signal panel windows that this is a real shutdown so their closeEvent
    # does not ignore the event and block teardown.
    self._app_closing = True

    _SETTINGS.setValue('source_mode',          self.source_mode)
    _SETTINGS.setValue('selected_wav_path',    self.selected_wav_path or '')
    _SETTINGS.setValue('status_window_geometry', self.saveGeometry())
    _SETTINGS.setValue('min_level',            self.min_level)
    _SETTINGS.setValue('max_level',            self.max_level)
    _SETTINGS.setValue('detect_min_level_f',   self.detect_min_level)
    _SETTINGS.setValue('detect_max_level_f',   self.detect_max_level)
    _SETTINGS.setValue('sync_detect_min_level_f', getattr(self, 'sync_detect_min_level', -5.0))
    _SETTINGS.setValue('sync_detect_max_level_f', getattr(self, 'sync_detect_max_level', 20.0))
    _SETTINGS.setValue('nb_factor',            self.nb_factor)
    _SETTINGS.setValue('nb_factor_v',          getattr(self, 'nb_factor_v', self.nb_factor))
    _td_sl = getattr(self, 'td_scale_slider', None)
    _SETTINGS.setValue('td_scale',             _td_sl.value() if _td_sl else 10)
    _SETTINGS.setValue('td_span',              int(getattr(self, 'td_span_ms', 200)))

    for win, geo_key, vis_key in [
        (getattr(self, '_fast_graph_win', None), 'fast_graph_geometry', 'fast_graph_visible'),
        (getattr(self, '_detect_win',     None), 'detect_geometry',     'detect_visible'),
        (getattr(self, '_sync_detect_win',None), 'sync_detect_geometry','sync_detect_visible'),
        (getattr(self, '_cand_map_win',   None), 'cand_map_geometry',   'cand_map_visible'),
        (getattr(self, '_iq_nb_win',      None), 'iq_nb_geometry',      'iq_nb_visible'),
        (getattr(self, '_reporting_win',  None), 'reporting_geometry',  'reporting_visible'),
        (getattr(self, '_trx_win',        None), 'trx_geometry',        'trx_visible'),
        (getattr(self, '_map65_win',      None), 'map65_geometry',      'map65_visible'),
        (getattr(self, '_band_map_win',   None), 'band_map_geometry',   'band_map_visible'),
        (getattr(self, '_roster_win',     None), 'roster_geometry',     'roster_visible'),
        (getattr(self, '_band_activity_win', None), 'band_activity_geometry', None),
        (getattr(self, '_flex_win',       None), 'flex_geometry',       None),
        (getattr(self, '_usrp_win',       None), 'usrp_geometry',       None),
        (getattr(self, '_airspy_win',     None), 'airspy_geometry',     None),
        (getattr(self, '_rtlsdr_win',     None), 'rtlsdr_geometry',     None),
        (getattr(self, '_sdrangel_win',   None), 'sdrangel_geometry',   None),
        (getattr(self, '_sdrconnect_win', None), 'sdrconnect_geometry', None),
        (getattr(self, '_screenshot_win', None), 'screenshot_geometry', None),
    ]:
        if win is not None:
            # The browser Roster has no Qt geometry; it saves its own.
            if hasattr(win, 'saveGeometry'):
                _SETTINGS.setValue(geo_key, win.saveGeometry())
            if vis_key is not None:
                # A panel a mode switch hid (MSK144 panels in FT8/FT4) was open.
                _SETTINGS.setValue(vis_key, win.isVisible()
                                   or bool(getattr(win, '_hidden_by_mode', False)))

    # Flush settings to disk now, BEFORE source teardown — so window states
    # survive even if a teardown step hangs and the user has to kill the process.
    _SETTINGS.sync()

    print("Shutting down...")
    self.running = False

    # WSJT-X for WS Skim lives for the WS Skim session; close it (only it).
    try:
        from .wsjtx import click_to_work
        click_to_work.stop(self)
    except Exception as exc:
        print(f"Could not close WSJT-X for WS Skim: {exc}", flush=True)

    if hasattr(self, 'update_timer'):
        self.update_timer.stop()

    if hasattr(self, 'radio_client'):
        _stop_radio_source(self)
    if getattr(self, '_airspy_started', False):
        _stop_airspy_source(self)
    if getattr(self, '_rtlsdr_started', False):
        _stop_rtlsdr_source(self)
    if getattr(self, '_kiwi_started', False):
        _stop_kiwi_source(self)
    if getattr(self, '_usrp_started', False):
        _stop_usrp_source(self)
    if getattr(self, '_sdrangel_started', False):
        _stop_sdrangel_source(self)
    if getattr(self, '_sdrconnect_started', False):
        _stop_sdrconnect_source(self)

    if hasattr(self, 'client_thread') and self.client_thread.isRunning():
        self.client_thread.quit()
        if not self.client_thread.wait(2000):
            print("Thread did not exit cleanly, terminating...")
            self.client_thread.terminate()
            self.client_thread.wait()

    # Stop reporter (flushes pending PSKReporter spots, closes UDP socket)
    rpt = getattr(self, 'reporter', None)
    if rpt is not None:
        rpt.stop()

    # Close all panel windows explicitly.  Since _PanelWindow is now a true
    # top-level window (parent=None), quitOnLastWindowClosed will not fire
    # until every top-level window is closed.  _app_closing=True above ensures
    # their closeEvent accepts rather than ignoring the event.
    for _attr in ('_fast_graph_win', '_detect_win', '_sync_detect_win', '_cand_map_win',
                  '_iq_nb_win',
                  '_reporting_win', '_band_map_win',
                  '_flex_win', '_usrp_win', '_airspy_win', '_rtlsdr_win',
                  '_sdrangel_win', '_sdrconnect_win', '_screenshot_win'):
        _w = getattr(self, _attr, None)
        if _w is not None:
            _w.close()

    # Safety net so a future top-level panel can't silently re-introduce the
    # "open window blocks quitOnLastWindowClosed -> shutdown hangs" bug: close
    # any remaining visible _PanelWindow that wasn't in the list above.
    try:
        from PyQt5 import QtWidgets as _QtW
        from .gui.panel_window import _PanelWindow as _PW
        for _w in _QtW.QApplication.topLevelWidgets():
            if isinstance(_w, _PW) and _w.isVisible():
                _w.close()
    except Exception:
        logger.debug('%s: ignored error', 'closeEvent', exc_info=True)

    # Close any open analysis windows (saves their settings automatically via closeEvent).
    for _w in list(getattr(self, '_analysis_windows', [])):
        try:
            _w.close()
        except Exception:
            logger.debug('%s: ignored error', 'closeEvent', exc_info=True)

    # Join TFMF / extract_and_decode / block-runtime workers so native
    # work is finished before the process exits. Leaving them running
    # can abort at interpreter shutdown (exit 134).
    stop = getattr(self, 'stop_background_workers', None)
    if callable(stop):
        stop(timeout_s=15.0)

    print("Shutdown complete")
    event.accept()
