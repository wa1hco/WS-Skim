# Copyright (C) 2026  Jeff Millar, WA1HCO <wa1hco@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
"""Which radio this is: its serial number, not its network address.

On Dec 17, 2026 Jeff's FLEX-8600M crashed and came back on a new DHCP
address (192.168.1.83 before, 192.168.1.60 after).  WS Skim had filed its
own-panadapter record and the saved receive level per band under the
address, so after the restart it treated the radio as a different one: the
saved 6 m level (33) was not found and the slice fell back to level 10.

Records are now filed under the serial number.  The address is kept beside
it so records written by older versions (filed under the address) are still
recognised.
"""
from __future__ import annotations

import ipaddress


def is_ip_key(key) -> bool:
    """True when a record key is a network address (how older versions filed it)."""
    try:
        ipaddress.ip_address(str(key).strip())
        return True
    except ValueError:
        return False


def parse_serial(info_response: str) -> str:
    """The serial number in the radio's reply to 'info' ("" when there is none).

    SmartSDR answers with comma-separated key=value pairs, values quoted,
    e.g. model="FLEX-8600",chassis_serial="1234-5678-8600-0000",...
    """
    kv = {}
    for tok in (info_response or "").replace(",", " ").split():
        if "=" in tok:
            k, _, v = tok.partition("=")
            kv[k.strip().lower()] = v.strip().strip('"')
    for k in ("chassis_serial", "serial"):
        if kv.get(k):
            return kv[k]
    return ""


def identity(serial: str, ip: str) -> tuple:
    """(key, aliases): the key records are filed under, and older keys that
    also mean this radio.  The serial when known, else the address."""
    serial = (serial or "").strip()
    ip = (ip or "").strip()
    if serial:
        return serial, ((ip,) if ip else ())
    return ip, ()
