"""The receiver the operator picked keeps its band; a late block of another one must not undo it."""
from __future__ import annotations

from types import SimpleNamespace

from ws_skim.engine import Engine
from ws_skim.sources import receiver_context as rc


def _main():
    return SimpleNamespace(calling_freq_mhz=50.313, center_freq_mhz=50.2807,
                           _msk144_alongside=True, mode="FT8",
                           period_modes=("FT8", "FT4"), sample_rate=96000)


def test_follow_receiver_writes_until_another_receiver_is_picked():
    m = _main()
    assert rc.follow_receiver(m, "wav", calling_freq_mhz=7.074)        # nothing picked yet
    assert m.calling_freq_mhz == 7.074
    rc.select_receiver(m, "wav")
    assert rc.follow_receiver(m, "wav", calling_freq_mhz=14.074)
    rc.select_receiver(m, "sdrmanager")
    m.calling_freq_mhz = 50.313                                         # SDR Manager's band restored
    assert not rc.follow_receiver(m, "wav", calling_freq_mhz=7.074)
    assert m.calling_freq_mhz == 50.313


def test_picking_a_receiver_records_it_before_the_band_moves(monkeypatch):
    from ws_skim.gui import source_select
    seen = []
    monkeypatch.setattr(source_select, "set_band_list",
                        lambda self, mode, source=None, force=False:
                        seen.append(getattr(self, "_receiver_selected", None)))
    me = SimpleNamespace(mode="FT8")
    source_select._restore_receiver_context(me, "sdrmanager")
    assert seen == ["sdrmanager"]             # already recorded when the band moved


def test_engine_log_tag_names_the_engine():
    tag = Engine._log_tag
    assert tag(SimpleNamespace()) == ""
    assert tag(SimpleNamespace(log_name="second engine")) == " (second engine)"


def test_legacy_saved_receivers_start_on_sdr_manager():
    from ws_skim.gui.source_select import normalize_source
    for saved in ("radio", "flex", "usrp", "airspy", "rtlsdr", "sdrangel", "sdrconnect",
                  "kiwi", "idle", "", None, "sdrmanager"):
        assert normalize_source(saved) == "sdrmanager", saved
    assert normalize_source("wav") == "wav"
