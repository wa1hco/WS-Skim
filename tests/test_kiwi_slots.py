# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""KiwiSDR window model: slot enable, standard dials, persist, reconcile."""
from __future__ import annotations

import os
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ws_skim.kiwi_slots import (  # noqa: E402
    CUSTOM_LABEL,
    DEFAULT_SLOT_LABELS,
    FREQ_RANGE_MESSAGE,
    MAX_SLOTS,
    TOO_BUSY_MESSAGE,
    KiwiSlotPlan,
    SlotAction,
    dial_for,
    parse_kiwi_status,
    preset_for_freq,
)


@pytest.fixture
def qapp():
    from PyQt5 import QtWidgets
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)


def test_new_plan_has_eight_disabled_standard_ft8_dials():
    plan = KiwiSlotPlan()
    assert plan.users_max == MAX_SLOTS == 8
    assert len(plan.slots) == 8
    assert plan.enabled_indices() == []
    assert plan.primary_index() is None
    for i, slot in enumerate(plan.slots):
        assert slot.enabled is False
        assert slot.status == "off"
        assert slot.preset_label() == DEFAULT_SLOT_LABELS[i]
        mode, band, freq = dial_for(DEFAULT_SLOT_LABELS[i])
        assert slot.mode == mode and slot.band == band
        assert slot.freq_mhz == freq


def test_preset_fills_standard_ft8_and_ft4_dials():
    plan = KiwiSlotPlan()
    plan.set_preset(0, "40m FT8")
    assert plan.slots[0].freq_mhz == 7.074
    assert plan.slots[0].mode == "FT8" and plan.slots[0].band == "40m"
    plan.set_preset(0, "40m FT4")
    assert plan.slots[0].freq_mhz == 7.0475
    assert plan.slots[0].mode == "FT4"
    plan.set_preset(1, "20m FT8")
    assert plan.slots[1].freq_mhz == 14.074
    # Unknown label is ignored.
    plan.set_preset(1, "not a band")
    assert plan.slots[1].freq_mhz == 14.074


def test_typed_frequency_selects_matching_preset_or_custom():
    plan = KiwiSlotPlan()
    assert plan.set_freq_mhz(0, 10.136) is True
    assert plan.slots[0].preset_label() == "30m FT8"
    assert plan.slots[0].band == "30m"
    assert plan.set_freq_mhz(0, 7.123) is True
    assert plan.slots[0].preset_label() == CUSTOM_LABEL
    assert plan.slots[0].freq_mhz == 7.123
    assert preset_for_freq(14.080) == "20m FT4"


def test_frequency_out_of_range_is_rejected_with_a_clear_message():
    plan = KiwiSlotPlan()
    plan.set_preset(0, "40m FT8")
    assert plan.set_freq_mhz(0, 50.313) is False
    assert plan.slots[0].freq_mhz == 7.074
    assert plan.slots[0].message == FREQ_RANGE_MESSAGE
    assert plan.set_freq_mhz(0, 0.0) is False
    assert plan.set_freq_mhz(0, 14.074) is True
    assert plan.slots[0].message == ""
    assert plan.slots[0].freq_mhz == 14.074


def test_users_max_hides_rows_but_keeps_saved_settings():
    plan = KiwiSlotPlan()
    plan.set_enabled(7, True)
    plan.set_preset(7, "10m FT4")
    plan.set_users_max(4)
    assert plan.users_max == 4
    assert len(plan.visible_slots()) == 4
    assert 7 not in plan.enabled_indices()
    # Hidden slot keeps its frequency so it comes back if users_max grows.
    assert plan.slots[7].freq_mhz == 28.180
    assert plan.slots[7].enabled is True
    plan.set_users_max(8)
    assert plan.enabled_indices() == [7]
    plan.set_users_max(99)
    assert plan.users_max == 8
    plan.set_users_max(0)
    assert plan.users_max == 1


def test_too_busy_message_is_shown_on_the_slot():
    plan = KiwiSlotPlan()
    plan.set_enabled(2, True)
    plan.mark_too_busy(2)
    assert plan.slots[2].status == "error"
    assert plan.slots[2].message == TOO_BUSY_MESSAGE
    plan.set_enabled(2, False)
    assert plan.slots[2].status == "off"
    assert plan.slots[2].message == ""


def test_persist_round_trip_keeps_enabled_slots_and_custom_freq():
    plan = KiwiSlotPlan(host="192.168.1.198", port=8073)
    plan.set_enabled(0, True)
    plan.set_preset(0, "80m FT8")
    plan.set_enabled(3, True)
    plan.set_freq_mhz(3, 14.090)
    plan.mark_receiving(0)
    data = plan.to_dict()
    assert "password" not in data
    assert "tlimit_password" not in data
    assert data["slots"][0]["enabled"] is True
    assert "status" not in data["slots"][0]
    assert "message" not in data["slots"][0]
    assert data["agc"] is False
    assert data["man_gain"] == 50
    restored = KiwiSlotPlan.from_dict(data)
    assert restored.host == "192.168.1.198"
    assert restored.port == 8073
    assert restored.agc is False
    assert restored.man_gain == 50
    assert restored.slots[0].enabled is True
    assert restored.slots[0].freq_mhz == 3.573
    assert restored.slots[0].status == "off"  # live status is not saved
    assert restored.slots[3].enabled is True
    assert restored.slots[3].freq_mhz == 14.090
    assert restored.slots[3].preset_label() == CUSTOM_LABEL
    # Defaults fill missing rows.
    empty = KiwiSlotPlan.from_dict({"slots": [{"enabled": True, "freq_mhz": 7.074}]})
    assert len(empty.slots) == 8
    assert empty.slots[0].enabled is True
    assert empty.slots[1].enabled is False


def test_reconcile_starts_stops_and_retunes_to_match_the_plan():
    plan = KiwiSlotPlan()
    plan.set_enabled(0, True)
    plan.set_preset(0, "40m FT8")
    plan.set_enabled(1, True)
    plan.set_preset(1, "20m FT8")
    actions = plan.reconcile({})
    assert actions == [
        SlotAction("start", 0, 7.074),
        SlotAction("start", 1, 14.074),
    ]
    running = {0: 7.074, 1: 14.074, 5: 21.074}
    plan.set_freq_mhz(1, 10.136)  # retune slot 1 to 30 m
    plan.set_enabled(0, False)    # stop slot 0
    actions = plan.reconcile(running)
    ops = {(a.op, a.index, a.freq_mhz) for a in actions}
    assert ("stop", 0, 7.074) in ops
    assert ("retune", 1, 10.136) in ops
    assert ("stop", 5, 21.074) in ops  # not enabled, and also past? 5 not enabled
    assert not any(a.op == "start" for a in actions)
    # Hidden but previously running slots are stopped when users_max shrinks.
    plan.set_enabled(1, True)
    plan.set_users_max(1)
    actions = plan.reconcile({1: 10.136})
    assert actions == [SlotAction("stop", 1, 10.136)]


def test_parse_kiwi_status_reads_users_max_and_rx_mode():
    body = (
        "status=private\nusers=1\nusers_max=8\n"
        "mode=rx8.wf3\noffline=no\n"
    )
    info = parse_kiwi_status(body)
    assert info["users_max"] == 8
    assert info["users"] == 1
    assert info["mode"] == "rx8.wf3"
    # Fall back to the rxN prefix when users_max is missing.
    assert parse_kiwi_status("mode=rx4.wf4")["users_max"] == 4
    assert parse_kiwi_status("users=2/8\nmode=rx8.wf3")["users"] == 2


# ── Centred slots ────────────────────────────────────────────────────────────

def test_centred_slots_put_ft8_and_ft4_subbands_in_the_middle():
    from ws_skim.kiwi_slots import CENTRED_DIALS, PICKER_DIALS, STANDARD_DIALS
    centres = {band: freq for _label, _m, band, freq in CENTRED_DIALS}
    ft8 = {b: f for _l, m, b, f in STANDARD_DIALS if m == "FT8"}
    ft4 = {b: f for _l, m, b, f in STANDARD_DIALS if m == "FT4"}
    assert [c[0] for c in CENTRED_DIALS][:3] == ["160m centred", "80m centred", "60m centred"]
    assert PICKER_DIALS[:len(CENTRED_DIALS)] == CENTRED_DIALS
    # Where FT8 and FT4 fit in 12 kHz, both sub-bands (dial +0.2…+3 kHz) are
    # inside the slot with room to spare; the others centre on FT8 alone.
    for band in ("80m", "30m", "20m", "17m", "12m"):
        lo = min(ft8[band], ft4[band]) + 0.0002
        hi = max(ft8[band], ft4[band]) + 0.0030
        assert lo > centres[band] - 0.006 and hi < centres[band] + 0.006, band
        assert abs(centres[band] - (lo + hi) / 2) < 0.00006, band
    for band in ("40m", "15m", "10m"):
        assert abs(centres[band] - (ft8[band] + 0.0016)) < 0.00006, band
    assert centres["20m"] == 14.0786
    assert centres["30m"] == 10.1396
    assert centres["40m"] == 7.0756


def test_dial_near_keeps_the_decoder_on_the_standard_dial():
    from ws_skim.kiwi_slots import dial_near
    assert dial_near(14.0786) == 14.074       # centred slot → FT8 dial
    assert dial_near(7.0756) == 7.074
    assert dial_near(14.080) == 14.080        # exactly the FT4 dial stays
    assert dial_near(14.074) == 14.074
    assert dial_near(7.2) == 7.2              # nowhere near a dial: its own


def test_old_saved_plain_ft8_dials_become_centred_once():
    old = {"host": "kiwisdr.local", "port": 8073, "users_max": 8, "slots": [
        {"enabled": True, "mode": "FT8", "band": "40m", "freq_mhz": 7.074},
        {"enabled": True, "mode": "FT8", "band": "20m", "freq_mhz": 14.074},
        {"enabled": True, "mode": "FT4", "band": "20m", "freq_mhz": 14.080},
        {"enabled": True, "mode": "FT8", "band": "40m", "freq_mhz": 7.123},
    ]}
    plan = KiwiSlotPlan.from_dict(old)
    assert plan.slots[0].freq_mhz == 7.0756
    assert plan.slots[0].preset_label() == "40m centred"
    assert plan.slots[1].freq_mhz == 14.0786
    assert plan.slots[2].freq_mhz == 14.080          # FT4 dial: operator's choice
    assert plan.slots[3].freq_mhz == 7.123           # custom: untouched
    again = KiwiSlotPlan.from_dict(plan.to_dict())    # saved as the new layout
    assert again.to_dict()["layout"] == 2
    assert again.slots[0].freq_mhz == 7.0756
    # A deliberately chosen plain FT8 dial is kept once the plan is saved.
    plan.set_preset(0, "40m FT8")
    assert KiwiSlotPlan.from_dict(plan.to_dict()).slots[0].freq_mhz == 7.074


def test_new_plan_defaults_are_the_centred_bands():
    plan = KiwiSlotPlan()
    assert [s.preset_label() for s in plan.slots] == list(DEFAULT_SLOT_LABELS)
    assert plan.slots[3].freq_mhz == 14.0786


# ── Channels the Kiwi really has free ────────────────────────────────────────

def test_slots_you_can_enable_are_limited_to_the_free_channels():
    plan = KiwiSlotPlan(users_max=8)
    plan.set_users(5)                    # three tabs and programs of other people
    assert plan.others() == 5 and plan.capacity() == 3 and plan.free_slots() == 3
    assert plan.set_enabled(0, True) and plan.set_enabled(1, True) and plan.set_enabled(2, True)
    assert plan.free_slots() == 0
    assert plan.set_enabled(3, False) is True        # turning off is always allowed
    assert plan.set_enabled(3, True) is False
    assert plan.slots[3].enabled is False
    assert "Kiwi full (5 of 8 in use)" in plan.slots[3].message
    assert "no free channel" in plan.slots[3].message
    # Others leave: the same request now works.
    plan.set_users(4)
    assert plan.set_enabled(3, True) is True
    assert plan.slots[3].message == ""


def test_our_own_connections_do_not_count_against_us():
    plan = KiwiSlotPlan(users_max=8)
    for i in (0, 1, 2):
        plan.set_enabled(i, True)
        plan.mark_receiving(i)
    plan.set_users(4)                    # our three plus one other
    assert plan.live_count() == 3 and plan.others() == 1
    assert plan.capacity() == 7 and plan.free_slots() == 4
    assert "4 in use (3 by WS Skim, 1 by others)" in plan.load_text()
    assert "4 free for WS Skim" in plan.load_text()


def test_load_is_unknown_until_the_kiwi_status_is_read():
    plan = KiwiSlotPlan(users_max=8)
    assert plan.users is None and plan.capacity() == 8
    assert plan.load_text() == "This Kiwi has 8 receive channels."
    plan.apply_status(parse_kiwi_status("users=2\nusers_max=4\nmode=rx4.wf4"))
    assert plan.users == 2 and plan.users_max == 4 and plan.capacity() == 2


def test_busy_and_silent_slots_say_the_kiwi_is_full():
    plan = KiwiSlotPlan(users_max=8)
    plan.set_enabled(1, True)
    plan.mark_too_busy(1)
    assert plan.slots[1].message == TOO_BUSY_MESSAGE          # numbers unknown
    plan.set_users(8)
    plan.mark_too_busy(1)
    assert plan.slots[1].message == "Kiwi full (8 of 8 in use)"
    plan.mark_no_answer(1, "The KiwiSDR did not answer.")
    assert plan.slots[1].message == "Kiwi full (8 of 8 in use)"
    plan.set_users(3)                    # not full: a different problem
    plan.mark_no_answer(1, "The KiwiSDR did not answer.")
    assert plan.slots[1].status == "error"
    assert plan.slots[1].message == "The KiwiSDR did not answer.  (3 of 8 in use)"
    plan.set_users(None)
    plan.mark_no_answer(1)
    assert plan.slots[1].message == "The KiwiSDR did not answer."


def test_fetch_kiwi_status_reads_a_status_page_and_survives_a_dead_host():
    import http.server
    import threading

    from ws_skim.kiwi_slots import fetch_kiwi_status

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):                                    # noqa: N802
            body = b"status=private\nusers=3\nusers_max=8\nmode=rx8.wf3\n"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        info = fetch_kiwi_status("127.0.0.1", srv.server_address[1], timeout=2.0)
        assert info["users"] == 3 and info["users_max"] == 8
    finally:
        srv.shutdown()
        srv.server_close()
    assert fetch_kiwi_status("127.0.0.1", 1, timeout=0.3) == {}


def test_agc_and_manual_gain_are_global_and_default_off():
    plan = KiwiSlotPlan()
    assert plan.agc is False
    assert plan.man_gain == 50
    plan.agc = True
    plan.man_gain = 35
    data = plan.to_dict()
    assert data["agc"] is True and data["man_gain"] == 35
    restored = KiwiSlotPlan.from_dict(data)
    assert restored.agc is True and restored.man_gain == 35
    # An older saved plan, with no AGC fields, uses the new defaults.
    old = KiwiSlotPlan.from_dict({"host": "kiwisdr.local", "slots": []})
    assert old.agc is False and old.man_gain == 50
    # Out of range gain is clamped.
    assert KiwiSlotPlan(man_gain=200).man_gain == 120
    assert KiwiSlotPlan(man_gain=-1).man_gain == 0


def test_apply_kiwi_agc_updates_every_running_slot():
    from types import SimpleNamespace
    from ws_skim import runtime

    class Src:
        def __init__(self):
            self.agc = True
            self.man_gain = 50
            self.calls = []

        def set_agc(self, enabled, man_gain):
            self.agc = enabled
            self.man_gain = man_gain
            self.calls.append((enabled, man_gain))

    plan = KiwiSlotPlan()
    plan.agc = False
    plan.man_gain = 40
    srcs = {0: Src(), 1: Src(), 2: None}
    app = SimpleNamespace(_kiwi_plan=plan, _kiwi_sources=srcs)
    runtime._apply_kiwi_agc(app)
    assert srcs[0].calls == [(False, 40)]
    assert srcs[1].calls == [(False, 40)]


def test_kiwi_window_agc_controls_apply_live_and_are_remembered(qapp, monkeypatch):
    """The AGC checkbox and gain box are off / 50 dB by default, saved, and
    applied to running slots without reconnecting."""
    from PyQt5 import QtWidgets
    from ws_skim import runtime, source_windows

    plan = KiwiSlotPlan()
    saved = []
    applied = []
    monkeypatch.setattr(runtime, "_load_kiwi_plan", lambda self: plan)
    monkeypatch.setattr(runtime, "_save_kiwi_plan",
                        lambda self, p: saved.append((p.agc, p.man_gain)))
    monkeypatch.setattr(runtime, "_apply_kiwi_agc",
                        lambda self: applied.append((self._kiwi_plan.agc, self._kiwi_plan.man_gain)))
    monkeypatch.setattr(runtime, "_reconcile_kiwi_slots", lambda self: None)
    monkeypatch.setattr(runtime, "_stop_kiwi_source", lambda self: None)
    monkeypatch.setattr(runtime, "_kiwi_poll_if_due", lambda self: None)
    monkeypatch.setattr(runtime, "_refresh_kiwi_slot_status", lambda self: None)

    class App(QtWidgets.QMainWindow):
        source_mode = "kiwi"
        _kiwi_plan = plan

    app = App()
    action = QtWidgets.QAction("KiwiSDR", app, checkable=True)
    source_windows.setup_kiwi_window(app, action)
    assert app._kiwi_agc_cb.isChecked() is False
    assert app._kiwi_gain_spin.value() == 50
    assert app._kiwi_gain_spin.isEnabled() is True
    tip = app._kiwi_agc_cb.toolTip().lower()
    assert "noise" in tip and "fixed gain" in tip and "strong" in tip
    assert "dB" in app._kiwi_gain_spin.toolTip()

    app._kiwi_gain_spin.setValue(40)
    source_windows._on_kiwi_agc(app)
    assert plan.man_gain == 40 and plan.agc is False
    assert saved[-1] == (False, 40)
    assert applied[-1] == (False, 40)
    assert app._kiwi_gain_spin.isEnabled() is True

    app._kiwi_agc_cb.setChecked(True)
    assert plan.agc is True
    assert saved[-1] == (True, 40)
    assert applied[-1] == (True, 40)
    assert app._kiwi_gain_spin.isEnabled() is False
    app._kiwi_win.close()
