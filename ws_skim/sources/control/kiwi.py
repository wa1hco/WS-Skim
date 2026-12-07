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
"""KiwiSDR receiver: the slot plan, connect, start, stop, AGC and slot reconciling.
"""

from .. import rates
import logging
import time
import json
import threading


logger = logging.getLogger(__name__)


def _load_kiwi_plan(self):
    """Load the saved KiwiSDR slot plan, creating one if needed."""
    from ...gui.visualizer import _SETTINGS as _S
    from ..kiwi_source import DEFAULT_HOST, DEFAULT_PORT
    from ..kiwi_slots import KiwiSlotPlan

    existing = getattr(self, "_kiwi_plan", None) if self is not None else None
    if existing is not None:
        return existing
    raw = _S.value("kiwi_slot_plan", "") or ""
    data = {}
    if raw:
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            data = {}
    if not isinstance(data, dict):
        data = {}
    plan = KiwiSlotPlan.from_dict(data)
    host = str(_S.value("kiwi_host", plan.host) or plan.host).strip() or DEFAULT_HOST
    try:
        port = int(_S.value("kiwi_port", plan.port))
    except (TypeError, ValueError):
        port = DEFAULT_PORT
    plan.host = host
    plan.port = port
    plan.password = str(_S.value("kiwi_password", "") or "")
    plan.tlimit_password = str(_S.value("kiwi_tlimit_password", "") or "")
    if self is not None:
        self._kiwi_plan = plan
    return plan


def _save_kiwi_plan(self, plan) -> None:
    from ...gui.visualizer import _SETTINGS as _S
    if self is not None:
        self._kiwi_plan = plan
    _S.setValue("kiwi_slot_plan", json.dumps(plan.to_dict()))
    _S.setValue("kiwi_host", plan.host)
    _S.setValue("kiwi_port", int(plan.port))
    _S.setValue("kiwi_password", plan.password)
    _S.setValue("kiwi_tlimit_password", plan.tlimit_password)


def _kiwi_sources(self) -> dict:
    srcs = getattr(self, "_kiwi_sources", None)
    if srcs is None:
        srcs = {}
        self._kiwi_sources = srcs
    return srcs


def _refresh_kiwi_occupancy(plan, timeout: float = 1.5) -> None:
    """Read /status and /users (both read-only; neither takes a channel)."""
    from ..kiwi_slots import fetch_kiwi_status, fetch_kiwi_users
    info = fetch_kiwi_status(plan.host, plan.port, timeout=timeout)
    if info:
        plan.apply_status(info)
    users = fetch_kiwi_users(plan.host, plan.port, timeout=timeout)
    if users is not None:
        plan.apply_users(users)


def _refresh_kiwi_users_max(self, plan) -> None:
    """Read users_max, users and the per-channel list.  Does not occupy a slot."""
    _refresh_kiwi_occupancy(plan, timeout=1.5)
    _save_kiwi_plan(self, plan)


def _kiwi_poll_if_due(self, interval: float = 5.0) -> None:
    """Refresh how many users the Kiwi has, off the GUI thread, every few seconds."""
    import threading
    now = time.time()
    if getattr(self, "_kiwi_poll_busy", False):
        return
    if now - float(getattr(self, "_kiwi_poll_t", 0.0)) < interval:
        return
    plan = _load_kiwi_plan(self)
    self._kiwi_poll_t = now
    self._kiwi_poll_busy = True
    host, port = plan.host, plan.port

    def work():
        try:
            if plan.host == host and plan.port == port:
                _refresh_kiwi_occupancy(plan, timeout=2.0)
        except Exception:
            logger.debug("kiwi status poll failed", exc_info=True)
        finally:
            self._kiwi_poll_busy = False

    threading.Thread(target=work, name="kiwi-status", daemon=True).start()


#: Serialises Kiwi slot start/stop/retune between the radio and GUI threads.
_KIWI_LOCK = threading.RLock()


def _connect_kiwi_client(self):
    """Load the slot plan (called from on_select_source_kiwi)."""
    plan = _load_kiwi_plan(self)
    _refresh_kiwi_users_max(self, plan)
    _reconcile_kiwi_slots(self)


def _start_kiwi_source(self) -> bool:
    _load_kiwi_plan(self)
    _reconcile_kiwi_slots(self)
    srcs = _kiwi_sources(self)
    self._kiwi_started = bool(srcs)
    primary = _primary_kiwi_source(self)
    self.kiwi_client = primary
    return primary is not None or not _load_kiwi_plan(self).enabled_indices()


def _primary_kiwi_source(self):
    plan = _load_kiwi_plan(self)
    idx = plan.primary_index()
    if idx is None:
        return None
    return _kiwi_sources(self).get(idx)


def _refresh_kiwi_slot_status(self) -> None:
    plan = getattr(self, "_kiwi_plan", None)
    if plan is None:
        return
    srcs = _kiwi_sources(self)
    for i, slot in enumerate(plan.slots):
        src = srcs.get(i)
        if not slot.enabled or i >= plan.users_max:
            if slot.status != "error" or not slot.message:
                plan.mark_off(i)
            continue
        if src is None:
            if slot.status not in ("error", "connecting"):
                plan.mark_off(i)
            continue
        err = getattr(src, "last_error", "") or ""
        status = getattr(src, "status", "")
        if "in use" in err.lower() or "too_busy" in err.lower():
            plan.mark_too_busy(i)
        elif "did not answer" in err.lower():
            plan.mark_no_answer(i, err)
        elif status == "error" or err:
            plan.mark_error(i, err)
        elif status == "ready":
            plan.mark_receiving(i)
        elif status in ("connecting", "idle"):
            plan.mark_connecting(i)


def _apply_kiwi_agc(self) -> None:
    """Send the plan's AGC and fixed gain to every running slot, live."""
    plan = getattr(self, "_kiwi_plan", None)
    if plan is None:
        return
    for src in _kiwi_sources(self).values():
        if src is None:
            continue
        try:
            src.set_agc(plan.agc, plan.man_gain)
        except Exception:
            logger.debug("%s: ignored error", "_apply_kiwi_agc", exc_info=True)


def _reconcile_kiwi_slots(self) -> None:
    """Start, stop or retune Kiwi slots to match the window plan.

    The radio thread calls this every loop and the Kiwi window calls it from
    the GUI thread when a row changes; one at a time, or both create the same
    slot's decoder and the pair split its samples between them."""
    with _KIWI_LOCK:
        _reconcile_kiwi_slots_locked(self)


def _reconcile_kiwi_slots_locked(self) -> None:
    from ..kiwi_source import KiwiSDRSource, IDENT_USER
    plan = _load_kiwi_plan(self)
    srcs = _kiwi_sources(self)
    running = {}
    for i, src in list(srcs.items()):
        if src is None:
            srcs.pop(i, None)
            continue
        thread = getattr(src, "_thread", None)
        alive = thread is not None and thread.is_alive()
        status = getattr(src, "status", "")
        if status == "error" or not alive:
            err = getattr(src, "last_error", "") or ""
            if "in use" in err.lower() or "too_busy" in err.lower():
                plan.mark_too_busy(i)
            elif "did not answer" in err.lower():
                plan.mark_no_answer(i, err)
            elif err:
                plan.mark_error(i, err)
            try:
                src.stop()
            except Exception:
                logger.debug("%s: ignored error", "_reconcile_kiwi_slots", exc_info=True)
            srcs.pop(i, None)
            continue
        running[i] = float(getattr(src, "center_freq_mhz", 0.0) or 0.0)
    for action in plan.reconcile(running):
        if action.op == "stop":
            src = srcs.pop(action.index, None)
            if src is not None:
                try:
                    src.stop()
                except Exception:
                    logger.debug("%s: ignored error", "_reconcile_kiwi_slots", exc_info=True)
            plan.mark_off(action.index)
        elif action.op == "retune":
            src = srcs.get(action.index)
            if src is not None:
                try:
                    src.retune(action.freq_mhz)
                    plan.mark_connecting(action.index)
                except Exception as exc:
                    plan.mark_error(action.index, str(exc))
        elif action.op == "start":
            # After a refusal, wait for the operator to change the row.
            if plan.slots[action.index].status == "error":
                continue
            plan.mark_connecting(action.index)
            try:
                src = KiwiSDRSource(
                    center_freq_mhz=action.freq_mhz,
                    host=plan.host, port=plan.port,
                    target_rate=rates.BASE_RATE,
                    password=plan.password,
                    tlimit_password=plan.tlimit_password,
                    ident="%s-%d" % (IDENT_USER, action.index + 1),
                    agc=plan.agc, man_gain=plan.man_gain,
                )
                src.start()
                srcs[action.index] = src
            except Exception as exc:
                plan.mark_error(action.index, str(exc))
                srcs.pop(action.index, None)
    self.kiwi_client = _primary_kiwi_source(self)
    self._kiwi_started = bool(srcs)
    _refresh_kiwi_slot_status(self)
    from .. import kiwi_rx
    kiwi_rx.reconcile_engines(self)


def _stop_kiwi_source(self):
    with _KIWI_LOCK:
        _stop_kiwi_source_locked(self)


def _stop_kiwi_source_locked(self):
    from .. import kiwi_rx
    kiwi_rx.stop_all(self)
    srcs = _kiwi_sources(self)
    for i, src in list(srcs.items()):
        try:
            src.stop()
        except Exception:
            logger.debug("%s: ignored error", "_stop_kiwi_source", exc_info=True)
        srcs.pop(i, None)
        plan = getattr(self, "_kiwi_plan", None)
        if plan is not None:
            plan.mark_off(i)
    self.kiwi_client = None
    self._kiwi_started = False
