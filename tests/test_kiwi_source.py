# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""KiwiSDR stream source: protocol parse, resample, fake server, click-to-work."""
from __future__ import annotations

import threading
import time

import numpy as np
import pytest

from ws_skim.sources import stream_source as ss
from ws_skim.sources.kiwi_source import (
    BANDWIDTH_HZ,
    DEFAULT_KIWI_RATE,
    TARGET_RATE,
    KiwiSDRSource,
    RateConverter,
    next_connection_stamp,
    build_snd,
    parse_msg,
    parse_snd,
)


def test_parse_msg_and_snd_roundtrip():
    assert parse_msg("MSG audio_rate=12000 sample_rate=12001.062106")["sample_rate"] == "12001.062106"
    assert parse_msg(b"MSG badp=0 version_maj=1 version_min=902")["version_min"] == "902"
    t = np.arange(64, dtype=np.float32)
    iq = np.exp(2j * np.pi * 1000.0 * t / 12000.0).astype(np.complex64)
    frame = build_snd(iq, seq=7, rssi_dbm=-73.0)
    flags, seq, rssi, out = parse_snd(frame)
    assert flags == 0 and seq == 7
    assert rssi == pytest.approx(-73.0, abs=0.15)
    assert out.shape == iq.shape
    err = np.max(np.abs(out - iq))
    assert err < 1e-4


def test_rate_converter_preserves_tone_and_count():
    in_rate, out_rate = DEFAULT_KIWI_RATE, TARGET_RATE
    n_in = int(in_rate * 0.2)  # 200 ms
    t = np.arange(n_in) / in_rate
    # 1 kHz tone, well inside both Nyquist frequencies.
    iq = np.exp(2j * np.pi * 1000.0 * t).astype(np.complex64)
    conv = RateConverter(in_rate, out_rate)
    # Feed in two chunks to exercise leftover state.
    mid = n_in // 2
    out = np.concatenate((conv.feed(iq[:mid]), conv.feed(iq[mid:])))
    expected = int(round(n_in * out_rate / in_rate))
    assert abs(len(out) - expected) <= 8
    spec = np.fft.fft(out * np.hanning(len(out)))
    freqs = np.fft.fftfreq(len(out), 1.0 / out_rate)
    peak = freqs[int(np.argmax(np.abs(spec)))]
    assert peak == pytest.approx(1000.0, abs=20.0)


class _FakeKiwi:
    """Minimal SND server: auth, rates, then a 1 kHz IQ tone."""

    def __init__(self):
        self.port = None
        self.commands: list[str] = []
        self._stop = threading.Event()
        self._thread = None
        self._server = None
        self.ready = threading.Event()
        #: URL paths seen, one per connection (the Kiwi's connection ids).
        self.paths: list[str] = []
        #: Like the real Kiwi: a connection reusing an id gets no answer.
        self.ignore_duplicate_ids = False
        #: Never answer at all (a full or wedged Kiwi).
        self.silent = False

    def start(self) -> int:
        self._thread = threading.Thread(target=self._run, daemon=True, name="fake-kiwi")
        self._thread.start()
        assert self.ready.wait(5), "fake Kiwi server did not start"
        return int(self.port)

    def stop(self) -> None:
        self._stop.set()
        if self._server is not None:
            try:
                self._server.shutdown()
            except Exception:
                pass
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._thread = None
        self._server = None

    def _handler(self, ws):
        stream_stop = threading.Event()
        streamer = None
        path = getattr(getattr(ws, "request", None), "path", "")
        duplicate = path in self.paths
        self.paths.append(path)
        mute = self.silent or (self.ignore_duplicate_ids and duplicate)

        def stream():
            rate = 12001.062106
            n = 512
            seq = 0
            t0 = 0
            while not self._stop.is_set() and not stream_stop.is_set():
                t = (t0 + np.arange(n)) / rate
                iq = (0.5 * np.exp(2j * np.pi * 1000.0 * t)).astype(np.complex64)
                try:
                    ws.send(build_snd(iq, seq=seq))
                except Exception:
                    break
                seq += 1
                t0 += n
                time.sleep(n / rate)

        try:
            for message in ws:
                text = message if isinstance(message, str) else message.decode("utf-8", "replace")
                self.commands.append(text)
                if mute:
                    continue
                if text.startswith("SET auth"):
                    ws.send("MSG version_maj=1 version_min=902 badp=0")
                    ws.send("MSG audio_rate=12000")
                    ws.send("MSG sample_rate=12001.062106")
                if text.startswith("SET mod=iq") and streamer is None:
                    streamer = threading.Thread(target=stream, daemon=True, name="fake-kiwi-iq")
                    streamer.start()
                if self._stop.is_set():
                    break
        finally:
            stream_stop.set()

    def _run(self) -> None:
        from websockets.sync.server import serve

        with serve(self._handler, "127.0.0.1", 0) as server:
            self._server = server
            self.port = server.socket.getsockname()[1]
            self.ready.set()
            server.serve_forever()


def test_source_connects_to_fake_kiwi_and_retunes():
    fake = _FakeKiwi()
    port = fake.start()
    src = KiwiSDRSource(center_freq_mhz=14.074, host="127.0.0.1", port=port)
    try:
        src.start()
        deadline = time.time() + 6
        pkt = None
        while time.time() < deadline:
            try:
                pkt = src.sample_queue.get(timeout=0.2)
                break
            except Exception:
                if src.status == "error":
                    pytest.fail(src.last_error)
        assert pkt is not None, f"no IQ received, status={src.status} err={src.last_error}"
        assert src.status == "ready"
        assert src.version == "1.902"
        assert src.kiwi_rate == pytest.approx(12001.062106)
        assert src.bandwidth_hz == BANDWIDTH_HZ
        samples = np.asarray(pkt.samples, dtype=np.complex64).reshape(-1)
        assert samples.size >= 100
        # Collect ~50 ms more and check the 1 kHz tone survived resampling.
        buf = [samples]
        end = time.time() + 0.6
        while time.time() < end:
            try:
                buf.append(np.asarray(src.sample_queue.get(timeout=0.1).samples).reshape(-1))
            except Exception:
                pass
        iq = np.concatenate(buf)
        spec = np.fft.fft(iq * np.hanning(len(iq)))
        freqs = np.fft.fftfreq(len(iq), 1.0 / src.target_rate)
        peak = freqs[int(np.argmax(np.abs(spec)))]
        assert peak == pytest.approx(1000.0, abs=40.0)
        # The KiwiSDR protocol takes kHz: 14.074 MHz is freq=14074.000.
        # Sending MHz tunes the Kiwi to ~14 kHz and yields only noise.
        assert any("SET mod=iq" in c and "freq=14074.000" in c.split()
                   for c in fake.commands)
        src.retune(7.074)
        deadline = time.time() + 2
        while time.time() < deadline and not any("freq=7074.000" in c for c in fake.commands):
            time.sleep(0.05)
        assert any("SET mod=iq" in c and "freq=7074.000" in c.split()
                   for c in fake.commands)
        assert not any("freq=7.074" in c or "freq=14.074" in c for c in fake.commands)
        assert any(c.startswith("SET ident_user=WS-Skim") for c in fake.commands)
        assert any(c.startswith("SET compression=0") for c in fake.commands)
        assert not any("password" in c.lower() and "secret" in c.lower() for c in fake.commands)
    finally:
        src.stop()
        fake.stop()
    assert src.status == "idle"


def test_classify_and_describe_kiwi_are_control_and_12khz():
    class App:
        source_mode = "kiwi"
        kiwi_client = KiwiSDRSource(center_freq_mhz=7.074, host="127.0.0.1")
        kiwi_client.center_freq_mhz_actual = 7.074

    control, caps = ss.classify("kiwi")
    assert control == ss.CONTROL
    assert caps.can_set_centre and not caps.follows_transceiver
    assert caps.separate_from_transceiver
    st = ss.describe(App())
    assert st is not None
    assert st.centre_hz == 7_074_000
    assert st.bandwidth_hz == BANDWIDTH_HZ
    assert st.control == ss.CONTROL
    assert st.source == "KiwiSDR"
    # 12 kHz around 7.074 covers the 40 m FT8 sub-band, not 20 m.
    assert st.covers_hz(7_075_000)
    assert not st.covers_hz(14_075_000)
    assert st.covers_band(7_074_000)
    assert not st.covers_band(14_074_000)


def test_click_to_work_ignores_kiwi_span():
    """A Kiwi on 20 m must not block a same-band click on the transceiver's 40 m."""
    from test_same_band_click import FakeRigctl, WSJTX, _app, _op_status
    from ws_skim.wsjtx import click_to_work as ctw

    rig = FakeRigctl(freq=7_074_000, mode="PKTUSB")
    app, lk, _clk, _sock = _app(rig, follows=False, centre=14_074_000, bw=12_000)
    app.source_mode = "kiwi"
    app._stream_state = ss.StreamState(
        centre_hz=14_074_000, bandwidth_hz=12_000, control=ss.CONTROL,
        capabilities=ss.Capabilities(can_set_centre=True,
                                    separate_from_transceiver=True),
        source="KiwiSDR")
    rig.freq = 7_074_000
    rig.mode = "PKTUSB"
    lk.feed(_op_status(dial=7_074_000), WSJTX)
    out = ctw.request(app, {"call": "7Z1XX", "mode": "FT8", "freq_hz": 7_075_200})
    assert out["ok"] is True, out

    # Without the flag, the 12 kHz 20 m span would be treated as the
    # transceiver view and the click would be refused.
    app._stream_state = ss.StreamState(
        centre_hz=14_074_000, bandwidth_hz=12_000, control=ss.CONTROL,
        capabilities=ss.Capabilities(can_set_centre=True),
        source="KiwiSDR")
    try:
        out = ctw.request(app, {"call": "7Z1XX", "mode": "FT8", "freq_hz": 7_075_200})
        assert out["ok"] is False
        assert "band" in out["message"].lower()
    finally:
        rig.close()


@pytest.mark.parametrize("mhz, khz", [(3.573, "3573.000"), (7.074, "7074.000"),
                                      (10.136, "10136.000"), (14.074, "14074.000"),
                                      (28.074, "28074.000")])
def test_mod_command_sends_frequency_in_khz(mhz, khz):
    cmd = KiwiSDRSource(center_freq_mhz=mhz)._mod_cmd()
    assert f"freq={khz}" in cmd.split()
    assert "mod=iq" in cmd


def _tone_levels(reject: bool, tone_hz: float = 2000.0):
    """dB at the tone and at its 12 kHz-rate image after 12 → 48 kHz."""
    in_rate = DEFAULT_KIWI_RATE
    n_in = int(in_rate * 2.0)
    t = np.arange(n_in) / in_rate
    x = (0.5 * np.exp(2j * np.pi * tone_hz * t)).astype(np.complex64)
    conv = RateConverter(in_rate, TARGET_RATE, reject_images=reject)
    y = np.concatenate([conv.feed(x[i:i + 4000]) for i in range(0, n_in, 4000)])
    y = y[2000:]
    spec = np.abs(np.fft.fft(y * np.hanning(len(y)))) + 1e-12
    freqs = np.fft.fftfreq(len(y), 1.0 / TARGET_RATE)

    def level(f):
        return 20 * np.log10(spec[np.argmin(np.abs(freqs - f))])

    # The first image of +2 kHz sits at 2 kHz - 12 kHz = -10 kHz.
    return level(tone_hz), level(tone_hz - in_rate), level(tone_hz + in_rate)


def test_rate_converter_rejects_interpolation_images():
    """Regression: images 12 kHz away were decoded as real stations.

    On 7.074 MHz the decoder reported FT8 messages at 7062 and 7086 kHz,
    copies of the real signals at 7074 kHz, from a Kiwi that only passes
    ±6 kHz.
    """
    tone, below, above = _tone_levels(True)
    assert tone - below > 60.0
    assert tone - above > 60.0
    # Without the filter the images are only ~28 dB down, so the check is real.
    tone0, below0, _ = _tone_levels(False)
    assert tone0 - below0 < 35.0


def test_rate_converter_passband_is_flat_enough_for_ft8():
    levels = []
    for f in (200.0, 1500.0, 3000.0, 4000.0):
        levels.append(_tone_levels(True, f)[0])
    assert max(levels) - min(levels) < 4.0


def test_connection_ids_are_never_reused(monkeypatch):
    import ws_skim.sources.kiwi_source as ks
    monkeypatch.setattr(ks, "_last_stamp", 0)      # restored after the test
    base = 1_000_000
    first = next_connection_stamp(base)
    again = next_connection_stamp(base)
    older = next_connection_stamp(5)
    assert first == base
    assert again > first and older > again
    ids = {next_connection_stamp(base) for _ in range(50)}
    assert len(ids) == 50


def test_slots_started_together_all_get_an_answer():
    """Regression (test.37): three slots started in the same millisecond
    shared one connection id; the Kiwi answered the first and ignored the
    other two, which sat at "connecting" forever."""
    fake = _FakeKiwi()
    fake.ignore_duplicate_ids = True
    port = fake.start()
    srcs = [KiwiSDRSource(center_freq_mhz=f, host="127.0.0.1", port=port)
            for f in (7.074, 10.136, 14.074)]
    try:
        for src in srcs:
            src.start()                       # back to back, no pause
        deadline = time.time() + 8
        while time.time() < deadline and not all(s.status == "ready" for s in srcs):
            time.sleep(0.05)
        assert [s.status for s in srcs] == ["ready"] * 3
        assert len(set(fake.paths)) == 3
    finally:
        for src in srcs:
            src.stop()
        fake.stop()


def test_a_kiwi_that_never_answers_ends_in_a_clear_error(monkeypatch):
    import ws_skim.sources.kiwi_source as ks
    monkeypatch.setattr(ks, "CONNECT_ATTEMPTS", 2)
    fake = _FakeKiwi()
    fake.silent = True
    port = fake.start()
    src = KiwiSDRSource(center_freq_mhz=7.074, host="127.0.0.1", port=port)
    src.handshake_timeout_s = 0.4
    try:
        src.start()
        deadline = time.time() + 8
        while time.time() < deadline and src.status != "error":
            time.sleep(0.05)
        assert src.status == "error"
        assert "did not answer" in src.last_error
        assert src.attempts == 2
        assert len(fake.paths) == 2           # tried again with a new id
        assert len(set(fake.paths)) == 2
    finally:
        src.stop()
        fake.stop()


def test_agc_is_off_by_default_and_uses_the_fixed_gain():
    from ws_skim.sources.kiwi_source import (
        AGC_ON_DECAY_MS, AGC_ON_SLOPE_DB, AGC_ON_THRESH_DB,
        DEFAULT_MAN_GAIN, KiwiSDRSource, clamp_man_gain,
    )
    src = KiwiSDRSource()
    assert src.agc is False
    assert src.man_gain == DEFAULT_MAN_GAIN == 50
    cmd = src._agc_cmd()
    assert cmd.startswith("SET agc=0 ")
    assert "manGain=50" in cmd
    assert "thresh=%d" % AGC_ON_THRESH_DB in cmd
    assert "slope=%d" % AGC_ON_SLOPE_DB in cmd
    assert "decay=%d" % AGC_ON_DECAY_MS in cmd
    src.agc = True
    assert "SET agc=1 " in src._agc_cmd()
    src.man_gain = 35
    assert "manGain=35" in src._agc_cmd()
    assert clamp_man_gain(-5) == 0
    assert clamp_man_gain(200) == 120
    assert clamp_man_gain("nope") == DEFAULT_MAN_GAIN


def test_set_agc_is_sent_on_a_live_connection_and_kept_across_retune():
    sent = []
    src = KiwiSDRSource(agc=False, man_gain=50)
    src.status = "ready"
    src._send = sent.append
    src.set_agc(False, 40)
    assert src.agc is False and src.man_gain == 40
    assert sent == ["SET agc=0 hang=0 thresh=-100 slope=6 decay=1000 manGain=40"]
    sent.clear()
    src.retune(10.1396)
    assert sent == []                         # retune does not touch AGC
    assert src.agc is False and src.man_gain == 40
    src.status = "connecting"
    src.set_agc(True, 50)
    assert sent == []                         # not yet ready; handshake will send
    assert src.agc is True and src.man_gain == 50
