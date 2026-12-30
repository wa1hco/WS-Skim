"""Q65 / JT65 / JT4 decodes go out the way FT8, FT4 and MSK144 decodes do."""
from __future__ import annotations

import json
import os
import queue
import time
from types import SimpleNamespace

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ws_skim.decode import average_dispatch as ad  # noqa: E402
from ws_skim.decode import average_output as ao  # noqa: E402
from ws_skim.gui.band_activity import detections as ba_detections  # noqa: E402
from ws_skim.gui.band_activity import modes as ba_modes  # noqa: E402
from ws_skim.decode import ft8_engine as fe  # noqa: E402
from ws_skim.decode.decoder_router import Candidate, RouterDecode  # noqa: E402
from ws_skim.decode.ft8_decode import Decode  # noqa: E402
from ws_skim.wsjtx.wsjtx_udp import (  # noqa: E402
    MSG_DECODE, MSG_STATUS, build_decode, parse,
)

P0 = 1_700_000_040          # 22:14:00 UTC, a minute boundary
CENTER_HZ = 144_174_000.0


def _rd(mode="Q65-60A", msg="K1ABC W9XYZ EN37", snr=-24, audio=1327, key=-4000.0,
        averaged=True, n=5, ap=0, p0=P0):
    fam = "Q65" if mode.startswith("Q65") else "JT4" if mode.startswith("JT4") else "JT65"
    return RouterDecode(mode=mode, family=fam, period_start_utc=p0, snr_db=snr,
                        dt_s=0.4, audio_hz=audio, message=msg, averaged=averaged,
                        n_avg=n, ap=ap, candidate=Candidate(mode, audio, 12.0, key))


# ── flags and the UDP message field ──────────────────────────────────────

@pytest.mark.parametrize("fam, ap, n, want", [
    ("Q65", 0, 1, "q0"), ("Q65", 3, 1, "q3"), ("Q65", 0, 5, "q05"), ("Q65", 2, 3, "q23"),
    ("JT65", 0, 5, ""), ("JT65", 2, 1, "a2"),
    ("JT4", 0, 1, ""), ("JT4", 0, 5, ""), ("JT4", 1, 1, "a1"),
])
def test_flag_text(fam, ap, n, want):
    assert ao.flag_text(fam, ap, n) == want


def test_udp_message_puts_flags_where_wsjtx_does():
    assert ao.udp_message("CQ K1ABC FN42") == "CQ K1ABC FN42"          # nothing to add
    m = ao.udp_message("K1ABC W9XYZ EN37", "q05")
    assert m[:16] == "K1ABC W9XYZ EN37" and m[38:] == "q05" and len(m) == 41
    assert m[36] == " "
    assert ao.udp_message("K1ABC W9XYZ EN37", "q3", low_confidence=True)[36] == "?"


def test_split_dial_keeps_tone0_between_1_and_2_khz():
    for rf in (144_174_000 + 1327.0, 7_076_999.0, 50_313_000.0, 144_176_001.5):
        dial, audio = ao.split_dial(rf)
        assert dial % 1000 == 0 and 1000.0 <= audio < 2000.0
        assert dial + audio == pytest.approx(rf)


# ── router decode -> SpotDecode ──────────────────────────────────────────

def test_q65_decode_fields():
    d = ao.to_decode(_rd(), CENTER_HZ)
    assert d.mode == "Q65" and d.sub_mode == "A" and d.period_s == 60.0
    rf = CENTER_HZ - 4000.0 + 1327
    assert d.rf_hz == pytest.approx(rf)
    assert d.dial_hz + d.audio_hz == pytest.approx(rf)
    assert d.averaged and d.n_avg == 5 and d.flags == "q05"
    assert (d.snr_db, d.message) == (-24, "K1ABC W9XYZ EN37")


def test_jt65_decode_fields():
    d = ao.to_decode(_rd("JT65B", "CQ DL1ABC JO31", -21, averaged=False, n=1), CENTER_HZ)
    assert d.mode == "JT65" and d.sub_mode == "B" and d.period_s == 60.0
    assert not d.averaged and d.flags == ""


def test_jt4_decode_fields():
    d = ao.to_decode(_rd("JT4F", "K1ABC W9XYZ EN37", -22, averaged=True, n=4), CENTER_HZ)
    assert d.mode == "JT4" and d.sub_mode == "F" and d.period_s == 60.0
    assert d.averaged and d.n_avg == 4 and d.flags == ""
    assert d.dial_hz + d.audio_hz == pytest.approx(CENTER_HZ - 4000.0 + 1327)
    rec = fe.decode_record(d)
    assert rec["mode"] == "JT4" and rec["sub_mode"] == "F" and rec["tr_period"] == 60
    assert rec["averaged"] is True and rec["n_avg"] == 4


def test_decode_without_a_candidate_is_dropped():
    rd = RouterDecode("Q65-60A", "Q65", P0, -20, 0.1, 1500, "CQ K1ABC FN42")
    assert ao.to_decode(rd, CENTER_HZ) is None


def test_record_matches_the_ft8_record_shape_plus_extras():
    rec = fe.decode_record(ao.to_decode(_rd(), CENTER_HZ))
    ft8 = fe.decode_record(Decode("FT8", P0, -10, 0.1, 1500.0, 7_075_500.0, 7_074_000.0,
                                  "CQ K1ABC FN42"))
    assert set(ft8) <= set(rec)
    assert rec["mode"] == "Q65" and rec["decoded"] and rec["outcome"] == "decoded"
    assert rec["sub_mode"] == "A" and rec["tr_period"] == 60
    assert rec["averaged"] is True and rec["n_avg"] == 5 and rec["udp_flags"] == "q05"
    assert rec["utc_time"] == time.strftime("%H:%M:%S", time.gmtime(P0))
    assert rec["radio_khz"] == pytest.approx((CENTER_HZ - 4000 + 1327) / 1000)
    assert "sub_mode" not in ft8                      # FT8 records are unchanged


# ── publish: queue + decodes.jsonl ───────────────────────────────────────

def test_publish_sends_queue_records_and_jsonl(tmp_path, monkeypatch):
    monkeypatch.setattr("ws_skim.decode.msk144_detection.production_output_dir", lambda: tmp_path)
    eng = SimpleNamespace(center_freq_mhz=CENTER_HZ / 1e6, _decode_queue=queue.SimpleQueue(),
                          rx_id=1)
    n = ao.publish(eng, [_rd(), _rd("JT65B", "CQ DL1ABC JO31", averaged=False, n=1)])
    assert n == 2
    recs = [eng._decode_queue.get_nowait() for _ in range(2)]
    assert [r["mode"] for r in recs] == ["Q65", "JT65"]
    lines = [json.loads(x) for x in (tmp_path / "decodes.jsonl").read_text().splitlines()]
    assert [x["mode"] for x in lines] == ["Q65", "JT65"]
    assert lines[0]["sub_mode"] == "A" and lines[0]["averaged"] is True and lines[0]["n_avg"] == 5
    assert lines[0]["message"] == "K1ABC W9XYZ EN37" and lines[0]["rx"] == 1


def test_band_map_reads_the_q65_line(tmp_path, monkeypatch):
    from ws_skim.output import spot_bus
    monkeypatch.setattr("ws_skim.decode.msk144_detection.production_output_dir", lambda: tmp_path)
    eng = SimpleNamespace(center_freq_mhz=CENTER_HZ / 1e6, _decode_queue=queue.SimpleQueue())
    ao.publish(eng, [_rd()])
    tail = spot_bus.JsonlTailer(str(tmp_path / "decodes.jsonl"),
                                lambda raw: spot_bus.normalize_map144(raw, "WA1HCO", "FN42"))
    (spot,) = tail.poll()
    assert (spot.mode, spot.tx_call, spot.tx_grid, spot.snr_db) == ("Q65", "W9XYZ", "EN37", -24)
    assert spot.freq_hz == pytest.approx(CENTER_HZ - 4000 + 1327)


# ── WSJT-X UDP, as WS Hub receives it ────────────────────────────────────

def _reporter():
    from ws_skim.output.reporting import Reporter
    rpt = Reporter()
    rpt.my_call, rpt.my_grid = "WA1HCO", "FN42"
    rpt.wsjtx_enabled = True
    rpt._sock = object()
    sent = []
    rpt._udp_send = lambda pkt: sent.append(parse(pkt))
    return rpt, sent


def test_q65_decode_on_the_wire():
    rpt, sent = _reporter()
    rpt.set_context(source="sdrmanager", center_hz=int(CENTER_HZ), bandwidth_hz=96_000)
    rpt._handle_decode(fe.decode_record(ao.to_decode(_rd(), CENTER_HZ)))
    dec = next(m for m in sent if m["type"] == MSG_DECODE)
    st = [m for m in sent if m["type"] == MSG_STATUS]
    assert dec["mode"] == ":" and dec["snr"] == -24
    assert dec["message"][:16] == "K1ABC W9XYZ EN37" and dec["message"][38:] == "q05"
    assert 1000 <= dec["delta_frequency"] < 2000
    rf = int(round(CENTER_HZ - 4000 + 1327))
    assert st[0]["dial_frequency"] + dec["delta_frequency"] == rf
    assert dec["id"] == f"SKIM-SDRMGR-2m-Q65-{(rf - dec['delta_frequency']) // 1000 % 1000}"
    assert all(s["mode"] == "Q65" and s["sub_mode"] == "A" and s["tr_period"] == 60 for s in st)


def test_jt65_decode_on_the_wire_has_no_flag_field_when_plain():
    rpt, sent = _reporter()
    rpt.set_context(source="sdrmanager", center_hz=int(CENTER_HZ), bandwidth_hz=96_000)
    rpt._handle_decode(fe.decode_record(ao.to_decode(
        _rd("JT65B", "CQ DL1ABC JO31", -21, averaged=False, n=1), CENTER_HZ)))
    dec = next(m for m in sent if m["type"] == MSG_DECODE)
    assert dec["mode"] == "#" and dec["message"] == "CQ DL1ABC JO31"
    st = next(m for m in sent if m["type"] == MSG_STATUS)
    assert st["mode"] == "JT65" and st["sub_mode"] == "B" and st["tr_period"] == 60


def test_jt4_decode_on_the_wire_uses_the_dollar_mode_char():
    rpt, sent = _reporter()
    rpt.set_context(source="sdrmanager", center_hz=int(CENTER_HZ), bandwidth_hz=96_000)
    rpt._handle_decode(fe.decode_record(ao.to_decode(
        _rd("JT4F", "K1ABC W9XYZ EN37", -22, averaged=True, n=4), CENTER_HZ)))
    dec = next(m for m in sent if m["type"] == MSG_DECODE)
    st = [m for m in sent if m["type"] == MSG_STATUS]
    assert dec["mode"] == "$" and dec["snr"] == -22
    assert dec["message"] == "K1ABC W9XYZ EN37"                  # no flag column for plain JT4
    assert 1000 <= dec["delta_frequency"] < 2000
    assert dec["id"].startswith("SKIM-SDRMGR-2m-JT4-")
    assert st and all(s["mode"] == "JT4" and s["sub_mode"] == "F" and s["tr_period"] == 60
                      for s in st)


def test_ft8_decode_on_the_wire_is_unchanged():
    pkt = build_decode({"message": "CQ K1ABC FN42", "mode": "FT8", "jt9_snr": -8,
                        "t_sec": 0.2, "utc_time": "18:00:00", "audio_hz": 1200.0,
                        "dial_khz": 7074.0, "radio_khz": 7075.2}, "WA1HCO", 7_074_000)
    m = parse(pkt)
    assert m["mode"] == "~" and m["message"] == "CQ K1ABC FN42"


def test_q65_instances_idle_after_eight_minutes():
    from ws_skim.output import reporting
    assert reporting.idle_limit_s("Q65") == 480.0 and reporting.idle_limit_s("JT65") == 480.0
    assert reporting.idle_limit_s("JT4") == 480.0
    assert reporting.idle_limit_s("FT8") == 120.0 and reporting.idle_limit_s("FT4") == 60.0


# ── Roster / decode panel and Band Activity ──────────────────────────────

def test_roster_and_decode_panel_take_the_record():
    from ws_skim.roster.model import RosterSession
    sess = RosterSession(my_call="WA1HCO", my_grid="FN42", log_path="")
    from ws_skim.roster.model import add_queue_record
    rec = fe.decode_record(ao.to_decode(_rd(), CENTER_HZ))
    row = add_queue_record(sess.decodes, rec, 144.174)
    assert row.mode == "Q65" and row.snr == -24 and row.message == "K1ABC W9XYZ EN37"
    assert row.df_hz == int(round(rec["audio_hz"]))
    assert sess.decodes.recent_count(3600, "Q65", now=P0 + 10) == 1


def test_band_activity_marks_q65_and_jt65_by_period_and_submode():
    r = fe.decode_record(ao.to_decode(_rd(), CENTER_HZ))
    det = ba_detections.detection_from_record(r)
    assert det.mode == "Q65" and det.when == P0 and det.call == "W9XYZ" and det.grid == "EN37"
    assert det.t1 - det.t0 < 60 and det.t0 >= P0
    assert (det.f_hi_mhz - det.f_lo_mhz) * 1e6 == pytest.approx(108.33, abs=0.5)  # Q65-60A
    r = fe.decode_record(ao.to_decode(_rd("Q65-30B", p0=P0 + 30), CENTER_HZ))
    det = ba_detections.detection_from_record(r)
    assert det.when == P0 + 30 and det.t1 - det.t0 < 30
    assert (det.f_hi_mhz - det.f_lo_mhz) * 1e6 == pytest.approx(433.3, abs=1)
    j = ba_detections.detection_from_record(fe.decode_record(ao.to_decode(
        _rd("JT65C", "CQ DL1ABC JO31", averaged=False, n=1), CENTER_HZ)))
    assert j.mode == "JT65" and (j.f_hi_mhz - j.f_lo_mhz) * 1e6 == pytest.approx(710.6, abs=1)
    assert {"Q65", "JT65", "JT4"} <= set(ba_modes.MODE_ORDER) and ba_modes.mode_color("Q65") != ba_modes.mode_color("FT8")
    j4 = ba_detections.detection_from_record(fe.decode_record(ao.to_decode(
        _rd("JT4F", "K1ABC W9XYZ EN37", averaged=True, n=3), CENTER_HZ)))
    assert j4.mode == "JT4" and (j4.f_hi_mhz - j4.f_lo_mhz) * 1e6 == pytest.approx(630.0, abs=1)  # four tones at 157.5 Hz


def test_band_activity_ignores_ft8_records_as_before():
    assert ba_detections.detection_from_record({"mode": "FT8", "decoded": True, "radio_khz": 7075.0}) is None


# ── The hook sends router decodes out ────────────────────────────────────

def test_hook_publishes_router_decodes(tmp_path, monkeypatch):
    from tests.test_average_dispatch import FS, _stub, _write_period
    from tests.test_sync_tone import _iq
    monkeypatch.setattr("ws_skim.decode.msk144_detection.production_output_dir", lambda: tmp_path)
    mode = "Q65-30A"
    eng = _stub(mode)
    eng.center_freq_mhz = CENTER_HZ / 1e6
    eng._decode_queue = queue.SimpleQueue()
    from tests.test_average_dispatch import P0 as T0
    seen = {}

    class FakeRouter:
        def decode_period(self, cands, src, period_start_utc):
            seen["n"] = len(cands)
            c = cands[0]
            return [RouterDecode(c.mode, "Q65", period_start_utc, -22, 0.2, int(c.audio_hz),
                                 "CQ K1ABC FN42", True, 5, 0, c)]

    eng._average_router = FakeRouter()
    x = _iq(mode, -16, 1500.0, np.random.default_rng(1), fs=FS)
    _write_period(eng, mode, x, T0)
    eng._iq_abs_sample = int((30 + ad.TAIL_S + 0.5) * FS)
    ad.maybe_dispatch_averaging(eng)
    deadline = time.monotonic() + 8
    while eng._average_busy and time.monotonic() < deadline:
        time.sleep(0.05)
    assert seen.get("n", 0) >= 1
    rec = eng._decode_queue.get(timeout=2)
    assert rec["mode"] == "Q65" and rec["message"] == "CQ K1ABC FN42" and rec["averaged"]
    assert (tmp_path / "decodes.jsonl").exists()
