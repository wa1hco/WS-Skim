# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""Glue between the roster, the transceiver and the operator's WSJT-X.

Click a station in the roster → :func:`request`:

* On the normal path, WS Skim retunes the existing transceiver through
  the hamlib NET rigctl server that WSJT-X already uses (frequency, and
  the operating mode if the radio is in SSB or CW), then asks that
  WSJT-X to select the station once it decodes it.  After the QSO is
  logged or cancelled, the earlier mode, filter and frequency are put
  back if the radio is still where WS Skim left it.
* The experimental own-pan path still tunes WS Skim's own slice and talks
  to "WSJT-X for WS Skim".

Nothing here sets transmit on any slice or keys the radio.  A click is
refused while Enable Tx is on or WSJT-X is transmitting, and refused for
a station that is not on the transceiver's current band.
"""
from __future__ import annotations

import logging
import re
import sys
import threading

from . import rigctl as _rigctl
from ..sources import stream_source as _ss
from . import wsjtx_udp as wu
from . import skim_session
from . import cat_watch
from .skim_wsjtx import load_record
from .rigctl import RigctlError

log = logging.getLogger("ws_skim.wsjtx.click_to_work")
_LINK_LOCK = threading.Lock()
_OP_LOCK = threading.Lock()

DEFAULT_RIGCTL_HOST = "localhost"
DEFAULT_RIGCTL_PORT = 4532
DEFAULT_DIGITAL_MODE = _rigctl.SETTING_PKTUSB
DEFAULT_RESTORE_MINUTES = 5
HALT_GRACE_S = 20.0
WORK_MODES = {"FT8", "FT4", "Q65", "JT65", "JT4"}

# "Q65-60A", "JT65B", "FT8"
_MODE_RE = re.compile(r"^(FT8|FT4|MSK144|JT65|JT4|Q65)(?:-(\d+))?([A-G])?$", re.I)


def parse_work_mode(mode: str) -> tuple[str, str, int | None]:
    """``(family, submode, period_s_or_None)`` from a roster mode string."""
    raw = (mode or "").strip().upper().replace(" ", "")
    m = _MODE_RE.match(raw)
    if not m:
        return raw, "", None
    family, period, sub = m.group(1).upper(), m.group(2), m.group(3)
    return family, (sub or "").upper(), int(period) if period else None


def _get_freq(host: str, port: int) -> int:
    return _rigctl.get_freq(host, port)


def _set_freq(host: str, port: int, freq_hz: int) -> int:
    return _rigctl.set_freq(host, port, freq_hz)


def _get_mode(host: str, port: int):
    return _rigctl.get_mode(host, port)


def _set_mode(host: str, port: int, mode: str, passband: int = 0):
    return _rigctl.set_mode(host, port, mode, passband)


def load_trx_settings(app) -> None:
    """Fill rigctl host/port and the preferred WSJT-X id from saved settings."""
    if getattr(app, "_trx_settings_loaded", False):
        return
    host, port, mid = DEFAULT_RIGCTL_HOST, DEFAULT_RIGCTL_PORT, ""
    digital, restore_min = DEFAULT_DIGITAL_MODE, DEFAULT_RESTORE_MINUTES
    try:
        from ..gui.visualizer import _SETTINGS
        host = str(_SETTINGS.value("trx_rigctl_host", DEFAULT_RIGCTL_HOST) or DEFAULT_RIGCTL_HOST)
        port = int(_SETTINGS.value("trx_rigctl_port", DEFAULT_RIGCTL_PORT) or DEFAULT_RIGCTL_PORT)
        mid = str(_SETTINGS.value("trx_wsjtx_id", "") or "")
        digital = str(_SETTINGS.value("trx_digital_mode", DEFAULT_DIGITAL_MODE) or DEFAULT_DIGITAL_MODE)
        restore_min = int(_SETTINGS.value("trx_restore_minutes", DEFAULT_RESTORE_MINUTES)
                          or DEFAULT_RESTORE_MINUTES)
    except Exception:
        pass
    if not getattr(app, "_trx_rigctl_host", None):
        app._trx_rigctl_host = host
    if not getattr(app, "_trx_rigctl_port", None):
        app._trx_rigctl_port = port
    if getattr(app, "_trx_wsjtx_id", None) is None:
        app._trx_wsjtx_id = mid
    if getattr(app, "_trx_digital_mode", None) is None:
        app._trx_digital_mode = digital
    if not getattr(app, "_trx_restore_minutes", None):
        app._trx_restore_minutes = restore_min
    app._trx_settings_loaded = True


def rigctl_endpoint(app) -> tuple[str, int]:
    load_trx_settings(app)
    host = str(getattr(app, "_trx_rigctl_host", "") or DEFAULT_RIGCTL_HOST).strip() or DEFAULT_RIGCTL_HOST
    try:
        port = int(getattr(app, "_trx_rigctl_port", 0) or 0)
    except (TypeError, ValueError):
        port = 0
    return host, (port if port > 0 else DEFAULT_RIGCTL_PORT)


def operator_link(app, create: bool = True):
    """UDP link to the operator's existing WSJT-X, started on first use."""
    lk = getattr(app, "_operator_link", None)
    if lk is not None or not create:
        if lk is not None and getattr(lk, "on_event", None) is None:
            lk.on_event = lambda kind, **kw: _on_operator_event(app, kind, **kw)
        return lk
    with _OP_LOCK:
        lk = getattr(app, "_operator_link", None)
        if lk is not None:
            return lk
        from .operator_link import OperatorLink
        load_trx_settings(app)
        try:
            group = getattr(app, "_trx_udp_group", None) or wu.DEFAULT_HOST
            port = int(getattr(app, "_trx_udp_port", 0) or wu.DEFAULT_PORT)
            lk = OperatorLink(group=group, port=port)
            lk.on_event = lambda kind, **kw: _on_operator_event(app, kind, **kw)
            lk.start()
        except OSError as exc:
            log.warning("Could not listen for the operator's WSJT-X: %s", exc)
            return None
        app._operator_link = lk
        return lk


def standard_dials_hz(mode: str, band: str) -> list[int]:
    """WS Skim's FT8 / FT4 dials on ``band`` (HF from the Band list, VHF table)."""
    out = list(wu.standard_dials(mode, band))
    try:
        from ..gui.bands import BANDS_BY_MODE
    except Exception:          # no Qt (tests of the pure parts)
        BANDS_BY_MODE = {}
    for _label, f_mhz, _src in BANDS_BY_MODE.get(wu.mode_name(mode), ()):
        hz = int(round(float(f_mhz) * 1e6))
        if wu.band_label(hz) == band and hz not in out:
            out.append(hz)
    return out


def plan_dial(freq_hz: int, mode: str) -> tuple[int, int]:
    """(dial Hz, audio offset Hz) for a station heard at RF ``freq_hz``:
    the standard dial that puts it 100..3500 Hz up, else a whole kHz
    about 1500 Hz below it."""
    rf = int(freq_hz)
    best = None
    for dial in standard_dials_hz(mode, wu.band_label(rf)):
        df = rf - dial
        if 100 <= df <= 3500 and (best is None or abs(df - 1500) < abs(best[1] - 1500)):
            best = (dial, df)
    if best is None:
        dial = (rf - 1500) // 1000 * 1000
        best = (dial, rf - dial)
    return int(best[0]), int(best[1])


def link(app, create: bool = True):
    """WS Skim's SkimLink, started on first use from the saved setup."""
    lk = getattr(app, "_skim_link", None)
    if lk is not None or not create:
        return lk
    with _LINK_LOCK:
        lk = getattr(app, "_skim_link", None)
        if lk is not None:
            return lk
        return _start_link(app)


def _start_link(app):
    rec = load_record()
    if not rec or not sys.platform.startswith("linux"):
        return None
    from .skim_link import SkimLink
    try:
        lk = SkimLink(group=rec.get("udp_group") or wu.DEFAULT_HOST,
                      port=int(rec.get("udp_port") or wu.DEFAULT_PORT))
        lk.on_event = lambda kind, **kw: _on_skim_event(app, kind, **kw)
        lk.start()
    except OSError as exc:
        log.warning("Could not listen for WSJT-X for WS Skim: %s", exc)
        return None
    app._skim_link = lk
    return lk


def home_mode(app) -> str:
    """The FT8/FT4 mode WSJT-X for WS Skim belongs in between contacts."""
    m = str(getattr(app, "mode", "") or "").upper()
    return m if m in ("FT8", "FT4") else "FT8"


def _on_skim_event(app, kind: str, **kw) -> None:
    """Events from WSJT-X for WS Skim: log its dial next to the slice; after a
    logged QSO put the slice (and WSJT-X's mode) back on the mode's dial."""
    if kind == "up":
        from ..sources import slice_keeper
        slice_keeper.keeper(app).on_up(app)     # one look 1.5 s from now (start-up race)
        return
    rc = getattr(app, "radio_client", None)
    owned = getattr(rc, "owned", None) if rc is not None else None
    if owned is None:
        return
    if kind == "dial":
        dial = int(kw.get("dial_hz") or 0) / 1e6
        c, hold, home = owned.target_center_mhz, owned.slice_hold_mhz, owned.home_dial_mhz
        want = hold if hold is not None else home if home is not None else c
        log.info("WSJT-X for WS Skim dial %.6f MHz (%s); WS Skim's slice should be at %s "
                 "(pan centre %s, hold %s, mode dial %s)", dial, kw.get("mode") or "?",
                 f"{want:.6f}" if want is not None else "?",
                 f"{c:.6f}" if c is not None else "?",
                 f"{hold:.6f}" if hold is not None else "none",
                 f"{home:.6f}" if home is not None else "none")
        from ..sources import slice_keeper
        # Off the UDP thread: tuning the slice talks to the radio.
        threading.Thread(target=slice_keeper.keeper(app).on_dial,
                         args=(app, int(kw.get("dial_hz") or 0), kw.get("mode") or ""),
                         daemon=True, name="ws-skim-slice-keeper").start()
    elif kind == "logged":
        log.info("QSO with %s logged in WSJT-X for WS Skim; slice goes back to the mode's dial",
                 kw.get("call") or "?")
        rc.hold_slice(None)
        lk = getattr(app, "_skim_link", None)
        if lk is not None:
            lk.set_mode(home_mode(app))


def follow_slice(app, *, cmdlines=None):
    """Move WSJT-X for WS Skim's settings to the letter of WS Skim's own slice.

    The radio gives a new slice the lowest free letter: B while the operator's
    A exists, A when the radio has no slices (after a Flex restart).  Returns
    the :class:`skim_wsjtx.FollowResult`, or None when WS Skim has no own pan
    or no slice letter yet.  A note for the operator goes to the session.
    """
    from . import skim_wsjtx as sw
    rc = getattr(app, "radio_client", None)
    if rc is None or not getattr(rc, "own_pan", False) or getattr(rc, "owned", None) is None:
        return None
    letter = getattr(rc, "own_slice_letter", None)
    if not letter:
        return None
    rec = load_record()

    def _store(new_rec: dict) -> None:
        sw.save_record_dict(new_rec)
        if rec is not None:
            # Callers holding this record (tests hand in a shared dict) see the
            # new letter too.
            rec.clear()
            rec.update(new_rec)

    res = sw.follow_slice_letter(letter, cmdlines=cmdlines, rec=rec, save_record=_store)
    sess = skim_session.get(app)
    if res.changed or not res.ok:
        if res.note:
            sess.note = res.note
    elif res.ok and sess.note and sess.note == getattr(app, "_follow_problem", ""):
        sess.note = ""                # an earlier "cannot move" note no longer applies
    app._follow_problem = sess.note if not res.ok else ""
    return res


def apply_dax_audio(app) -> None:
    """Put the DAX audio channel of WS Skim's slice letter on WS Skim's slice."""
    rc = getattr(app, "radio_client", None)
    if rc is None or not hasattr(rc, "set_dax_audio"):
        return
    rec = load_record()
    if not rec:
        return
    letter = getattr(rc, "own_slice_letter", None)
    if letter and rec.get("letter") and str(letter).upper() != str(rec.get("letter")).upper():
        res = follow_slice(app)
        if res is None or not res.ok:
            # Not moved to this letter (helpers missing, or WSJT-X for WS Skim
            # running): the saved channel belongs to the other letter's nDAX.
            return
        rec = load_record()
        if not rec:
            return
    rc.set_dax_audio(rec.get("dax_channel"), rec.get("letter"))



def digital_mode_setting(app) -> str:
    load_trx_settings(app)
    want = str(getattr(app, "_trx_digital_mode", "") or DEFAULT_DIGITAL_MODE)
    if want not in (_rigctl.SETTING_PKTUSB, _rigctl.SETTING_USB, _rigctl.SETTING_LEAVE):
        return DEFAULT_DIGITAL_MODE
    return want


def restore_minutes(app) -> int:
    load_trx_settings(app)
    try:
        n = int(getattr(app, "_trx_restore_minutes", 0) or 0)
    except (TypeError, ValueError):
        n = 0
    return n if n > 0 else DEFAULT_RESTORE_MINUTES


def _clock(app):
    fn = getattr(app, "_trx_clock", None)
    return fn() if callable(fn) else __import__("time").monotonic()


def _still_at_set(host: str, port: int, snap: dict) -> bool:
    """True if the radio is still at the frequency (and mode) WS Skim set."""
    try:
        freq = _get_freq(host, port)
    except RigctlError:
        return False
    if abs(int(freq) - int(snap["set_freq_hz"])) > 50:
        return False
    set_mode = snap.get("set_mode") or ""
    if not set_mode:
        return True
    try:
        mode, _pb = _get_mode(host, port)
    except RigctlError:
        return False
    return mode == set_mode


def _on_operator_event(app, kind: str, **kw) -> None:
    snap = getattr(app, "_trx_restore", None)
    if not snap:
        return
    if kind == "logged":
        call = str(kw.get("call") or "").upper()
        if call and call != snap.get("call"):
            return
        maybe_restore(app, reason="logged")
        return
    if kind == "halt":
        snap["halt_at"] = _clock(app)
        return
    if kind != "status":
        return
    st = kw.get("status") or {}
    prev = kw.get("previous") or {}
    if st.get("transmitting"):
        snap["last_tx_at"] = _clock(app)
        snap["halt_at"] = None
    if prev.get("tx_enabled") and not st.get("tx_enabled") and not st.get("transmitting"):
        snap["halt_at"] = _clock(app)


def maybe_restore(app, reason: str = "tick") -> str:
    """Put the radio back if a snapshot is waiting and it is safe to do so.

    Returns a short message, or an empty string if nothing happened.
    """
    snap = getattr(app, "_trx_restore", None)
    if not snap:
        return ""
    lk = operator_link(app, create=False)
    inst = lk.instance(snap.get("app_id") or "") if lk is not None else None
    if inst is not None and inst.status.get("transmitting"):
        return ""
    now = _clock(app)
    due = reason in ("logged", "cancel")
    if not due and snap.get("halt_at") and (now - float(snap["halt_at"])) >= HALT_GRACE_S:
        due = True
        reason = "halt"
    last = float(snap.get("last_tx_at") or snap.get("created_at") or now)
    if not due and (now - last) >= restore_minutes(app) * 60:
        due = True
        reason = "timeout"
    if not due:
        return ""
    host, port = snap["host"], snap["port"]
    if not _still_at_set(host, port, snap):
        app._trx_restore = None
        msg = "The radio was left as you set it; it had been moved since the click."
        if lk is not None:
            lk.last_event = msg
        return msg
    try:
        if snap.get("prior_mode"):
            _set_mode(host, port, snap["prior_mode"], int(snap.get("prior_passband") or 0))
        _set_freq(host, port, int(snap["prior_freq_hz"]))
    except RigctlError as exc:
        return exc.message
    app._trx_restore = None
    msg = "The radio is back on its earlier frequency and mode."
    if lk is not None:
        lk.last_event = msg
    log.info("Restored radio after %s", reason)
    return msg


def cancel_restore(app) -> dict:
    """Operator asked to return the radio now."""
    if not getattr(app, "_trx_restore", None):
        return {"ok": False, "message": "There is no earlier radio setting to put back."}
    msg = maybe_restore(app, reason="cancel")
    ok = bool(msg) and "back on" in msg
    return {"ok": ok, "message": msg or "The radio could not be returned yet (it may be transmitting)."}


def _remember_prior(app, host, port, call, mid, set_freq_hz, set_mode, prior_freq, prior_mode, prior_pb):
    old = getattr(app, "_trx_restore", None)
    if old and _still_at_set(host, port, old):
        # Keep the original SSB/CW state through a second click.
        old["set_freq_hz"] = int(set_freq_hz)
        old["set_mode"] = set_mode or old.get("set_mode") or ""
        old["call"] = call
        old["app_id"] = mid
        old["last_tx_at"] = None
        old["halt_at"] = None
        return
    app._trx_restore = {
        "host": host, "port": port,
        "prior_freq_hz": int(prior_freq),
        "prior_mode": prior_mode or "",
        "prior_passband": int(prior_pb or 0),
        "set_freq_hz": int(set_freq_hz),
        "set_mode": set_mode or (prior_mode or ""),
        "call": call, "app_id": mid,
        "created_at": _clock(app),
        "last_tx_at": None, "halt_at": None,
    }



def _result(call: str, ok: bool, message: str, **extra) -> dict:
    """Return a roster reply and write every outcome to the log."""
    who = call or "?"
    if ok:
        log.info("Click-to-work %s: %s", who, extra.get("detail") or message)
    else:
        log.info("Click-to-work %s refused: %s", who, message)
    return {"ok": ok, "message": message}


def request(app, body: dict) -> dict:
    """Roster click.  Returns ``{"ok": bool, "message": str}``.

    Every call is logged on arrival, and every outcome (done, refused or
    failed) is logged once with its reason, so the log always says what a
    click did.
    """
    call = str(body.get("call") or "").strip().upper() if isinstance(body, dict) else ""
    try:
        if not isinstance(body, dict):
            return _result(call, False, "That row has no call or frequency.")
        log.info("Click-to-work %s: click received (%s, %s Hz)",
                 call or "?", body.get("mode") or "?", body.get("freq_hz") or "?")
        return _request(app, body, call)
    except Exception:
        log.exception("Click-to-work %s failed", call or "?")
        return {"ok": False,
                "message": ("WS Skim hit an unexpected problem with that click. "
                            "Nothing was changed on the radio. The details are in WS Skim's log.")}


def _request(app, body: dict, call: str) -> dict:
    mode_raw = str(body.get("mode") or "")
    family, submode, period = parse_work_mode(mode_raw)
    try:
        freq_hz = int(body.get("freq_hz") or 0)
    except (TypeError, ValueError):
        freq_hz = 0
    if not call or not freq_hz:
        return _result(call, False, "That row has no call or frequency.")
    rc = getattr(app, "radio_client", None)
    owned = getattr(rc, "owned", None) if rc is not None else None
    grid = "" if body.get("grid_assumed") else str(body.get("grid") or "")
    if not grid:
        grid = _known_grid(app, call)
    if owned is not None and getattr(rc, "own_pan", False):
        return _request_own_pan(app, call, family, freq_hz, grid)
    return _request_operator(app, call, family, submode, period, freq_hz, grid)


def _known_grid(app, call: str) -> str:
    """A grid for ``call`` when the clicked row has none (the station never sent
    its own, as when a DX operator only answers callers): an earlier roster row
    or decode, or the log.  Empty when nothing has it; no grid is ever guessed."""
    sess = getattr(app, "_roster_session", None)
    finder = getattr(sess, "known_grid", None)
    if finder is None:
        return ""
    try:
        grid, where = finder(call)
    except Exception:
        log.debug("known_grid failed for %s", call, exc_info=True)
        return ""
    if grid:
        log.info("Click-to-work %s: the row has no grid; using %s from %s", call, grid, where)
    return grid


def _request_own_pan(app, call: str, mode: str, freq_hz: int, grid: str = "") -> dict:
    """Experimental path: tune WS Skim's own slice and talk to WSJT-X for WS Skim."""
    if mode not in ("FT8", "FT4"):
        return _result(call, False, f"Click-to-work is for FT8 and FT4 ({call} is {mode or '?'}).")
    rc = app.radio_client
    owned = rc.owned
    rec = load_record()
    if not rec:
        return _result(call, False, "Press Set up WSJT-X in View → Flex Radio first.")
    letter = rc.own_slice_letter
    if letter and rec.get("letter") and letter != rec.get("letter"):
        res = follow_slice(app)
        if res is None or not res.ok:
            return _result(call, False, (res.note if res is not None and res.note else
                                         f"WS Skim's slice is now {letter} but WSJT-X for WS Skim "
                                         f"is set up for {rec.get('letter')}."))
        rec = load_record() or rec
    lk = link(app)
    if lk is None:
        return _result(call, False, "WS Skim could not listen for WSJT-X for WS Skim.")
    dial, df = plan_dial(freq_hz, mode)
    centre = owned.target_center_mhz
    if centre is not None and abs(dial / 1e6 - centre) * 1000.0 > owned.HOLD_MAX_OFFSET_KHZ:
        return _result(call, False, f"{call} is outside WS Skim's panadapter.")
    busy = lk.busy_reason()
    if busy:
        return _result(call, False, busy)
    sess = skim_session.get(app)
    started = sess.for_contact(lk, enabled=autostart_enabled(app))
    if started and started != "started":
        return _result(call, False, started)
    rc.hold_slice(dial / 1e6)
    if started == "started" or not lk.alive:
        msg = lk.queue(call, mode, df, grid)
        return _result(call, True, msg,
                       detail=f"{mode}: started WSJT-X for WS Skim, slice → {dial / 1e6:.6f} MHz")
    msg = lk.work(call, mode, df, grid)
    if msg.startswith(("WSJT-X for WS Skim is not running", "WSJT-X for WS Skim is transmitting",
                       "Enable Tx", "No call")):
        return _result(call, False, msg)
    note = sess.show()
    if note:
        msg = f"{msg}  {note}"
    return _result(call, True, msg,
                   detail=f"{mode}: slice → {dial / 1e6:.6f} MHz, offset {df} Hz. {msg}")


def _request_operator(app, call: str, family: str, submode: str,
                      period: int | None, freq_hz: int, grid: str = "") -> dict:
    """Normal path: retune the existing radio and hand the station to its WSJT-X."""
    if family not in WORK_MODES:
        return _result(call, False,
                       f"Click-to-work is for FT8, FT4, Q65, JT65 and JT4 ({call} is {family or '?'}).")
    load_trx_settings(app)
    lk = operator_link(app)
    if lk is None:
        return _result(call, False,
                       "WS Skim could not listen for your WSJT-X. "
                       "Open View → Transceiver and WSJT-X.")
    band = wu.band_label(freq_hz)
    mid = lk.pick(band, getattr(app, "_trx_wsjtx_id", "") or "")
    if mid is None:
        return _result(call, False,
                       "WS Skim could not hear your WSJT-X. "
                       "Open View → Transceiver and WSJT-X and check that WSJT-X is running.")
    inst = lk.instance(mid)
    if inst is None:
        return _result(call, False,
                       "WS Skim could not hear your WSJT-X. "
                       "Open View → Transceiver and WSJT-X and check that WSJT-X is running.")
    busy = lk.busy_reason(inst)
    if busy:
        return _result(call, False, busy)
    trx_hz = inst.status.get("dial_frequency")
    if trx_hz and not _ss.same_band(freq_hz, int(trx_hz)):
        return _result(call, False,
                       (f"That station is on {wu.band_label(freq_hz)}; your radio is on "
                        f"{wu.band_label(int(trx_hz))}. Click-to-work stays on the same band."))
    stream = _ss.describe(app)
    note = ""
    if stream is not None and not stream.capabilities.separate_from_transceiver:
        band_hz = int(trx_hz) if trx_hz else freq_hz
        if not stream.covers_band(band_hz):
            return _result(call, False,
                           "The receiver is not on that band, so WS Skim cannot hand this station to WSJT-X.")
        if not stream.covers_hz(freq_hz) and not stream.capabilities.follows_transceiver:
            return _result(call, False, "That station is outside the current receiver view.")
        if not stream.covers_hz(freq_hz) and stream.capabilities.follows_transceiver:
            note = " The receiver view may move with the radio."
    host, port = rigctl_endpoint(app)
    try:
        now = _get_freq(host, port)
    except RigctlError as exc:
        return _result(call, False, exc.message)
    if trx_hz and not _ss.same_band(now, int(trx_hz)):
        return _result(call, False,
                       "The frequency control is not on the same band as WSJT-X. "
                       "Check the host and port in View → Transceiver and WSJT-X.")
    if not _ss.same_band(now, freq_hz):
        return _result(call, False,
                       (f"That station is on {wu.band_label(freq_hz)}; the radio is on "
                        f"{wu.band_label(now)}. Click-to-work stays on the same band."))
    try:
        cur_mode, cur_pb = _get_mode(host, port)
    except RigctlError as exc:
        return _result(call, False, exc.message)
    # Re-check busy immediately before touching the VFO.
    busy = lk.busy_reason(inst)
    if busy:
        return _result(call, False, busy)
    dial, df = plan_dial(freq_hz, family)
    want_mode = _rigctl.needed_digital_mode(cur_mode, digital_mode_setting(app))
    applied_mode = cur_mode
    try:
        if want_mode:
            applied_mode, _pb = _set_mode(host, port, want_mode, 0)
            applied_mode = applied_mode or want_mode
        _set_freq(host, port, dial)
    except RigctlError as exc:
        return _result(call, False, exc.message)
    if want_mode or dial != now:
        _remember_prior(app, host, port, call, mid, dial,
                        applied_mode if want_mode else cur_mode,
                        now, cur_mode, cur_pb)
    msg = lk.work(mid, call, family, df, submode=submode or None, tr_period=period,
                  grid=grid or None)
    fail = msg.startswith(("Enable Tx", "WSJT-X is transmitting", "WS Skim could not hear", "No call"))
    if note:
        msg = msg + note
    detail = f"radio → {dial / 1e6:.6f} MHz, offset {df} Hz. {msg}"
    return _result(call, not fail, msg, detail=detail)


def autostart_enabled(app) -> bool:
    """View → Flex Radio: "Start WSJT-X for WS Skim with WS Skim" (default on)."""
    return bool(getattr(app, "_skim_autostart", True))


def _ready(app) -> bool:
    """WS Skim's own pan and slice are up, and WSJT-X for WS Skim's settings
    point at that slice's letter (moved there if the letter changed)."""
    rc = getattr(app, "radio_client", None)
    if rc is None or not getattr(rc, "own_pan", False) or getattr(rc, "owned", None) is None:
        return False
    rec = load_record()
    letter = getattr(rc, "own_slice_letter", None)
    if not (rec and letter):
        return False
    if letter == rec.get("letter"):
        return True
    res = follow_slice(app)
    return bool(res is not None and res.ok)


def session_tick(app) -> None:
    """Keep the operator WSJT-X link listening; start WSJT-X for WS Skim when ready."""
    rc = getattr(app, "radio_client", None)
    own = bool(rc is not None and getattr(rc, "own_pan", False) and getattr(rc, "owned", None) is not None)
    if not own:
        operator_link(app)
        lk = getattr(app, "_operator_link", None)
        if lk is not None:
            lk.tick()
        maybe_restore(app, reason="tick")
        return
    if not sys.platform.startswith("linux") or load_record() is None:
        return
    lk = link(app)
    skim_session.get(app).tick(ready=_ready(app), enabled=autostart_enabled(app), link=lk)
    cat_watch.poke(app)      # restart WSJT-X for WS Skim if its CAT went stale


def close_session(app) -> bool:
    """Own panadapter turned off or WS Skim stopping: close WSJT-X for WS Skim."""
    lk = getattr(app, "_skim_link", None)
    sess = getattr(app, "_skim_session", None)
    if sess is None and lk is None:
        return False
    return (sess or skim_session.get(app)).close(lk)


def _own_pan_active(app) -> bool:
    rc = getattr(app, "radio_client", None)
    return bool(rc is not None and getattr(rc, "own_pan", False) and getattr(rc, "owned", None) is not None)


def state(app) -> dict:
    """What the roster page and Flex / Transceiver windows show."""
    if _own_pan_active(app):
        return _state_own_pan(app)
    return _state_operator(app)


def _state_own_pan(app) -> dict:
    rc = getattr(app, "radio_client", None)
    lk = link(app, create=load_record() is not None)
    st = lk.state() if lk is not None else {"running": False}
    tx_ours = bool(rc is not None and getattr(rc, "tx_on_own_slice", False))
    letter = getattr(rc, "own_slice_letter", None) if rc is not None else None
    warn = ""
    pending = bool(rc is not None and getattr(rc, "tx_handback_pending", False))
    note = str(getattr(rc, "tx_handback_note", "") or "") if rc is not None else ""
    if note:
        warn = note
    elif tx_ours and not st.get("transmitting") and not pending:
        warn = (f"Transmit is on WS Skim's slice {letter or ''}.  Click TX on your own "
                "slice before you talk or send CW.")
    return {
        "set_up": load_record() is not None,
        "text": lk.status_text() if lk is not None else "WSJT-X for WS Skim: not set up",
        "event": (getattr(getattr(app, "_skim_session", None), "note", "") or st.get("event", "")),
        "running": bool(st.get("running")),
        "transmitting": bool(st.get("transmitting")),
        "tx_on_skim_slice": tx_ours,
        "handback_pending": pending,
        "warning": warn,
    }


def _state_operator(app) -> dict:
    lk = operator_link(app, create=False)
    band = ""
    stream = _ss.describe(app)
    if stream is not None:
        band = wu.band_label(stream.centre_hz)
    text = lk.status_text(band, getattr(app, "_trx_wsjtx_id", "") or "") if lk is not None else "WSJT-X: not heard yet"
    heard = bool(lk is not None and lk.heard())
    mid = lk.pick(band, getattr(app, "_trx_wsjtx_id", "") or "") if lk is not None else None
    inst = lk.instance(mid) if lk is not None and mid else None
    tx = bool(inst is not None and inst.status.get("transmitting"))
    snap = getattr(app, "_trx_restore", None)
    ev = (lk.last_event if lk is not None else "")
    warn = lk.busy_reason(inst) if inst is not None else ""
    return {
        # Click-to-work is available on this path even before a WSJT-X
        # status arrives; a click then explains why it cannot proceed.
        "set_up": True,
        "text": text,
        "event": ev,
        "running": heard,
        "transmitting": tx,
        "tx_on_skim_slice": False,
        "handback_pending": False,
        "warning": warn,
        "can_restore": bool(snap),
    }


def stop(app) -> None:
    """WS Skim is stopping: close WSJT-X for WS Skim, stop listening."""
    try:
        close_session(app)
    except Exception as exc:
        log.warning("Could not close WSJT-X for WS Skim: %s", exc)
    lk = getattr(app, "_skim_link", None)
    if lk is not None:
        lk.stop()
        app._skim_link = None
    olk = getattr(app, "_operator_link", None)
    if olk is not None:
        olk.stop()
        app._operator_link = None
