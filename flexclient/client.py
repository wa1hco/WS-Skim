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
"""High-level FlexDAXIQ client: discovery, connection, stream, and sample delivery.

This module contains ``FlexDAXIQ``, the single class a caller needs to start
receiving IQ samples from a FlexRadio.  It orchestrates the lower-level
components in ``discovery``, ``tcp_client``, ``setup``, and ``vita`` and
exposes a simple start / get_samples / stop API.

Class: FlexDAXIQ
----------------
Constructor parameters
    radio_ip         : str | None   — Radio IP; auto-discovered via UDP broadcast
                                      if omitted.
    center_freq_mhz  : float        — Requested centre frequency in MHz.
                                      Only applied to a slice if one is assigned
                                      to the DAX IQ channel; panadapter frequency
                                      is controlled by SmartSDR.
    sample_rate      : int          — DAXIQ sample rate (24000 / 48000 / 96000 /
                                      192000 Hz).  SmartSDR must be configured to
                                      match; this client does not force the rate.
    dax_channel      : int          — DAX IQ channel number (1–8 depending on licence).
    listen_port      : int          — Local UDP port for VITA-49 stream; overridden
                                      at ``start()`` time by an auto-selected
                                      ephemeral port via ``_pick_udp_listen_port()``.
    bind_client_id   : str | None   — GUI client UUID for ``client bind
                                      client_id=<uuid>``.  Required when SmartSDR
                                      enforces client binding so that the DAXIQ
                                      stream is associated with an active GUI
                                      context and UDP packets actually flow.
    bind_client_handle : str | None — Deprecated alias for ``bind_client_id``.

start() sequence
    1. Discover or use provided radio IP; create ``FlexRadio`` object.
    2. Connect ``FlexTCPClient`` (TCP port 4992).
    3. Subscribe for client status (``sub client all`` / ``sub client``) and
       wait 0.5 s for the radio to emit ``client`` status lines.
    4. Collect GUI client UUIDs from status lines and discovery advertisements.
    5. Determine ``bind_client_id``: explicit argument → status-observed IDs →
       discovery-advertised IDs → none (log warning).
    6. Send ``client bind client_id=<uuid>`` if a UUID is available; run bound-
       context diagnostics (``slice list``) to verify the binding context.
    7. Pick an ephemeral UDP listen port via ``_pick_udp_listen_port()``.
    8. Instantiate ``DAXIQSetup`` and call ``setup(center_freq_mhz)`` to:
         - Subscribe to panadapter status and discover existing pan/slice context.
         - Assign the DAX IQ channel to a panadapter (``dax iq set``).
         - Create the DAXIQ stream (``stream create daxiq=``).
         - Optionally tune a slice to ``center_freq_mhz``.
    9. Instantiate ``VITAReceiver`` and start the UDP receive thread.

sample_queue
    A ``queue.Queue(maxsize=500)`` populated by ``VITAReceiver``.  Each entry
    is a ``VitaPacket`` with fields:
      - ``samples``        — complex64 NumPy array, I + jQ
      - ``timestamp_int``  — integer seconds (GPS or Unix epoch)
      - ``timestamp_frac`` — fractional timestamp (picoseconds)
      - ``stream_id``      — 32-bit VITA-49 stream identifier
      - ``sequence``       — 4-bit packet sequence number

get_samples(timeout)
    Convenience wrapper around ``sample_queue.get(timeout=timeout)``.
    Returns ``None`` on timeout; raises nothing.

stop()
    Stops the VITA receiver thread, sends ``stream remove`` to the radio,
    and closes the TCP connection.  Safe to call even if ``start()`` was
    never completed successfully.
"""

import queue
import threading
import time
from typing import Optional

from .common import FLEX_TCP_PORT, VITA_UDP_PORT, _pick_udp_listen_port, log
from .discovery import discover
from .models import FlexRadio, VitaPacket
from . import agc_cal
from .owned_pan import OwnedPan, RadioState
from .radio_identity import identity, parse_serial
from .setup import DAXIQSetup
from .tcp_client import FlexTCPClient
from .vita import VITAReceiver

class FlexDAXIQ:
    """
    High-level interface: discover radio, connect, start DAXIQ stream,
    deliver IQ sample blocks via a queue.
    """

    def __init__(self, radio_ip: Optional[str] = None,
                 center_freq_mhz: float = 14.0,
                 sample_rate: int = 96000,
                 dax_channel: int = 1,
                 listen_port: int = VITA_UDP_PORT,
                 bind_client_id: Optional[str] = None,
                 bind_client_handle: Optional[str] = None,
                 own_pan: bool = False,
                 owned_store_path: Optional[str] = None,
                 agc_store_path: Optional[str] = None):
        self.radio_ip        = radio_ip
        self.center_freq_mhz = center_freq_mhz
        self.sample_rate     = sample_rate
        self.dax_channel     = dax_channel
        self.listen_port     = listen_port
        self.bind_client_id  = bind_client_id or bind_client_handle
        self.sample_queue    = queue.Queue(maxsize=4000)
        self._tcp            = None
        self._dax_setup      = None
        self._vita           = None
        self.transmitting    = False   # True while interlock state is TX_ACTIVE/PTT_REQUESTED
        # Owned-panadapter mode ("WS Skim makes its own panadapter").
        self.own_pan          = bool(own_pan)
        self.owned_store_path = owned_store_path
        if agc_store_path is None and owned_store_path:
            import os
            agc_store_path = os.path.join(os.path.dirname(os.fspath(owned_store_path)),
                                          "flex_agc_levels.json")
        self.agc_store_path   = agc_store_path   # last good receive level per band
        self.owned            = None    # OwnedPan once created
        self._owned_state     = None    # RadioState fed from status lines
        self._owned_req_lock  = threading.Lock()
        self._owned_want_center = None  # latest requested centre (MHz)
        self._owned_want_rate   = None  # latest requested DAX IQ rate
        self._owned_want_hold   = None  # ("hold", MHz or None) for WSJT-X for WS Skim
        self._owned_want_dax    = None  # DAX audio channel for our slice
        self._owned_want_home   = None  # the mode's dial our slice sits on (MHz)
        self._owned_wake      = threading.Event()
        self._owned_stop      = threading.Event()
        self._owned_thread    = None
        self.owned_error      = None    # last owned-pan problem, for the UI
        # Receive level of WS Skim's own slice for WSJT-X (agc_cal.py).  The factory
        # is ``factory(slice_letter) -> tap or None``; a tap has
        # ``read(seconds) -> np.ndarray | None`` (12 kHz mono, fresh audio)
        # and ``close()``.  None: the fallback (AGC off, level 20) is used.
        self.agc_audio_tap_factory = None
        self.agc_status       = ""      # plain-language progress / result
        self.agc_result       = None    # last agc_cal.CalResult
        self._agc_gen         = 0
        self._agc_wake        = threading.Event()
        self._agc_thread      = None
        self._agc_retry_due   = None    # when to look for live audio again (monotonic s)
        self._agc_retry_count = 0
        self._agc_clock       = time.monotonic
        # Which radio, and the GUI client WS Skim bound to (radio_identity.py).
        self.radio_key        = ""
        self.radio_aliases    = ()
        self.gui_client_id    = None
        self.gui_client_handle = None

    def _log_bound_context_diagnostics(self):
        """Log bound-context diagnostics via supported list commands."""

        try:
            slice_list_resp = self._tcp.send_command("slice list")
            log.info(f"slice list response payload: {slice_list_resp!r}")
            visible_slice_labels = []
            for raw_line in slice_list_resp.splitlines():
                line = raw_line.strip()
                if line:
                    first_token = line.split()[0]
                    try:
                        slice_num = int(first_token)
                    except ValueError:
                        continue

                    if 0 <= slice_num < 26:
                        visible_slice_labels.append(chr(ord('A') + slice_num))
                    else:
                        visible_slice_labels.append(str(slice_num))

            if visible_slice_labels:
                log.info(f"Visible slices: {', '.join(visible_slice_labels)}")
        except RuntimeError as e:
            log.warning(f"slice list failed: {e}")

    def _request_client_status(self):
        """Ask radio to publish client status lines so GUI client UUIDs can be discovered."""
        list_lines, parsed_count = self._tcp.refresh_client_list()
        if list_lines > 0:
            log.info(f"Client list lines={list_lines}, parsed_gui_client_ids={parsed_count}")
        for cmd in ("sub client all", "sub client"):
            try:
                self._tcp.send_command(cmd)
                log.debug(f"Subscribed for client status with command: {cmd}")
                return
            except RuntimeError:
                continue
        log.debug("Client status subscription command not accepted by radio")

    # ── which radio, and the GUI client to bind to ────────────────────────
    #: Seconds to wait for the radio's GUI client (SmartSDR, or the radio's
    #: own front panel) after connecting, in own-panadapter mode.  After a
    #: radio restart the TCP port answers a minute or more before the front
    #: panel's client is back (Dec 17, 2026: 15:12:32 to 15:13:52).
    BIND_WAIT_S = 8.0

    def _identify_radio(self, radio) -> None:
        """File records under the radio's serial number (its address can change)."""
        serial = (getattr(radio, "serial", "") or "").strip()
        if not serial and self._tcp is not None:
            try:
                serial = parse_serial(self._tcp.send_command("info", timeout=3.0))
            except (RuntimeError, OSError) as e:
                log.debug(f"info: {e}")
        self.radio_key, self.radio_aliases = identity(serial, str(radio.ip))
        log.info("Connected to the Flex at %s (serial %s)", radio.ip, serial or "not reported")

    def _gui_client_info(self, radio, client_id: str) -> dict:
        for item in self._tcp.get_gui_clients():
            if item.get("client_id") == client_id:
                return item
        ids = list(getattr(radio, "gui_client_ids", []) or [])
        handles = list(getattr(radio, "gui_client_handles", []) or [])
        if client_id in ids:
            i = ids.index(client_id)
            if i < len(handles):
                return {"client_id": client_id, "handle": handles[i]}
        return {"client_id": client_id}

    def _bind_gui_client(self, radio, *, sleep=time.sleep, clock=time.monotonic):
        """Bind to the radio's GUI client before anything is created, so WS
        Skim's panadapter and slice belong to it (nCAT and nDAX find a slice
        by its GUI client).  In own-panadapter mode, waits up to BIND_WAIT_S
        for the GUI client to appear and, if it does not, raises so the
        connection is tried again later.  Returns the client id or None."""
        bind_id = self.bind_client_id
        wait_s = self.BIND_WAIT_S if (self.own_pan and not bind_id) else 0.0
        deadline = clock() + wait_s
        next_refresh = clock() + 2.0
        while not bind_id:
            ids = self._tcp.get_gui_client_ids()
            if ids:
                bind_id = ids[0]
                break
            if getattr(radio, "gui_client_ids", None):
                bind_id = radio.gui_client_ids[0]
                break
            if clock() >= deadline:
                break
            sleep(0.5)
            if clock() >= next_refresh:
                self._tcp.refresh_client_list()
                next_refresh = clock() + 2.0
        if not bind_id:
            if self.own_pan:
                raise RuntimeError(
                    "No SmartSDR or radio front-panel client is on the radio yet; WS Skim "
                    "makes its panadapter once one is there")
            log.info("No GUI client on the radio; connecting without binding")
            return None
        info = self._gui_client_info(radio, bind_id)
        try:
            self._tcp.send_command(f"client bind client_id={bind_id}")
        except RuntimeError as e:
            msg = str(e)
            # A timeout or a closed connection: retry with a fresh connection.
            if "Command timeout" in msg or "closed" in msg:
                raise RuntimeError(f"TCP connection lost during client bind: {e}") from e
            log.warning("Could not bind to the radio's GUI client %s: %s", bind_id, e)
            return None
        self.gui_client_id = bind_id
        self.gui_client_handle = info.get("handle") or None
        log.info("Bound to the radio's GUI client %s (handle %s, station %s, program %s)",
                 bind_id, self.gui_client_handle or "unknown", info.get("station") or "unknown",
                 info.get("program") or "unknown")
        self._log_bound_context_diagnostics()
        return bind_id

    @property
    def connection_lost(self) -> bool:
        """The radio closed (or broke) the TCP connection we still wanted."""
        tcp = self._tcp
        return bool(tcp is not None and getattr(tcp, "connection_lost", False))

    @property
    def pan_gone(self) -> bool:
        """WS Skim's own panadapter is confirmed gone from the radio while
        the TCP connection is still up (e.g. front-panel crash/restart)."""
        owned = self.owned
        return bool(self.own_pan and owned is not None and owned.confirmed_gone)

    def _reset_for_start(self) -> None:
        """Forget a previous run's per-connection state so start() can be
        called again after stop() (reconnect, receiver switch): the owned-pan
        worker used to see the old stop request and exit at once, so nothing
        moved the new pan's centre or rate afterwards."""
        self._owned_stop.clear()
        self._owned_wake.clear()
        self._owned_thread = None
        self.owned = None
        self._owned_state = None
        self.owned_error = None
        self.transmitting = False
        self._agc_gen += 1          # abandons a receive-level search of the old run
        self._agc_retry_due = None
        self._agc_retry_count = 0
        self.gui_client_id = None
        self.gui_client_handle = None
        while True:                 # stale IQ from the old stream
            try:
                self.sample_queue.get_nowait()
            except queue.Empty:
                break

    def start(self):
        self._reset_for_start()
        # Discover or use provided IP
        if self.radio_ip:
            radio = FlexRadio(ip=self.radio_ip, port=FLEX_TCP_PORT)
        else:
            radios = discover()
            if not radios:
                raise RuntimeError("No FlexRadio found on network")
            radio = radios[0]
            log.debug(f"Found radio: {radio.model} at {radio.ip}")

        # Connect TCP
        self._tcp = FlexTCPClient(radio)
        self._tcp.connect()
        self._identify_radio(radio)

        self._request_client_status()
        time.sleep(0.5)

        gui_clients = self._tcp.get_gui_clients()
        if gui_clients:
            log.debug("GUI clients discovered:")
            for idx, item in enumerate(gui_clients):
                log.debug(
                    "  [%d] station=%s program=%s host=%s ip=%s handle=%s client_id=%s",
                    idx,
                    item.get("station", "n/a") or "n/a",
                    item.get("program", "n/a") or "n/a",
                    item.get("host", "n/a") or "n/a",
                    item.get("ip", "n/a") or "n/a",
                    item.get("handle", "n/a") or "n/a",
                    item.get("client_id", "n/a") or "n/a",
                )
        else:
            log.debug("GUI clients discovered: none with client_id yet")

        if radio.gui_client_ids:
            log.debug(f"Discovery advertised GUI client_ids: {', '.join(radio.gui_client_ids)}")

        self._bind_gui_client(radio)

        selected_port = _pick_udp_listen_port()
        log.debug(f"Using UDP:{selected_port} for DAXIQ stream")
        self.listen_port = selected_port

        self._dax_setup = DAXIQSetup(
            self._tcp,
            self.sample_rate,
            self.dax_channel,
            self.listen_port,
        )
        if self.own_pan:
            stream_id = self._start_owned_pan(radio)
        else:
            time.sleep(0.5)  # let status burst populate existing pan/slice state
            # Setup DAXIQ
            stream_id = self._dax_setup.setup(self.center_freq_mhz)

        # Start VITA receiver
        self._vita = VITAReceiver(
            listen_port=self.listen_port,
            stream_id=stream_id,
            output_queue=self.sample_queue
        )
        self._vita.start()
        self._dax_setup._vita_ref = self._vita   # enables dynamic filter_sid updates
        log.debug("DAXIQ stream running")

        # Subscribe to interlock (TX) status so we can gate processing during TX.
        # The radio pushes interlock state changes in real-time — no polling needed.
        # Try both command forms; one will be accepted depending on firmware version.
        for _sub_cmd in ("sub tx all", "sub interlock"):
            try:
                self._tcp.send_command(_sub_cmd)
                log.debug(f"Subscribed to TX/interlock status via: {_sub_cmd}")
                break
            except RuntimeError as e:
                log.warning(f"TX subscription '{_sub_cmd}' failed: {e}")

        # Chain an interlock-aware status callback onto whatever setup.py installed.
        _prev_cb = self._tcp._status_cb
        def _interlock_cb(line: str):
            if _prev_cb:
                _prev_cb(line)
            # S<handle>|interlock state=TX_ACTIVE ...
            if '|interlock ' in line:
                state = ''
                for tok in line.split():
                    if tok.startswith('state='):
                        state = tok[6:]
                        break
                was_tx = self.transmitting
                self.transmitting = state in ('PTT_REQUESTED', 'TRANSMITTING', 'UNKEY_REQUESTED', 'TX_FAULT')
                if self.transmitting != was_tx:
                    log.debug(f"TX state → {'TX' if self.transmitting else 'RX'} ({state})")
                    if self.owned is not None:
                        self._owned_wake.set()      # hand transmit back promptly
        self._tcp._status_cb = _interlock_cb
        if self.owned is not None:
            self._owned_thread = threading.Thread(
                target=self._owned_loop, name="flex-owned-pan", daemon=True)
            self._owned_thread.start()
            try:
                self.owned.log_slice_settings("start-up")
            except Exception as e:
                log.debug(f"slice settings log: {e}")
            self.recalibrate_agc()

    # ── owned panadapter ──────────────────────────────────────────────────
    def _start_owned_pan(self, radio) -> int:
        """Create WS Skim's own pan + muted slice + DAX IQ stream; return the stream id."""
        ds = self._dax_setup
        # Keep the shared status monitor off the operator's pan/stream while
        # ours is being made (it would otherwise latch the first pan it sees).
        ds._own_stream_id = -1
        ds.pan_id = -1
        state = RadioState()
        self._owned_state = state
        prev_cb = self._tcp._status_cb
        def _feed(line: str):
            state.feed(line)
            if prev_cb:
                prev_cb(line)
        self._tcp._status_cb = _feed
        for cmd in ("sub pan all", "sub slice all", "sub dax all", "sub daxiq all", "sub radio all"):
            try:
                self._tcp.send_command(cmd, timeout=3.0)
            except RuntimeError as e:
                log.debug(f"{cmd}: {e}")
        time.sleep(1.0)   # let the status burst arrive

        owned = OwnedPan(self._tcp.send_command, state,
                         client_ip=self._tcp.get_local_ip(), udp_port=self.listen_port,
                         store_path=self.owned_store_path,
                         radio_key=self.radio_key or str(radio.ip),
                         radio_aliases=self.radio_aliases)
        owned.gui_client_handle = self.gui_client_handle
        with self._owned_req_lock:      # the slice parks on the mode's dial from the start
            owned.home_dial_mhz = self._owned_want_home
        if owned.remove_leftover():
            owned.refresh()
        owned.require_snapshot()
        with state.lock:
            others = sorted(state.pans)
            rxant = state.pans[others[0]].get("rxant") if others else None
        center = self._owned_want_center or self.center_freq_mhz
        rate = self._owned_want_rate or self.sample_rate
        try:
            pan = owned.create(center, rxant=rxant)
            ds.pan_id = pan
            ds.slice_id = owned.slice_id
            ds.pan_frequency_mhz = owned.reported_center_mhz or center
            stream_id = owned.start_stream(rate)
        except Exception:
            self.owned = owned
            self._teardown_owned()
            raise
        ds.stream_id = stream_id
        ds._own_stream_id = stream_id
        ds.dax_channel = owned.dax_channel
        self.dax_channel = owned.dax_channel
        ds.pan_bandwidth_hz = float(owned.rate or rate)
        self.sample_rate = owned.rate or rate
        self.owned = owned
        return stream_id

    def retune(self, center_mhz: float) -> None:
        """Steer the owned pan to ``center_mhz`` (no-op when following SmartSDR)."""
        with self._owned_req_lock:
            self._owned_want_center = round(float(center_mhz), 6)
        self._owned_wake.set()

    def set_home_dial(self, dial_mhz) -> None:
        """The dial of the mode being decoded (the last one used, else the
        standard one).  WS Skim's own slice, and so WSJT-X for WS Skim, sits
        there while the pan centre stays where it fits the sub-bands."""
        with self._owned_req_lock:
            self._owned_want_home = None if dial_mhz is None else round(float(dial_mhz), 6)
        self._owned_wake.set()

    @property
    def wanted_home_mhz(self):
        with self._owned_req_lock:
            return self._owned_want_home

    def set_target_rate(self, rate: int) -> None:
        """Ask for a DAX IQ rate on the owned stream (48000 / 96000)."""
        with self._owned_req_lock:
            self._owned_want_rate = int(rate)
        self._owned_wake.set()

    def hold_slice(self, freq_mhz) -> None:
        """Tune WS Skim's own slice to ``freq_mhz`` and keep it there (None:
        park it at the pan centre again).  Used by click-to-work."""
        with self._owned_req_lock:
            self._owned_want_hold = ("hold", None if freq_mhz is None else round(float(freq_mhz), 6))
        self._owned_wake.set()

    def set_dax_audio(self, channel, letter) -> None:
        """DAX audio ``channel`` for WS Skim's own slice, applied only while
        that slice has letter ``letter`` (the nDAX for that letter serves the
        channel; on another letter it could take the channel from a slice of
        the operator's)."""
        with self._owned_req_lock:
            self._owned_want_dax = (int(channel), str(letter).upper()) if channel and letter else None
        self._owned_wake.set()

    @property
    def own_slice_letter(self):
        owned = self.owned
        return owned.slice_letter if owned is not None else None

    @property
    def own_slice_held_mhz(self):
        owned = self.owned
        return owned.slice_hold_mhz if owned is not None else None

    @property
    def tx_handback_pending(self) -> bool:
        owned = self.owned
        return bool(owned is not None and owned.handback_pending())

    @property
    def tx_handback_note(self) -> str:
        owned = self.owned
        return owned.handback_note if owned is not None else ""

    @property
    def own_pan_notice(self) -> str:
        """A DAX IQ channel the radio moved off another pan while ours was made."""
        owned = self.owned
        d = getattr(owned, "displaced_dax", None) if owned is not None else None
        if not d:
            return ""
        return (f"When WS Skim made its panadapter, the radio moved DAX IQ channel "
                f"{d['channel']} off panadapter 0x{d['pan']:08X}.  WS Skim left it alone; "
                f"set it again in SmartSDR if you use it.")

    @property
    def tx_on_own_slice(self) -> bool:
        owned = self.owned
        return bool(owned is not None and owned.tx_on_our_slice)

    @property
    def wanted_rate(self) -> int:
        with self._owned_req_lock:
            return int(self._owned_want_rate or self.sample_rate)

    @property
    def wanted_center_mhz(self):
        with self._owned_req_lock:
            return self._owned_want_center

    def _owned_loop(self):
        """Worker: applies centre/rate requests and keeps the centre where we put it.

        Runs off the sample thread so a slow or missing radio reply never
        stalls decoding."""
        while not self._owned_stop.is_set():
            self._owned_wake.wait(timeout=1.0)
            self._owned_wake.clear()
            if self._owned_stop.is_set():
                break
            owned = self.owned
            if owned is None:
                break
            try:
                with self._owned_req_lock:
                    c, r = self._owned_want_center, self._owned_want_rate
                    hold, self._owned_want_hold = self._owned_want_hold, None
                    dax = self._owned_want_dax
                    home = self._owned_want_home
                # The mode's dial first (no tune yet), so a centre move parks the
                # slice straight on the new band's dial, not on the new centre.
                home_changed = home != owned.home_dial_mhz
                if home_changed:
                    owned.set_home_dial(home, tune=False)
                centre_moves = c is not None and (owned.target_center_mhz is None
                                                  or abs(c - owned.target_center_mhz) > 1e-6)
                if centre_moves:
                    prev_c = owned.target_center_mhz
                    owned.steer(c)       # parks the slice on the dial first ...
                    if prev_c is not None and abs(c - prev_c) > self.AGC_BAND_CHANGE_MHZ:
                        self.recalibrate_agc()   # ... then the receive level is set there
                elif home_changed:
                    owned.park_now("mode dial changed")   # same band, other mode
                if r is not None and r != owned.rate:
                    owned.set_rate(r)
                if dax and dax[0] != owned.dax_audio_channel and owned.slice_letter == dax[1]:
                    owned.set_dax_audio(dax[0])
                if hold is not None:
                    owned.hold_slice(hold[1])
                owned.handback_tx()
                owned.check()
                if owned.reported_center_mhz is not None:
                    self._dax_setup.pan_frequency_mhz = owned.reported_center_mhz
                if owned.rate:
                    self._dax_setup.pan_bandwidth_hz = float(owned.rate)
                if owned.confirmed_gone:
                    self.owned_error = (
                        "WS Skim's panadapter disappeared on the radio; reconnecting"
                    )
                elif owned.gone:
                    self.owned_error = (
                        "WS Skim's panadapter disappeared on the radio; checking"
                    )
                else:
                    self.owned_error = None
            except Exception as e:      # keep the worker alive
                log.warning(f"owned pan worker: {e}")

    # ── receive level of our slice: AGC off + level (agc_cal.py) ──────────
    #: A pan move bigger than this (MHz) counts as a band change.
    AGC_BAND_CHANGE_MHZ = 0.5
    #: How long to wait for our slice to get its DAX audio channel.
    AGC_WAIT_DAX_S = 30.0

    def recalibrate_agc(self) -> None:
        """(Re)start setting the receive level of WS Skim's own slice (AGC off,
        level for WSJT-X); a running search is abandoned.  Only in own-pan
        mode."""
        if self.owned is None:
            return
        self._agc_gen += 1
        self.agc_status = agc_cal.STATUS_RUNNING
        self._agc_wake.set()
        if self._agc_thread is None or not self._agc_thread.is_alive():
            self._agc_thread = threading.Thread(target=self._agc_loop, name="flex-agc-cal",
                                                daemon=True)
            self._agc_thread.start()

    @property
    def agc_notice(self) -> str:
        """Status-bar text about the receive level for WSJT-X (may be empty)."""
        return self.agc_status

    def _agc_loop(self):
        while not self._owned_stop.is_set():
            if not self._agc_wake.wait(timeout=1.0):
                try:
                    self._agc_maybe_retry()
                except Exception as e:      # keep the worker alive
                    log.debug(f"receive level re-check: {e}")
                continue
            self._agc_wake.clear()
            gen = self._agc_gen
            try:
                self._agc_run(gen)
            except agc_cal.CalibrationCancelled:
                log.info("Receive level setting of WS Skim's slice restarted or stopped")
            except Exception as e:      # keep the worker alive
                log.warning(f"Receive level setting: {e}")
                self.agc_status = ""

    def _agc_run(self, gen: int):
        owned = self.owned
        if owned is None:
            return

        def cancelled():
            return gen != self._agc_gen or self._owned_stop.is_set() or self.owned is not owned

        log.info("WS Skim slice settings before the receive level is set: %s",
                 agc_cal.describe_slice(owned.slice_settings()))
        # Start from the level the slice has now (not a fixed 20), and keep it
        # when nothing can be measured.
        cur = owned.current_agc_level()
        start = agc_cal.FALLBACK_LEVEL if cur is None else cur
        # AGC off first: nothing else is sent unless our slice is confirmed.
        if not owned.set_agc_off():
            self.agc_status = ""
            return
        # The level that measured right last time on this band goes on at once:
        # the search below takes up to a minute and steps through levels that
        # are far too loud or too quiet, which left WSJT-X for WS Skim deaf at
        # every start.  The search then only checks it.
        centre = owned.target_center_mhz or owned.reported_center_mhz
        saved = None
        key = getattr(owned, "radio_key", "")
        aliases = tuple(getattr(owned, "radio_aliases", ()) or ())
        if self.agc_store_path and centre:
            adopted = agc_cal.adopt_legacy_levels(self.agc_store_path, key, aliases)
            if adopted:
                log.info("Saved receive levels filed under the radio's old address %s now "
                         "belong to serial %s", adopted, key)
            saved = agc_cal.load_saved_level(self.agc_store_path, key, centre, aliases)
        if saved is not None:
            if saved != cur and owned.set_agc_level(saved):
                log.info("WS Skim slice receive level: using the saved level %d for %s "
                         "(slice was at %s); checking it in the background",
                         saved, agc_cal.band_key(centre), cur)
            start = saved
            self.agc_status = agc_cal.STATUS_SAVED.format(level=saved)

        # Our slice needs its DAX audio channel before there is audio to measure.
        tap = None
        factory = self.agc_audio_tap_factory
        t_end = time.monotonic() + self.AGC_WAIT_DAX_S
        while factory is not None and tap is None and time.monotonic() < t_end:
            if cancelled():
                raise agc_cal.CalibrationCancelled()
            dax = owned.slice_settings().get("dax")
            letter = owned.slice_letter
            if dax not in (None, "", "0") and letter:
                try:
                    tap = factory(letter)
                except Exception as e:
                    log.info(f"No DAX audio to measure the receive level: {e}")
                    break
                if tap is None:
                    break
            else:
                time.sleep(1.0)
        try:
            if tap is None:
                if cancelled():
                    raise agc_cal.CalibrationCancelled()
                n = start
                ok = owned.set_agc_level(n)
                self.agc_result = agc_cal.CalResult(
                    n, False, reason="no DAX audio from WS Skim's slice to measure")
                log.info("WS Skim slice receive level: %s", self.agc_result.summary() if ok
                         else "not set (slice not confirmed as ours)")
            else:
                measure = agc_cal.make_measure(tap.read, transmitting=owned.radio_transmitting,
                                               cancelled=cancelled)
                self.agc_result = agc_cal.find_level(owned.set_agc_level, measure,
                                                     start=start, fallback=start,
                                                     cancelled=cancelled)
                r = self.agc_result
                if (r is not None and r.measured and r.levels is not None
                        and self.agc_store_path and centre):
                    agc_cal.save_level(self.agc_store_path, getattr(owned, "radio_key", ""),
                                       centre, r.level, r.levels.noise_db)
        finally:
            if tap is not None:
                try:
                    tap.close()
                except Exception:
                    pass
        if not cancelled():
            log.info("WS Skim slice settings after the receive level was set: %s",
                     agc_cal.describe_slice(owned.slice_settings()))
            r = self.agc_result
            if agc_cal.is_no_audio(r):
                self._schedule_agc_retry()
            else:
                self._agc_retry_due = None
                self._agc_retry_count = 0
            if r is None:
                self.agc_status = ""
            elif r.measured:
                self.agc_status = (f"Receive level for WSJT-X set (AGC off, level {r.level}, "
                                   f"noise {r.levels.noise_db:.0f} dB)")
            else:
                self.agc_status = (f"Receive level for WSJT-X set to AGC off, level "
                                   f"{r.level} (could not measure it)")
                if self._agc_retry_due is not None:
                    self.agc_status = (f"Receive level for WSJT-X set to AGC off, level "
                                       f"{r.level} for now (could not measure it: no audio "
                                       f"from WS Skim's slice yet; measured again when it "
                                       f"arrives)")

    # ── receive level: try again once the slice's audio arrives ───────────
    #: Seconds between looks for live audio after a silent start (the last
    #: one repeats).  Each look is one short AGC_PROBE_S capture.
    AGC_RETRY_DELAYS_S = (20.0, 30.0, 60.0, 120.0, 300.0)
    AGC_PROBE_S = 2.0
    #: While the radio transmits the slice is silent; look again after this.
    AGC_RETRY_TX_S = 15.0

    def _schedule_agc_retry(self) -> None:
        delays = self.AGC_RETRY_DELAYS_S
        d = delays[min(self._agc_retry_count, len(delays) - 1)]
        if self._agc_retry_count == 0:
            log.info("No audio from WS Skim's slice yet (its DAX audio helper may still be "
                     "starting); WS Skim looks again in %.0f s and sets the receive level "
                     "when audio arrives", d)
        else:
            log.debug("still no audio from WS Skim's slice; next look in %.0f s", d)
        self._agc_retry_count += 1
        self._agc_retry_due = self._agc_clock() + d

    def _slice_has_audio(self, owned) -> bool:
        factory = self.agc_audio_tap_factory
        letter = owned.slice_letter
        dax = owned.slice_settings().get("dax")
        if factory is None or not letter or dax in (None, "", "0"):
            return False
        tap = factory(letter)
        if tap is None:
            return False
        try:
            samples = tap.read(self.AGC_PROBE_S)
        finally:
            try:
                tap.close()
            except Exception:
                pass
        return agc_cal.has_audio(samples)

    def _agc_maybe_retry(self) -> bool:
        """After a start with no audio from our slice: when the next look is
        due, take a short capture and, once it holds audio, set the receive
        level again.  Never during a transmission.  True when restarted."""
        due = self._agc_retry_due
        if due is None or self._agc_clock() < due:
            return False
        owned = self.owned
        if owned is None or self._owned_stop.is_set():
            self._agc_retry_due = None
            return False
        if owned.radio_transmitting():
            self._agc_retry_due = self._agc_clock() + self.AGC_RETRY_TX_S
            return False
        if self._slice_has_audio(owned):
            log.info("Audio is coming from WS Skim's slice now; setting the receive level "
                     "for WSJT-X again")
            self._agc_retry_due = None
            self._agc_retry_count = 0
            self.recalibrate_agc()
            return True
        self._schedule_agc_retry()
        return False

    def _teardown_owned(self):
        self._owned_stop.set()
        self._owned_wake.set()
        owned = self.owned
        if owned is not None:
            try:
                owned.teardown()
            except Exception as e:
                log.warning(f"owned pan teardown: {e}")
        if self._dax_setup is not None:
            self._dax_setup.stream_id = None   # already removed above

    def stop(self):
        if self._vita:
            self._vita.stop()
        if self.connection_lost:
            # Nothing can be sent.  Stop the worker; the owned pan's record is
            # kept, so the next start removes it if it is still on the radio
            # and verifiably ours (OwnedPan.remove_leftover).
            self._owned_stop.set()
            self._owned_wake.set()
            if self._dax_setup is not None:
                self._dax_setup.stream_id = None
        elif self.owned is not None:
            self._teardown_owned()
        elif self._dax_setup:
            self._dax_setup.teardown()
        t = self._owned_thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=2.0)
        if self._tcp:
            self._tcp.disconnect()

    def get_samples(self, timeout: float = 1.0) -> Optional[VitaPacket]:
        """Block until a packet arrives or timeout. Returns VitaPacket or None."""
        try:
            return self.sample_queue.get(timeout=timeout)
        except queue.Empty:
            return None

