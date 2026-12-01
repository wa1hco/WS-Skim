# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""KiwiSDR window model: slot enable, standard dials, persist, reconcile."""
from __future__ import annotations

from ws_skim.kiwi_slots import (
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
    restored = KiwiSlotPlan.from_dict(data)
    assert restored.host == "192.168.1.198"
    assert restored.port == 8073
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
