"""Recovery after a Flex restart (Dec 17, 2026): radio identity by serial,
GUI client bind, receive-level retry after a silent start, WSJT-X for WS Skim
process reaping and CAT recovery."""
from __future__ import annotations

import json
import logging
import socket
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from flexclient import agc_cal
from flexclient.client import FlexDAXIQ
from flexclient.common import SMARTSDR_STATUS_MESSAGES, _format_status_detail
from flexclient.models import FlexRadio
from flexclient.owned_pan import OwnedPan, OwnedPanError, RadioState, same_handle
from flexclient.radio_identity import identity, is_ip_key, parse_serial
from tests.test_flex_owned_pan import FakeRadio, OP_PAN, OP_SLICE
from ws_skim.sources.control import flex as ctl
from ws_skim.wsjtx import cat_watch
from ws_skim.wsjtx.skim_session import SkimSession

SERIAL = "1234-5678-8600-0001"


# ── 1. radio identity ─────────────────────────────────────────────────────
def test_serial_is_parsed_from_the_info_reply():
    resp = 'model="FLEX-8600",chassis_serial="1234-5678-8600-0001",name="Shack",callsign="WA1HCO"'
    assert parse_serial(resp) == SERIAL
    assert parse_serial("serial=ABC") == "ABC"
    assert parse_serial("") == "" and parse_serial("model=x") == ""


def test_identity_prefers_the_serial_and_keeps_the_address_as_alias():
    assert identity(SERIAL, "192.168.1.60") == (SERIAL, ("192.168.1.60",))
    assert identity("", "192.168.1.60") == ("192.168.1.60", ())
    assert is_ip_key("192.168.1.83") and not is_ip_key(SERIAL)


def _levels(tmp_path, data):
    p = tmp_path / "flex_agc_levels.json"
    p.write_text(json.dumps(data))
    return p


def test_levels_filed_under_the_old_address_are_adopted_by_the_serial(tmp_path):
    # Jeff's file: 6 m = 33 filed under the address the radio had before it restarted.
    p = _levels(tmp_path, {"192.168.1.83": {"6m": {"level": 33, "noise_db": 17.8}}})
    assert agc_cal.load_saved_level(p, SERIAL, 50.313, ("192.168.1.60",)) is None
    assert agc_cal.adopt_legacy_levels(p, SERIAL, ("192.168.1.60",)) == "192.168.1.83"
    assert agc_cal.load_saved_level(p, SERIAL, 50.313, ("192.168.1.60",)) == 33
    data = json.loads(p.read_text())
    assert data["192.168.1.83"]["6m"]["level"] == 33          # old entry kept
    assert agc_cal.adopt_legacy_levels(p, SERIAL) is None     # only once


def test_levels_under_the_current_address_are_adopted_first(tmp_path):
    p = _levels(tmp_path, {"192.168.1.83": {"6m": {"level": 33}},
                           "192.168.1.60": {"6m": {"level": 40}}})
    assert agc_cal.adopt_legacy_levels(p, SERIAL, ("192.168.1.60",)) == "192.168.1.60"
    assert agc_cal.load_saved_level(p, SERIAL, 50.3) == 40


def test_levels_are_not_guessed_when_several_radios_are_filed(tmp_path):
    p = _levels(tmp_path, {"192.168.1.83": {"6m": {"level": 33}},
                           "192.168.1.84": {"6m": {"level": 20}}})
    assert agc_cal.adopt_legacy_levels(p, SERIAL, ("192.168.1.60",)) is None
    p = _levels(tmp_path, {"192.168.1.83": {"6m": {"level": 33}},
                           "OTHER-SERIAL": {"6m": {"level": 20}}})
    assert agc_cal.adopt_legacy_levels(p, SERIAL, ()) is None
    assert agc_cal.adopt_legacy_levels(p, "192.168.1.60", ()) is None   # no serial: nothing


def test_alias_lookup_and_save_under_the_serial(tmp_path):
    p = _levels(tmp_path, {"192.168.1.60": {"6m": {"level": 31}}})
    assert agc_cal.load_saved_level(p, SERIAL, 50.3, ("192.168.1.60",)) == 31
    assert agc_cal.save_level(p, SERIAL, 50.3, 35, 18.0)
    assert agc_cal.load_saved_level(p, SERIAL, 50.3) == 35
    assert agc_cal.load_saved_level(tmp_path / "missing.json", SERIAL, 50.3) is None


def _owned(tmp_path, **kw):
    state = RadioState()
    return OwnedPan(lambda cmd, timeout=5.0: "", state, client_ip="127.0.0.1", udp_port=4991,
                    store_path=str(tmp_path / "flex_owned_pan.json"), sleep=lambda s: None,
                    **kw)


def test_owned_pan_record_carries_serial_and_address(tmp_path):
    o = _owned(tmp_path, radio_key=SERIAL, radio_aliases=("192.168.1.60",))
    o.pan_id = 0x40000001
    o._save()
    rec = json.loads((tmp_path / "flex_owned_pan.json").read_text())
    assert rec["radio"] == SERIAL and rec["serial"] == SERIAL and rec["ip"] == "192.168.1.60"


def test_owned_pan_record_is_recognised_by_serial_after_an_address_change(tmp_path):
    o = _owned(tmp_path, radio_key=SERIAL, radio_aliases=("192.168.1.60",))
    assert o.record_is_ours({"radio": SERIAL, "serial": SERIAL, "ip": "192.168.1.83"})
    assert o.record_is_ours({"radio": "192.168.1.60"})                # old-style record
    assert not o.record_is_ours({"radio": "192.168.1.83"})            # old-style, other address
    assert not o.record_is_ours({"radio": "X", "serial": "OTHER", "ip": "192.168.1.60"})


def test_record_of_another_radio_is_left_alone(tmp_path, caplog):
    path = tmp_path / "flex_owned_pan.json"
    path.write_text(json.dumps({"radio": "OTHER", "serial": "OTHER", "pan": "0x40000001",
                                "slice": 1, "dax_channel": 3}))
    o = _owned(tmp_path, radio_key=SERIAL, radio_aliases=("192.168.1.60",))
    with caplog.at_level(logging.INFO):
        assert o.remove_leftover() is False
    assert path.exists() and "another radio" in caplog.text


# ── 2. GUI client bind ────────────────────────────────────────────────────
class FakeTcp:
    def __init__(self, appear_after=0, clients=None, bind_error=None):
        self.calls = 0
        self.appear_after = appear_after
        self.clients = clients if clients is not None else [
            {"client_id": "EB10B458", "handle": "0x1C40ABE2", "station": "FLEX-8600M",
             "program": "SmartSDR-Maestro"}]
        self.cmds = []
        self.refreshes = 0
        self.bind_error = bind_error

    def get_gui_clients(self):
        self.calls += 1
        return list(self.clients) if self.calls > self.appear_after else []

    def get_gui_client_ids(self):
        return [c["client_id"] for c in self.get_gui_clients()]

    def refresh_client_list(self):
        self.refreshes += 1
        return (1, 0)

    def send_command(self, cmd, timeout=5.0):
        self.cmds.append(cmd)
        if cmd.startswith("client bind") and self.bind_error:
            raise RuntimeError(self.bind_error)
        return ""


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def _radio(**kw):
    base = {"ip": "192.168.1.60", "port": 4992, "model": "FLEX-8600", "serial": "",
            "version": ""}
    base.update(kw)
    import dataclasses
    names = {f.name for f in dataclasses.fields(FlexRadio)}
    return FlexRadio(**{k: v for k, v in base.items() if k in names})


def _fd(tcp, own_pan=True):
    fd = FlexDAXIQ(radio_ip="127.0.0.1", own_pan=own_pan)
    fd._tcp = tcp
    return fd


def test_bind_waits_for_a_gui_client_that_appears_late(caplog):
    tcp = FakeTcp(appear_after=6)
    fd = _fd(tcp)
    clk = Clock()
    with caplog.at_level(logging.INFO):
        cid = fd._bind_gui_client(_radio(ip="192.168.1.60"), sleep=clk.sleep, clock=clk)
    assert cid == "EB10B458"
    assert "client bind client_id=EB10B458" in tcp.cmds
    assert tcp.refreshes >= 1
    assert fd.gui_client_handle == "0x1C40ABE2"
    assert "Bound to the radio's GUI client EB10B458 (handle 0x1C40ABE2, station FLEX-8600M" in caplog.text


def test_own_pan_does_not_start_unbound_when_no_gui_client_comes():
    tcp = FakeTcp(appear_after=10**6)
    fd = _fd(tcp)
    clk = Clock()
    with pytest.raises(RuntimeError, match="front-panel client"):
        fd._bind_gui_client(_radio(ip="192.168.1.60"), sleep=clk.sleep, clock=clk)
    assert not any(c.startswith("client bind") for c in tcp.cmds)
    assert clk.t <= fd.BIND_WAIT_S + 1


def test_following_smartsdr_still_connects_without_a_gui_client():
    fd = _fd(FakeTcp(appear_after=10**6), own_pan=False)
    clk = Clock()
    assert fd._bind_gui_client(_radio(ip="192.168.1.60"), sleep=clk.sleep, clock=clk) is None
    assert clk.t == 0.0


def test_bind_uses_the_discovery_ids_and_handles():
    fd = _fd(FakeTcp(clients=[]))
    radio = _radio(ip="192.168.1.60", gui_client_ids=["AAA"], gui_client_handles=["0x11"])
    assert fd._bind_gui_client(radio, sleep=lambda s: None) == "AAA"
    assert fd.gui_client_handle == "0x11"


def test_bind_timeout_means_a_new_connection():
    fd = _fd(FakeTcp(bind_error="Command timeout: client bind"))
    with pytest.raises(RuntimeError, match="TCP connection lost"):
        fd._bind_gui_client(_radio(ip="1.2.3.4"), sleep=lambda s: None)


def test_identify_radio_asks_info_when_discovery_had_no_serial():
    tcp = FakeTcp()
    tcp.send_command = lambda cmd, timeout=5.0: 'model="FLEX-8600",chassis_serial="S-1"'
    fd = _fd(tcp)
    fd._identify_radio(_radio(ip="192.168.1.60"))
    assert fd.radio_key == "S-1" and fd.radio_aliases == ("192.168.1.60",)
    fd._identify_radio(_radio(ip="192.168.1.61", serial="S-2"))
    assert fd.radio_key == "S-2"


def test_slice_owner_is_logged_and_a_wrong_owner_warned(tmp_path, caplog):
    o = _owned(tmp_path, radio_key=SERIAL)
    o.gui_client_handle = "0x1C40ABE2"
    o.slice_id = 1
    o.state.feed("S1|slice 1 in_use=1 index_letter=B client_handle=0x1C40ABE2 pan=0x40000001")
    with caplog.at_level(logging.INFO):
        assert o.log_slice_owner() is True
    assert "belongs to client handle 0x1C40ABE2" in caplog.text
    o.state.feed("S1|slice 1 client_handle=0x22222222")
    with caplog.at_level(logging.INFO):
        assert o.log_slice_owner() is False
    assert "may not find it" in caplog.text
    assert same_handle("0x1C40ABE2", "1c40abe2") and not same_handle("0x1", "0x2")


def test_every_new_start_failure_reason_is_logged(monkeypatch, caplog):
    from ws_skim.sources.control import flex as fx
    monkeypatch.setattr(fx, "_set_dual_pol", lambda self, on: None)
    reasons = iter(["No FlexRadio found on network"] * 6 + ["No SmartSDR client"] + ["x"] * 0)

    class RC:
        own_pan = False

        def start(self):
            raise RuntimeError(next(reasons))

        def stop(self):
            pass

    app = SimpleNamespace(_radio_started=False, radio_client=RC())
    with caplog.at_level(logging.WARNING):
        for _ in range(7):
            app._flex_retry_at = 0.0
            assert fx._start_radio_source(app) is False
    msgs = [r.getMessage() for r in caplog.records if "Could not start" in r.getMessage()]
    assert len(msgs) == 4                     # attempts 1-3, then the new reason at 7
    assert "attempt 7" in msgs[-1] and "No SmartSDR client" in msgs[-1]


def test_connection_loss_is_remembered_for_the_cat_watch(monkeypatch):
    from ws_skim.sources.control import flex as fx
    monkeypatch.setattr(fx, "_stop_radio_source", lambda self: None)
    app = SimpleNamespace(_radio_started=True, radio_client=SimpleNamespace(connection_lost=True))
    assert fx._check_radio_connection(app) is False
    assert getattr(app, "_flex_lost_at", None) is not None


# ── 3. receive level after a silent start ─────────────────────────────────
class FakeTap:
    def __init__(self, samples):
        self.samples = samples
        self.closed = False

    def read(self, seconds):
        return self.samples

    def close(self):
        self.closed = True


class FakeOwned:
    def __init__(self, tx=False):
        self.tx = tx
        self.slice_letter = "B"
        self.radio_key = SERIAL
        self.radio_aliases = ("192.168.1.60",)
        self.target_center_mhz = 50.28
        self.reported_center_mhz = 50.28
        self.levels = []

    def radio_transmitting(self):
        return self.tx

    def slice_settings(self):
        return {"dax": "2"}

    def current_agc_level(self):
        return 10

    def set_agc_off(self):
        return True

    def set_agc_level(self, n):
        self.levels.append(n)
        return True


NOISE = np.random.default_rng(1).normal(0, 0.01, 24000)
SILENCE = np.zeros(24000)


def test_has_audio_tells_noise_from_digital_silence():
    assert agc_cal.has_audio(NOISE)
    assert not agc_cal.has_audio(SILENCE)
    assert not agc_cal.has_audio(None) and not agc_cal.has_audio(NOISE[:100])


def test_is_no_audio():
    assert agc_cal.is_no_audio(agc_cal.CalResult(10, False, reason="no audio from the slice to measure"))
    assert agc_cal.is_no_audio(agc_cal.CalResult(10, False, reason="no DAX audio from WS Skim's slice to measure"))
    assert not agc_cal.is_no_audio(agc_cal.CalResult(10, False, reason="could not bring the noise to 20 dB"))
    assert not agc_cal.is_no_audio(agc_cal.CalResult(33, True))


def _agc_fd(tap_samples, tx=False):
    fd = FlexDAXIQ(radio_ip="127.0.0.1", own_pan=True)
    clk = Clock()
    fd._agc_clock = clk
    fd.owned = FakeOwned(tx=tx)
    taps = []

    def factory(letter):
        t = FakeTap(tap_samples)
        taps.append(t)
        return t

    fd.agc_audio_tap_factory = factory
    fd.restarts = 0

    def recal():
        fd.restarts += 1
    fd.recalibrate_agc = recal
    return fd, clk, taps


def test_silent_start_schedules_a_look_and_audio_restarts_the_level_setting():
    fd, clk, taps = _agc_fd(NOISE)
    fd._schedule_agc_retry()
    assert fd._agc_maybe_retry() is False and not taps       # not due yet
    clk.t = fd.AGC_RETRY_DELAYS_S[0]
    assert fd._agc_maybe_retry() is True
    assert fd.restarts == 1 and taps[0].closed
    assert fd._agc_retry_due is None and fd._agc_retry_count == 0


def test_still_silent_backs_off_and_never_hammers():
    fd, clk, taps = _agc_fd(SILENCE)
    fd._schedule_agc_retry()
    dues = []
    for _ in range(7):
        clk.t = fd._agc_retry_due
        assert fd._agc_maybe_retry() is False
        dues.append(fd._agc_retry_due - clk.t)
    assert dues[:4] == list(fd.AGC_RETRY_DELAYS_S[1:])
    assert dues[-1] == fd.AGC_RETRY_DELAYS_S[-1]
    assert fd.restarts == 0 and len(taps) == 7 and all(t.closed for t in taps)


def test_no_look_while_transmitting():
    fd, clk, taps = _agc_fd(NOISE, tx=True)
    fd._schedule_agc_retry()
    clk.t = 100.0
    assert fd._agc_maybe_retry() is False
    assert not taps and fd._agc_retry_due == 100.0 + fd.AGC_RETRY_TX_S


def test_agc_run_without_audio_schedules_the_retry_and_keeps_the_saved_level(tmp_path):
    p = _levels(tmp_path, {"192.168.1.83": {"6m": {"level": 33}}})
    fd = FlexDAXIQ(radio_ip="127.0.0.1", own_pan=True)
    fd.owned = FakeOwned()
    fd.agc_store_path = str(p)
    fd.agc_audio_tap_factory = None          # no DAX audio at all
    fd._agc_run(fd._agc_gen)
    assert fd.owned.levels[0] == 33           # the old address's level, adopted
    assert fd.agc_result.level == 33 and not fd.agc_result.measured
    assert fd._agc_retry_due is not None
    assert "measured again when it arrives" in fd.agc_status


def test_restart_forgets_a_pending_look():
    fd, clk, taps = _agc_fd(NOISE)
    fd._schedule_agc_retry()
    fd._reset_for_start()
    assert fd._agc_retry_due is None and fd._agc_retry_count == 0


# ── 4a. WSJT-X for WS Skim is reaped ──────────────────────────────────────
class FakeProc:
    def __init__(self, code=None):
        self.code = code
        self.waited = threading.Event()

    def poll(self):
        return self.code

    def wait(self, timeout=None):
        self.waited.set()
        return 0


def _session(running=False, **kw):
    return SkimSession(program_finder=lambda: "/usr/local/bin/wsjtx", running=lambda: running,
                       popen=lambda *a, **k: FakeProc(), record_loader=lambda: {"letter": "B"},
                       ini="/nonexistent/WSJT-X - Skim.ini", **kw)


def test_an_exited_launcher_is_reaped_even_while_wsjtx_talks_udp():
    s = _session()
    s.proc = FakeProc(code=0)
    link = SimpleNamespace(alive=True)
    assert s.is_running(link) is True
    assert s.proc is None                    # reaped, no defunct process left


def test_a_running_child_counts_as_running():
    s = _session()
    s.proc = FakeProc()
    assert s.is_running() is True and s.proc is not None


def test_close_reaps_the_child_in_the_background():
    s = _session()
    p = FakeProc()
    s.proc = p
    s.close(None)
    assert p.waited.wait(2.0) and s.proc is None


def test_start_records_when():
    clk = Clock()
    clk.t = 42.0
    s = _session(clock=clk)
    assert s.start(None) is True and s.started_at == 42.0


# ── 4b. CAT recovery ──────────────────────────────────────────────────────
def _hamlib_server(reply):
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)

    def serve():
        while True:
            try:
                c, _ = srv.accept()
            except OSError:
                return
            with c:
                c.recv(64)
                if reply is not None:
                    c.sendall(reply)
                else:
                    threading.Event().wait(1.0)      # accepts but never answers
    threading.Thread(target=serve, daemon=True).start()
    return srv


def test_hamlib_probe_needs_a_frequency_not_just_a_connection():
    good = _hamlib_server(b"50313000\n")
    silent = _hamlib_server(None)
    error = _hamlib_server(b"RPRT -11\n")
    try:
        assert cat_watch.hamlib_responds(good.getsockname()[1], timeout=1.0)
        assert not cat_watch.hamlib_responds(silent.getsockname()[1], timeout=0.3)
        assert not cat_watch.hamlib_responds(error.getsockname()[1], timeout=1.0)
    finally:
        for s in (good, silent, error):
            s.close()
    free = socket.socket(); free.bind(("127.0.0.1", 0)); port = free.getsockname()[1]; free.close()
    assert not cat_watch.hamlib_responds(port, timeout=0.3)


def test_cat_port_is_read_from_wsjtx_for_ws_skim_settings(tmp_path):
    ini = tmp_path / "WSJT-X - Skim.ini"
    ini.write_text("[Configuration]\nRig=Hamlib NET rigctl\nCATNetworkPort=localhost:4533\n")
    assert cat_watch.cat_port_from_ini(ini) == 4533
    ini.write_text("[Configuration]\nRig=Hamlib NET rigctl\nCATNetworkPort=192.168.1.5:4533\n")
    assert cat_watch.cat_port_from_ini(ini) is None
    ini.write_text("[Configuration]\nRig=IC-7300\n")
    assert cat_watch.cat_port_from_ini(ini) is None
    assert cat_watch.cat_port_from_ini(tmp_path / "none.ini") is None


class FakeLink:
    def __init__(self):
        self.closed = 0
        self.busy = ""

    def busy_reason(self):
        return self.busy

    def close_wsjtx(self):
        self.closed += 1
        return True


class FakeSession:
    def __init__(self, running=True, started_at=None):
        self.running = running
        self.started_at = started_at
        self.starts = 0
        self.note = ""

    def is_running(self, link=None):
        return self.running

    def start(self, link=None):
        self.starts += 1
        self.running = True
        return True


def _watch(answers):
    clk = Clock()
    seq = iter(answers)
    w = cat_watch.CatWatch(probe=lambda port: next(seq), port_finder=lambda: 4533, clock=clk)
    return w, clk


def test_nCAT_coming_back_restarts_only_wsjtx_for_ws_skim():
    w, clk = _watch([True, False, False, True, True, True])
    sess, link = FakeSession(started_at=-100.0), FakeLink()
    for _ in range(3):                        # answering, then nCAT restarts
        w.step(sess, link); clk.t += 5
    assert w.pending_since is not None and link.closed == 0
    clk.t += 20                               # radio connected long enough
    assert w.step(sess, link) == "closing" and link.closed == 1
    sess.running = False                      # it closed
    clk.t += 5
    assert w.step(sess, link) == "restarted" and sess.starts == 1
    clk.t += 5
    assert w.step(sess, link) == "" and link.closed == 1      # done, no loop


def test_waits_while_the_port_accepts_but_does_not_answer():
    w, clk = _watch([False] * 5)
    sess, link = FakeSession(started_at=-100.0), FakeLink()
    w.step(sess, link, flex_lost_at=1.0, flex_up=True)
    for _ in range(4):
        clk.t += 30
        w.step(sess, link, flex_lost_at=1.0, flex_up=True)
    assert link.closed == 0 and w.pending_since is not None


def test_after_a_radio_loss_waits_for_the_radio_then_restarts():
    w, clk = _watch([True] * 10)
    sess, link = FakeSession(started_at=-100.0), FakeLink()
    assert w.step(sess, link, flex_lost_at=5.0, flex_up=False) == "waiting for the radio"
    assert link.closed == 0
    clk.t += 5
    assert w.step(sess, link, flex_lost_at=5.0, flex_up=True) == "waiting for the radio"
    clk.t += w.FLEX_SETTLE_S
    assert w.step(sess, link, flex_lost_at=5.0, flex_up=True) == "closing"


def test_never_restarts_while_transmitting_or_enable_tx_is_on():
    w, clk = _watch([True] * 10)
    sess, link = FakeSession(started_at=-100.0), FakeLink()
    link.busy = "WSJT-X for WS Skim is transmitting."
    w.step(sess, link, flex_lost_at=1.0, flex_up=True)
    clk.t += 60
    assert w.step(sess, link, flex_lost_at=1.0, flex_up=True) == "busy" and link.closed == 0
    link.busy = ""
    clk.t += 5
    assert w.step(sess, link, flex_lost_at=1.0, flex_up=True) == "closing"


def test_a_copy_started_after_the_cat_came_back_is_left_alone():
    w, clk = _watch([False, True, True])
    sess, link = FakeSession(started_at=None), FakeLink()
    w.step(sess, link); clk.t += 5
    w.step(sess, link)                        # CAT came back at t=5
    sess.started_at = clk.t + 1               # WS Skim started it after that
    clk.t += 30
    assert w.step(sess, link) == "" and link.closed == 0 and w.pending_since is None


def test_not_running_means_nothing_to_restart():
    w, clk = _watch([False, True, True])
    sess, link = FakeSession(running=False), FakeLink()
    w.step(sess, link); clk.t += 30
    w.step(sess, link); clk.t += 30
    assert w.step(sess, link) == "" and link.closed == 0 and sess.starts == 0


def test_a_copy_that_does_not_close_is_left_alone_with_a_note():
    w, clk = _watch([False, True, True, True])
    sess, link = FakeSession(started_at=-100.0), FakeLink()
    w.step(sess, link); clk.t += 30
    assert w.step(sess, link) == "closing"
    clk.t += w.CLOSE_WAIT_S + 1
    assert w.step(sess, link) == "close timed out"
    assert "did not close" in w.note and sess.starts == 0


def test_step_app_ignores_skim_without_own_panadapter():
    w, clk = _watch([True])
    app = SimpleNamespace(radio_client=SimpleNamespace(own_pan=False), _skim_session=FakeSession())
    assert w.step_app(app) == ""


# ── panadapter disappears while TCP stays up + max-panadapter handling ───────

def test_status_0x50000029_is_mapped():
    assert 0x50000029 in SMARTSDR_STATUS_MESSAGES
    assert "Client stream ID not found" in _format_status_detail(0x50000029)


def test_pan_gone_is_confirmed_across_two_checks_and_resets_if_back(caplog):
    clock = [0.0]
    radio = FakeRadio()
    o = OwnedPan(radio.send, radio.state, client_ip="127.0.0.1", udp_port=50000,
                 sleep=lambda _: None, clock=lambda: clock[0], settle_s=0.0)
    pan = o.create(50.313)
    assert not o.gone and not o.confirmed_gone

    # Front panel crashes: our pan disappears while TCP stays open.
    radio.pans.pop(pan)
    radio.slices.pop(o.slice_id, None)
    radio.state.feed(f"S0|display pan 0x{pan:08X} removed")
    assert o.gone and not o.confirmed_gone

    with caplog.at_level(logging.WARNING, logger="flexclient.owned_pan"):
        clock[0] += o.CHECK_INTERVAL_S + 1
        o.check()
        assert not o.confirmed_gone          # 1/2: not confirmed yet

        clock[0] += o.GONE_RECHECK_INTERVAL_S + 1
        o.check()
        assert o.confirmed_gone              # 2/2: confirmed gone -> reconnect

    # Teardown skips display pan r when the pan is already gone from the radio.
    before_cmds = list(radio.cmds)
    o.teardown()
    assert not any(c.startswith("display pan r") for c in radio.cmds[len(before_cmds):])
    assert o.pan_id is None


def test_pan_gone_check_resets_if_pan_reappears_before_second_check():
    clock = [0.0]
    radio = FakeRadio()
    o = OwnedPan(radio.send, radio.state, client_ip="127.0.0.1", udp_port=50000,
                 sleep=lambda _: None, clock=lambda: clock[0], settle_s=0.0)
    pan = o.create(50.313)
    saved_pan = radio.pans.pop(pan)
    radio.state.feed(f"S0|display pan 0x{pan:08X} removed")

    clock[0] += o.CHECK_INTERVAL_S + 1
    o.check()
    assert not o.confirmed_gone and o._gone_checks == 1

    # Pan reappears before the confirmation check.
    radio.pans[pan] = saved_pan
    radio.dump()
    clock[0] += o.GONE_RECHECK_INTERVAL_S + 1
    o.check()
    assert not o.confirmed_gone and o._gone_checks == 0


def test_remove_leftover_cleans_up_reboot_restored_pan_with_cleared_dax(tmp_path):
    radio = FakeRadio()
    store = tmp_path / "owned.json"
    o = OwnedPan(radio.send, radio.state, client_ip="127.0.0.1", udp_port=50000,
                 store_path=str(store), radio_key="1234-5678",
                 radio_aliases=("192.168.1.83",),
                 sleep=lambda _: None, settle_s=0.0)
    pan = o.create(50.313)
    o.start_stream(96000)

    # Simulate radio reboot with persistence: stream gone, daxiq_channel cleared
    # to 0, but exact pan + muted non-TX slice remain alongside operator's pan.
    radio.streams.clear()
    radio.pans[pan]["daxiq_channel"] = 0
    radio.state = RadioState()
    radio.dump()

    o2 = OwnedPan(radio.send, radio.state, client_ip="127.0.0.1", udp_port=50000,
                  store_path=str(store), radio_key="1234-5678",
                  radio_aliases=("192.168.1.60",),
                  sleep=lambda _: None, settle_s=0.0)
    assert o2.remove_leftover() is True
    assert set(radio.pans) == {OP_PAN}
    assert OP_SLICE in radio.slices
    assert not store.exists()


def test_remove_leftover_never_removes_only_pan_or_unmuted_slice_on_reboot(tmp_path):
    radio = FakeRadio()
    store = tmp_path / "owned.json"
    o = OwnedPan(radio.send, radio.state, client_ip="127.0.0.1", udp_port=50000,
                 store_path=str(store), radio_key="1234-5678",
                 sleep=lambda _: None, settle_s=0.0)
    pan = o.create(50.313)
    o.start_stream(96000)
    # If the slice is unmuted (e.g. operator is using it), do NOT remove.
    radio.streams.clear()
    radio.pans[pan]["daxiq_channel"] = 0
    radio.slices[o.slice_id]["audio_mute"] = 0
    radio.state = RadioState()
    radio.dump()

    o2 = OwnedPan(radio.send, radio.state, client_ip="127.0.0.1", udp_port=50000,
                  store_path=str(store), radio_key="1234-5678",
                  sleep=lambda _: None, settle_s=0.0)
    assert o2.remove_leftover() is False
    assert pan in radio.pans


def test_create_reports_plain_english_when_max_panadapters_open(tmp_path):
    radio = FakeRadio()
    # Two pans already exist on the radio (e.g. M-model at its 2-pan limit).
    second_pan = 0x40000001
    radio.pans[second_pan] = {"center": 50.313, "daxiq_channel": 0, "rxant": "ANT1"}
    radio.slices[1] = {"pan": second_pan, "freq": 50.313, "tx": 0, "audio_mute": 0, "dax": 0}
    radio.dump()

    def reject_third_pan(cmd, timeout=5.0):
        if cmd.startswith("display pan c "):
            # Radio returns a 3rd pan id, then SmartSDR-M closes it immediately
            # (no slice, pan not in state.pans).
            return "0x40000002,0x42000002"
        return radio.send(cmd, timeout=timeout)

    store = tmp_path / "owned.json"
    o = OwnedPan(reject_third_pan, radio.state, client_ip="127.0.0.1", udp_port=50000,
                 store_path=str(store), radio_key="1234-5678",
                 sleep=lambda _: None, settle_s=0.0)
    with pytest.raises(OwnedPanError, match="maximum panadapters open"):
        o.create(50.313)
    # Neither existing pan was touched, and no stale record remains.
    assert set(radio.pans) == {OP_PAN, second_pan}
    assert not any(c.startswith("display pan r") for c in radio.cmds)
    assert o.pan_id is None and not store.exists()


def test_start_stream_0x50000029_reports_plain_english_when_max_pans_open(tmp_path):
    radio = FakeRadio()
    second_pan = 0x40000005
    radio.pans[second_pan] = {"center": 50.313, "daxiq_channel": 0, "rxant": "ANT1"}
    radio.slices[5] = {"pan": second_pan, "freq": 50.313, "tx": 0, "audio_mute": 0, "dax": 0}
    radio.dump()

    o = OwnedPan(radio.send, radio.state, client_ip="127.0.0.1", udp_port=50000,
                 store_path=str(tmp_path / "owned.json"), radio_key="1234-5678",
                 sleep=lambda _: None, settle_s=0.0)
    pan = o.create(50.313)
    # Radio closes our pan just before dax iq set.
    radio.pans.pop(pan)
    radio.state.feed(f"S0|display pan 0x{pan:08X} removed")

    def fail_dax(cmd, timeout=5.0):
        if cmd.startswith("dax iq set "):
            raise RuntimeError(
                f"Radio rejected {cmd!r}: 0x50000029 (Client stream ID not found)"
            )
        return radio.send(cmd, timeout=timeout)

    o._send_raw = fail_dax
    with pytest.raises(OwnedPanError, match="maximum panadapters open"):
        o.start_stream(96000)
    assert o.pan_id is None
    assert set(radio.pans) == {OP_PAN, second_pan}


def test_pan_gone_triggers_reconnect_backoff_and_cat_watch(monkeypatch):
    clk = Clock()
    clk.t = 100.0
    monkeypatch.setattr(ctl.time, "monotonic", clk)
    monkeypatch.setattr(ctl, "_set_dual_pol", lambda self, on: None)
    monkeypatch.setattr(ctl, "_clear_decode_panel_on_source_start", lambda self: None)
    monkeypatch.setattr(ctl, "_reconcile_flex_pan_now", lambda self: None)

    stops = []
    client = SimpleNamespace(
        connection_lost=False,
        pan_gone=True,
        own_pan=True,
        owned=SimpleNamespace(confirmed_gone=True),
        stop=lambda: stops.append(clk.t),
        start=lambda: None,
    )
    app = SimpleNamespace(radio_client=client, _radio_started=True, _flex_last_error="")

    # First pan-gone event: stops source, records _flex_lost_at, backs off 2 s.
    assert ctl._check_radio_connection(app) is False
    assert app._radio_started is False
    assert len(stops) == 1
    assert app._flex_lost_at == 100.0
    assert app._flex_pan_gone_count == 1
    assert app._flex_retry_at == 100.0 + ctl.PAN_GONE_DELAYS_S[0]
    assert "panadapter disappeared" in app._flex_last_error

    # Still backing off -> _start_radio_source does not hammer the radio.
    assert ctl._start_radio_source(app) is False
    clk.t = app._flex_retry_at + 0.1
    assert ctl._start_radio_source(app) is True

    # Second pan-gone within the backoff window -> longer delay (5 s).
    assert ctl._check_radio_connection(app) is False
    assert app._flex_pan_gone_count == 2
    assert app._flex_retry_at == pytest.approx(clk.t + ctl.PAN_GONE_DELAYS_S[1])

    # After a quiet period (> PAN_GONE_BACKOFF_WINDOW_S), backoff resets to 1.
    clk.t += ctl.PAN_GONE_BACKOFF_WINDOW_S + 10.0
    assert ctl._start_radio_source(app) is True
    assert ctl._check_radio_connection(app) is False
    assert app._flex_pan_gone_count == 1


def test_pan_gone_waits_for_front_panel_then_recovers_agc_and_wsjtx(monkeypatch):
    clk = Clock()
    clk.t = 200.0
    monkeypatch.setattr(ctl.time, "monotonic", clk)
    monkeypatch.setattr(ctl, "_set_dual_pol", lambda self, on: None)
    monkeypatch.setattr(ctl, "_clear_decode_panel_on_source_start", lambda self: None)
    monkeypatch.setattr(ctl, "_reconcile_flex_pan_now", lambda self: None)

    front_panel_back = [False]
    recal_calls = []

    class StubClient:
        own_pan = True
        connection_lost = False

        def __init__(self):
            self.pan_gone = True
            self.owned = SimpleNamespace(confirmed_gone=True)

        def stop(self):
            self.owned = None
            self.pan_gone = False

        def start(self):
            if not front_panel_back[0]:
                raise RuntimeError(
                    "No SmartSDR or radio front-panel client is on the radio yet; "
                    "WS Skim makes its panadapter once one is there"
                )
            self.owned = SimpleNamespace(confirmed_gone=False)
            self.pan_gone = False
            recal_calls.append(clk.t)

    rc = StubClient()
    app = SimpleNamespace(radio_client=rc, _radio_started=True, _flex_last_error="")
    watch = cat_watch.CatWatch(probe=lambda _p: front_panel_back[0], port_finder=lambda: 4533, clock=clk)
    sess = FakeSession(started_at=10.0)
    link = FakeLink()
    app._skim_session = sess
    app._skim_link = link

    # 1. Pan disappears while TCP stays up -> cat_watch treats flex as down,
    #    _check_radio_connection stops source and arms _flex_lost_at.
    assert watch.step_app(app) == ""
    assert ctl._check_radio_connection(app) is False
    assert app._flex_lost_at == 200.0

    # 2. Front panel is still crashed -> reconnect waits and backs off without
    #    creating an unbound pan.
    clk.t = app._flex_retry_at + 0.1
    assert ctl._start_radio_source(app) is False
    assert rc.owned is None
    assert "No SmartSDR or radio front-panel client" in app._flex_last_error
    assert watch.step_app(app) == ""
    assert link.closed == 0

    # 3. Front panel and operator pan return -> reconnect succeeds, receive
    #    level calibration runs, and cat_watch restarts WSJT-X for WS Skim.
    front_panel_back[0] = True
    clk.t = app._flex_retry_at + 0.1
    assert ctl._start_radio_source(app) is True
    assert rc.owned is not None and len(recal_calls) == 1
    assert watch.step_app(app) == "waiting for the radio"
    clk.t += watch.FLEX_SETTLE_S + 1.0
    assert watch.step_app(app) == "closing"
    assert link.closed == 1
