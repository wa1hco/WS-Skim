"""The receiver the operator picked keeps its band; a late block of the old one must not undo it.

At 23:19 the operator went from KiwiSDR back to the Flex.  The radio thread was
still draining KiwiSDR blocks and wrote 7.0721 MHz into the main engine after
the Flex's 6 m band had been restored, so MSK144 alongside saw "no 6 m or 2 m
band" and was never restarted.
"""
from __future__ import annotations

from types import SimpleNamespace

from ws_skim.decode import msk_alongside
from ws_skim.engine import Engine
from ws_skim.sources import kiwi_rx, receiver_context as rc


def _main():
    return SimpleNamespace(calling_freq_mhz=50.313, center_freq_mhz=50.2807,
                           _msk144_alongside=True, mode="FT8",
                           period_modes=("FT8", "FT4"), sample_rate=96000)


def test_follow_receiver_writes_until_another_receiver_is_picked():
    m = _main()
    assert rc.follow_receiver(m, "kiwi", calling_freq_mhz=7.074)       # nothing picked yet
    assert m.calling_freq_mhz == 7.074
    rc.select_receiver(m, "kiwi")
    assert rc.follow_receiver(m, "kiwi", calling_freq_mhz=14.074)
    rc.select_receiver(m, "radio")
    m.calling_freq_mhz = 50.313                                         # the Flex's band restored
    assert not rc.follow_receiver(m, "kiwi", calling_freq_mhz=7.074)
    assert m.calling_freq_mhz == 50.313


def test_kiwi_primary_does_not_move_the_band_after_the_flex_is_picked():
    m = _main()
    rc.select_receiver(m, "radio")
    src = SimpleNamespace(center_freq_mhz_actual=7.0721, bandwidth_hz=12000)
    kiwi_rx._apply_primary(m, src, 0)
    assert m.calling_freq_mhz == 50.313 and m.center_freq_mhz == 50.2807
    assert msk_alongside.plan(m).active                   # still runs beside FT8/FT4


def test_kiwi_primary_still_follows_when_kiwi_is_the_receiver():
    m = _main()
    rc.select_receiver(m, "kiwi")
    src = SimpleNamespace(center_freq_mhz_actual=7.0721, bandwidth_hz=12000)
    kiwi_rx._apply_primary(m, src, 0)
    assert m.center_freq_mhz == 7.0721 and m.calling_freq_mhz != 50.313


def test_picking_a_receiver_records_it_before_the_band_moves(monkeypatch):
    from ws_skim.gui import source_select
    seen = []
    monkeypatch.setattr(source_select, "set_band_list",
                        lambda self, mode, source=None, force=False:
                        seen.append(getattr(self, "_receiver_selected", None)))
    me = SimpleNamespace(mode="FT8")
    source_select._restore_receiver_context(me, "radio")
    assert seen == ["radio"]                  # already recorded when the band moved


def test_slot_engines_say_which_slot_changed_mode_or_rate():
    tag = Engine._log_tag
    assert tag(SimpleNamespace()) == ""
    assert tag(SimpleNamespace(log_name="kiwi slot 3")) == " (kiwi slot 3)"
