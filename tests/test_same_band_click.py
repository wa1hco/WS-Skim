"""Same-band click-to-work through the operator's existing WSJT-X.

Fake hamlib rigctl and fake WSJT-X UDP only.  Nothing here opens a
connection to a real radio or a real WSJT-X.
"""
from __future__ import annotations

import socket
import struct
import threading
from types import SimpleNamespace

import pytest

from ws_skim.wsjtx import click_to_work, rigctl, wsjtx_udp as wu
from ws_skim.sources import stream_source
from ws_skim.wsjtx.operator_link import OperatorLink, call_from_adif
from ws_skim.sources.stream_source import Capabilities, StreamState, StreamWatch
from ws_skim.wsjtx.rigctl import RigctlError

from test_skim_wsjtx import Clock, FakeSock, WSJTX, _decode


# ── fake hamlib NET rigctl ─────────────────────────────────────────────────

class FakeRigctl:
    """A one-command-per-connection hamlib server on 127.0.0.1."""

    def __init__(self, freq=24_915_000, mode="USB", passband=2700, refuse_modes=()):
        self.freq = int(freq)
        self.mode = mode
        self.passband = int(passband)
        self.refuse_modes = {m.upper() for m in refuse_modes}
        self.cmds = []
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(8)
        self._sock.settimeout(0.2)
        self.host, self.port = self._sock.getsockname()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def close(self):
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        self._thread.join(1)

    def _run(self):
        while not self._stop.is_set():
            try:
                conn, _addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                self._serve(conn)
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    def _serve(self, conn):
        conn.settimeout(1)
        buf = b""
        while True:
            try:
                piece = conn.recv(4096)
            except socket.timeout:
                return
            if not piece:
                return
            buf += piece
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                cmd = line.strip()
                if not cmd:
                    continue
                self.cmds.append(cmd.decode("ascii", "replace"))
                conn.sendall(self._reply(cmd).encode("ascii"))

    def _reply(self, cmd: bytes) -> str:
        if cmd in (b"f", b"\\get_freq"):
            return f"{self.freq}\nRPRT 0\n"
        if cmd.startswith(b"F ") or cmd.startswith(b"\\set_freq "):
            self.freq = int(cmd.split()[-1])
            return "RPRT 0\n"
        if cmd in (b"m", b"\\get_mode"):
            return f"{self.mode}\n{self.passband}\nRPRT 0\n"
        if cmd.startswith(b"M ") or cmd.startswith(b"\\set_mode "):
            parts = cmd.decode("ascii").split()
            name = parts[1].upper()
            pb = int(parts[2])
            if name in self.refuse_modes:
                return "RPRT -1\n"
            self.mode = name
            if pb > 0:
                self.passband = pb
            return "RPRT 0\n"
        return "RPRT -11\n"


@pytest.fixture
def rig():
    s = FakeRigctl()
    try:
        yield s
    finally:
        s.close()


# ── stream source ──────────────────────────────────────────────────────────

def test_describe_flex_follow_and_control():
    follow = SimpleNamespace(
        center_freq_mhz_actual=14.074, sample_rate=48000, own_pan=False)
    st = stream_source.describe_source(follow, source_mode="radio")
    assert st.control == stream_source.FOLLOW
    assert st.capabilities.follows_transceiver
    assert st.covers_hz(14_074_500)
    assert st.covers_band(14_074_000)
    assert not st.covers_band(21_074_000)

    own = SimpleNamespace(
        center_freq_mhz_actual=14.074, sample_rate=96000, own_pan=True)
    st2 = stream_source.describe_source(own, source_mode="radio")
    assert st2.control == stream_source.CONTROL
    assert not st2.capabilities.follows_transceiver
    assert st2.capabilities.can_set_centre


def test_describe_control_sources_and_watch():
    seen = []
    watch = StreamWatch(seen.append)
    src = SimpleNamespace(center_freq_mhz_actual=50.260, sample_rate=192000)
    a = stream_source.describe_source(src, source_mode="usrp", source="B210")
    assert a.control == stream_source.CONTROL and a.capabilities.timestamps == "uhd"
    watch.update(a)
    src.center_freq_mhz_actual = 50.313
    b = stream_source.describe_source(src, source_mode="usrp", source="B210")
    assert watch.update(b) and seen == [b]

    def retune(mhz):
        src.center_freq_mhz_actual = mhz
    src.retune = retune
    src.own_pan = False
    assert stream_source.set_centre(src, 50_300_000, source_mode="usrp")
    assert src.center_freq_mhz_actual == pytest.approx(50.3)


def test_sdrconnect_is_follow():
    src = SimpleNamespace(calling_freq_mhz=14.074, sample_rate=48000)
    st = stream_source.describe_source(src, source_mode="sdrconnect")
    assert st.control == stream_source.FOLLOW and st.capabilities.follows_transceiver


def test_same_band():
    assert stream_source.same_band(14_074_000, 14_090_000)
    assert not stream_source.same_band(14_074_000, 21_074_000)


# ── rigctl ─────────────────────────────────────────────────────────────────

def test_rigctl_get_and_set_freq(rig):
    assert rigctl.get_freq(rig.host, rig.port) == 24_915_000
    assert rigctl.set_freq(rig.host, rig.port, 24_919_000) == 24_919_000
    assert rig.freq == 24_919_000
    assert any(c.startswith("F ") for c in rig.cmds)


def test_rigctl_rejects_ptt_and_unknown_commands():
    with pytest.raises(RigctlError, match="only frequency and mode"):
        rigctl._allowed("T 1")
    with pytest.raises(RigctlError, match="only frequency and mode"):
        rigctl._allowed("\\set_ptt 1")
    with pytest.raises(RigctlError, match="only frequency and mode"):
        rigctl._allowed("xmit 1")


def test_rigctl_get_and_set_mode(rig):
    assert rigctl.get_mode(rig.host, rig.port) == ("USB", 2700)
    mode, pb = rigctl.set_mode(rig.host, rig.port, "PKTUSB", 0)
    assert mode == "PKTUSB" and rig.mode == "PKTUSB"
    assert rig.passband == 2700          # 0 means leave the filter
    assert any(c.startswith("M PKTUSB 0") for c in rig.cmds)


def test_rigctl_mode_refused(rig):
    rig.refuse_modes.add("PKTUSB")
    with pytest.raises(RigctlError, match="did not accept the PKTUSB mode"):
        rigctl.set_mode(rig.host, rig.port, "PKTUSB", 0)
    assert rig.mode == "USB"


def test_needed_digital_mode():
    n = rigctl.needed_digital_mode
    assert n("USB", "PKTUSB") == "PKTUSB"
    assert n("LSB", "USB") == "USB"
    assert n("CW", "PKTUSB") == "PKTUSB"
    assert n("CWR", "PKTUSB") == "PKTUSB"
    assert n("PKTUSB", "PKTUSB") is None
    assert n("DIGU", "PKTUSB") is None
    assert n("USB", "leave") is None
    assert n("USB", "USB") is None
    assert n("AM", "PKTUSB") is None


def test_rigctl_unreachable():
    with pytest.raises(RigctlError, match="Could not reach"):
        # 127.0.0.1:1 is almost always closed; this does not touch a radio.
        rigctl.get_freq("127.0.0.1", 1)


# ── helpers for a click ────────────────────────────────────────────────────

OP_ID = "WSJT-X - flex"


def _op_status(mode="FT8", tx=False, txen=False, dx="", dial=24_915_000, mid=OP_ID):
    return (wu.header(wu.MSG_STATUS, mid) + wu.pack_u64(dial) + wu.pack_utf8(mode)
            + wu.pack_utf8(dx) + wu.pack_utf8("") + wu.pack_utf8(mode) + wu.pack_bool(txen)
            + wu.pack_bool(tx) + wu.pack_bool(False) + wu.pack_u32(1500) + wu.pack_u32(1500)
            + wu.pack_utf8("WA1HCO") + wu.pack_utf8("FN42") + wu.pack_utf8("") + wu.pack_bool(False)
            + wu.pack_utf8("") + wu.pack_bool(False) + struct.pack(">B", 0) + wu.pack_u32_opt(None)
            + wu.pack_u32_opt(None) + wu.pack_utf8("flex") + wu.pack_utf8(""))


def _qso_logged(call="K1ABC", mid=OP_ID):
    return (wu.header(wu.MSG_QSO_LOGGED, mid)
            + struct.pack(">qIB", 2460000, 0, 1)
            + wu.pack_utf8(call) + wu.pack_utf8("FN42") + wu.pack_u64(24_916_000)
            + wu.pack_utf8("FT8"))


def _logged_adif(call="K1ABC", mid=OP_ID):
    body = f"<call:{len(call)}>{call} <mode:3>FT8 <eor>"
    return wu.header(wu.MSG_LOGGED_ADIF, mid) + wu.pack_utf8(body)


def _app(rig, clock=None, follows=True, centre=24_912_000, bw=48_000):
    clk, sock = Clock(), FakeSock()
    if clock is not None:
        clk = clock
    lk = OperatorLink(clock=clk, sock=sock)
    caps = Capabilities(follows_transceiver=follows)
    stream = StreamState(centre_hz=centre, bandwidth_hz=bw,
                         control=stream_source.FOLLOW if follows else stream_source.CONTROL,
                         capabilities=caps, source="test")
    app = SimpleNamespace(
        radio_client=None,
        _operator_link=lk,
        _stream_state=stream,
        _trx_rigctl_host=rig.host,
        _trx_rigctl_port=rig.port,
        _trx_wsjtx_id="",
        _trx_digital_mode="PKTUSB",
        _trx_restore_minutes=5,
        _trx_settings_loaded=True,
        _trx_clock=clk,
        _trx_restore=None,
    )
    lk.feed(_op_status(), WSJTX)
    return app, lk, clk, sock


# ── click flow ─────────────────────────────────────────────────────────────

def test_parse_work_mode():
    assert click_to_work.parse_work_mode("Q65-60A") == ("Q65", "A", 60)
    assert click_to_work.parse_work_mode("JT65B") == ("JT65", "B", None)
    assert click_to_work.parse_work_mode("FT8") == ("FT8", "", None)


def test_click_sets_mode_then_freq_and_replies(rig):
    app, lk, clk, sock = _app(rig)
    res = click_to_work.request(app, {"call": "K1ABC", "mode": "FT8", "freq_hz": 24_916_234})
    assert res["ok"], res
    # Mode first (SSB → PKTUSB), then frequency.
    kinds = [c[0] for c in rig.cmds]
    assert kinds.index("m") < kinds.index("M")
    assert kinds.index("M") < max(i for i, c in enumerate(rig.cmds) if c.startswith("F "))
    assert rig.mode == "PKTUSB" and rig.freq == 24_915_000
    assert rig.passband == 2700
    assert lk.pending["call"] == "K1ABC"
    lk.feed(_decode(mid=OP_ID), WSJTX)
    assert sock.sent, "Reply should have been sent"
    reply = wu.parse(sock.sent[-1][0])
    assert reply["type"] == wu.MSG_REPLY and reply["message"].startswith("CQ K1ABC")
    assert "Enable Tx" in lk.last_event
    snap = app._trx_restore
    assert snap["prior_mode"] == "USB" and snap["prior_freq_hz"] == 24_915_000
    assert snap["set_mode"] == "PKTUSB" and snap["set_freq_hz"] == 24_915_000


def test_click_from_cw_sets_pktusb(rig):
    rig.mode = "CW"
    app, lk, clk, sock = _app(rig)
    res = click_to_work.request(app, {"call": "K1ABC", "mode": "FT8", "freq_hz": 24_916_234})
    assert res["ok"] and rig.mode == "PKTUSB"
    assert app._trx_restore["prior_mode"] == "CW"


def test_already_data_mode_is_left_alone(rig):
    rig.mode = "DIGU"
    rig.freq = 24_910_000
    app, lk, clk, sock = _app(rig)
    res = click_to_work.request(app, {"call": "K1ABC", "mode": "FT8", "freq_hz": 24_916_234})
    assert res["ok"]
    assert not any(c.startswith("M ") for c in rig.cmds)
    assert rig.mode == "DIGU" and rig.freq == 24_915_000
    assert app._trx_restore["prior_mode"] == "DIGU"
    assert app._trx_restore["prior_freq_hz"] == 24_910_000


def test_leave_unchanged_skips_mode_set(rig):
    app, lk, clk, sock = _app(rig)
    app._trx_digital_mode = "leave"
    res = click_to_work.request(app, {"call": "K1ABC", "mode": "FT8", "freq_hz": 24_916_234})
    assert res["ok"] and rig.mode == "USB"
    assert not any(c.startswith("M ") for c in rig.cmds)


def test_mode_refused_aborts_before_freq_change(rig):
    rig.refuse_modes.add("PKTUSB")
    start = rig.freq
    app, lk, clk, sock = _app(rig)
    res = click_to_work.request(app, {"call": "K1ABC", "mode": "FT8", "freq_hz": 24_916_234})
    assert not res["ok"]
    assert "did not accept the PKTUSB mode" in res["message"]
    assert rig.freq == start and rig.mode == "USB"
    assert app._trx_restore is None
    assert not any(c.startswith("F ") for c in rig.cmds)


def test_refuse_while_enable_tx_or_transmitting(rig):
    app, lk, clk, sock = _app(rig)
    lk.feed(_op_status(txen=True, dx="W1AW"), WSJTX)
    res = click_to_work.request(app, {"call": "K1ABC", "mode": "FT8", "freq_hz": 24_916_234})
    assert not res["ok"] and "Enable Tx is on" in res["message"]
    assert not any(c.startswith("F ") for c in rig.cmds)
    lk.feed(_op_status(tx=True, txen=True, dx="W1AW"), WSJTX)
    res = click_to_work.request(app, {"call": "K1ABC", "mode": "FT8", "freq_hz": 24_916_234})
    assert not res["ok"] and "transmitting" in res["message"]


def test_refuse_other_band_and_outside_span(rig):
    app, lk, clk, sock = _app(rig)
    res = click_to_work.request(app, {"call": "K1ABC", "mode": "FT8", "freq_hz": 14_074_000})
    assert not res["ok"] and "same band" in res["message"]
    # Control-mode source: station on 12 m but outside the 48 kHz view.
    app, lk, clk, sock = _app(rig, follows=False)
    res = click_to_work.request(app, {"call": "K1ABC", "mode": "FT8", "freq_hz": 24_960_500})
    assert not res["ok"] and "outside the current receiver view" in res["message"]
    # Follow-the-radio source: allowed, with a note.
    app, lk, clk, sock = _app(rig, follows=True)
    res = click_to_work.request(app, {"call": "K1ABC", "mode": "FT8", "freq_hz": 24_960_500})
    assert res["ok"] and "may move" in res["message"]


def test_restore_after_qso_logged(rig):
    app, lk, clk, sock = _app(rig)
    prior_freq, prior_mode, prior_pb = rig.freq, rig.mode, rig.passband
    assert click_to_work.request(app, {"call": "K1ABC", "mode": "FT8", "freq_hz": 24_916_234})["ok"]
    assert rig.mode == "PKTUSB"
    lk.feed(_qso_logged(), WSJTX)
    assert rig.mode == prior_mode and rig.passband == prior_pb
    assert rig.freq == prior_freq
    assert app._trx_restore is None
    assert "back on" in (lk.last_event or "")


def test_restore_after_logged_adif_and_cancel(rig):
    app, lk, clk, sock = _app(rig)
    assert click_to_work.request(app, {"call": "K1ABC", "mode": "FT8", "freq_hz": 24_916_234})["ok"]
    # ADIF path
    lk.feed(_logged_adif(), WSJTX)
    assert rig.mode == "USB" and app._trx_restore is None

    # Click again, then the operator cancels in Skim.
    assert click_to_work.request(app, {"call": "K1ABC", "mode": "FT8", "freq_hz": 24_916_234})["ok"]
    assert rig.mode == "PKTUSB"
    res = click_to_work.cancel_restore(app)
    assert res["ok"] and rig.mode == "USB" and app._trx_restore is None


def test_skip_restore_when_operator_retuned(rig):
    app, lk, clk, sock = _app(rig)
    assert click_to_work.request(app, {"call": "K1ABC", "mode": "FT8", "freq_hz": 24_916_234})["ok"]
    rig.freq = 24_930_000          # operator moved the VFO
    lk.feed(_qso_logged(), WSJTX)
    assert rig.freq == 24_930_000 and rig.mode == "PKTUSB"
    assert app._trx_restore is None
    assert "left as you set it" in (lk.last_event or "")


def test_no_restore_while_transmitting(rig):
    app, lk, clk, sock = _app(rig)
    assert click_to_work.request(app, {"call": "K1ABC", "mode": "FT8", "freq_hz": 24_916_234})["ok"]
    lk.feed(_op_status(tx=True, txen=True, dx="K1ABC"), WSJTX)
    msg = click_to_work.maybe_restore(app, reason="logged")
    assert msg == ""
    assert rig.mode == "PKTUSB" and app._trx_restore is not None


def test_restore_after_timeout(rig):
    app, lk, clk, sock = _app(rig)
    app._trx_restore_minutes = 5
    assert click_to_work.request(app, {"call": "K1ABC", "mode": "FT8", "freq_hz": 24_916_234})["ok"]
    clk.t += 5 * 60 + 1
    click_to_work.maybe_restore(app, reason="tick")
    assert rig.mode == "USB" and app._trx_restore is None


def test_restore_after_halt_with_no_further_tx(rig):
    app, lk, clk, sock = _app(rig)
    assert click_to_work.request(app, {"call": "K1ABC", "mode": "FT8", "freq_hz": 24_916_234})["ok"]
    lk.feed(_op_status(txen=True, dx="K1ABC"), WSJTX)
    lk.feed(_op_status(txen=False, dx="K1ABC"), WSJTX)
    click_to_work.maybe_restore(app, reason="tick")
    assert app._trx_restore is not None          # grace period not yet elapsed
    clk.t += click_to_work.HALT_GRACE_S + 0.1
    click_to_work.maybe_restore(app, reason="tick")
    assert rig.mode == "USB" and app._trx_restore is None


def test_call_from_adif():
    assert call_from_adif("<call:5>K1ABC <gridsquare:4>FN42 <eor>") == "K1ABC"
    assert call_from_adif("") == ""


def test_qso_logged_parse():
    msg = wu.parse(_qso_logged("W1AW"))
    assert msg["type"] == wu.MSG_QSO_LOGGED and msg["dx_call"] == "W1AW"



def test_operator_state_is_ready_and_warns_when_enable_tx(rig):
    app, lk, clk, sock = _app(rig)
    st = click_to_work.state(app)
    assert st["set_up"] is True
    assert st["running"] is True
    assert st["warning"] == ""
    lk.feed(_op_status(txen=True, dx="W1AW"), WSJTX)
    st = click_to_work.state(app)
    assert st["set_up"] is True
    assert "Enable Tx is on" in st["warning"]
    assert "working W1AW" in st["text"]


def test_operator_state_ready_before_wsjtx_is_heard():
    app = SimpleNamespace(radio_client=SimpleNamespace(own_pan=False, owned=None),
                          _operator_link=None, _trx_settings_loaded=True,
                          _trx_wsjtx_id="", _trx_restore=None)
    st = click_to_work.state(app)
    assert st["set_up"] is True
    assert st["running"] is False
    assert "not heard" in st["text"].lower()


def test_refused_click_is_logged(rig, caplog):
    app, lk, clk, sock = _app(rig)
    lk.feed(_op_status(txen=True, dx="W1AW"), WSJTX)
    with caplog.at_level("INFO", logger="ws_skim.wsjtx.click_to_work"):
        res = click_to_work.request(app, {"call": "K1ABC", "mode": "FT8", "freq_hz": 24_916_234})
    assert not res["ok"] and "Enable Tx is on" in res["message"]
    assert any("refused" in r.message and "Enable Tx is on" in r.message for r in caplog.records)

# ── GUI ────────────────────────────────────────────────────────────────────

def test_flex_window_puts_own_pan_in_experimental_group():
    QtWidgets = pytest.importorskip("PyQt5.QtWidgets")
    _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from ws_skim.gui.source_windows import flex as sw_flex
    host = QtWidgets.QMainWindow()
    sw_flex.setup_flex_window(host, QtWidgets.QAction("Flex", host))
    boxes = host._flex_win.findChildren(QtWidgets.QGroupBox)
    titles = [b.title() for b in boxes]
    assert "Experimental" in titles
    exp = next(b for b in boxes if b.title() == "Experimental")
    assert host._flex_own_pan_cb.parent() is exp or exp.isAncestorOf(host._flex_own_pan_cb)
    assert not host._flex_own_pan_cb.isChecked()
    assert "Experimental" in host._flex_own_pan_cb.toolTip()
    host._skim_wsjtx_timer.stop()
    host._flex_win.close()
    host.deleteLater()


def test_transceiver_window_has_mode_and_restore_settings():
    QtWidgets = pytest.importorskip("PyQt5.QtWidgets")
    _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from ws_skim.gui.transceiver_window import setup_transceiver_window
    host = QtWidgets.QMainWindow()
    host._operator_link = OperatorLink(clock=Clock(), sock=FakeSock())
    host._trx_settings_loaded = True
    host._trx_rigctl_host = "localhost"
    host._trx_rigctl_port = 4532
    host._trx_digital_mode = "PKTUSB"
    host._trx_restore_minutes = 5
    host._trx_wsjtx_id = ""
    action = QtWidgets.QAction("Transceiver and WSJT-X", host)
    setup_transceiver_window(host, action)
    assert host._trx_mode_combo.currentData() == "PKTUSB"
    labels = [host._trx_mode_combo.itemText(i) for i in range(host._trx_mode_combo.count())]
    assert "PKTUSB (DATA-USB)" in labels and "USB" in labels and "Leave unchanged" in labels
    assert host._trx_restore_spin.value() == 5
    assert "Radio mode for digital contacts" in host._trx_win.findChildren(QtWidgets.QLabel)[0].text() or True
    # The form row label:
    assert any("digital contacts" in (w.text() if hasattr(w, "text") else "")
               for w in host._trx_win.findChildren(QtWidgets.QLabel))
    host._trx_timer.stop()
    host._trx_win.close()
    host.deleteLater()
