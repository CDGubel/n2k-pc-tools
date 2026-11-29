"""Bench set-up shared by the scripts: which adapter does what, and frame helpers."""

from __future__ import annotations

import datetime as dt

import can

BITRATE = 250_000

# Manufacturer code in the ISO NAME of every node this project simulates.
# Not 999 (the nmea2000 default): canboat decodes 999 as "Signal K". canboat
# has no manufacturer for 2046, and ttlappalainen/NMEA2000 (the firmware's
# future stack) uses 2046 in its examples. Never use a real manufacturer's
# code. The STM32 node will use the same value.
MANUFACTURER_CODE = 2046

# Unique number (21 bits) in the PC test node's NAME. Set here, not left to
# N2KDevice, so the NAME is the same on every PC and after the saved file in
# %USERPROFILE%\.nmea2000 is deleted: the node checker finds this node with
# --unique 1. (N2KDevice would otherwise pick a random one and, since
# nmea2000 2026.11.4, remember it.) The STM32 node must use a different one.
NODE_UNIQUE_NUMBER = 1

# The node checker (scripts/n2k_check_node.py) claims an address of its own
# with this unique number. The STM32 node uses 2; the loopback self-test's
# simulated peer uses 3.
TESTER_UNIQUE_NUMBER = 10
TESTER_PREFERRED_ADDRESS = 90

# Adapters, by PEAK device ID (set in PCAN-View), so plug-in order does not
# matter. The channel names are only a starting point: with device_id given,
# python-can picks the adapter by ID.
NODE_DEVICE_ID = 255          # PCAN-USB (classic): the simulated NMEA 2000 node
NODE_CHANNEL = "PCAN_USBBUS2"
SNIFFER_DEVICE_ID = 0         # PCAN-USB FD, in classic mode: the sniffer
SNIFFER_CHANNEL = "PCAN_USBBUS1"


def yd_raw_line(msg: can.Message, direction: str = "R") -> str:
    """One CAN frame as a Yacht Devices RAW line: ``hh:mm:ss.ddd R 09F11264 01 02 ...``."""
    t = dt.datetime.fromtimestamp(msg.timestamp) if msg.timestamp else dt.datetime.now()
    data = " ".join(f"{b:02X}" for b in msg.data)
    return f"{t:%H:%M:%S}.{t.microsecond // 1000:03d} {direction} {msg.arbitration_id:08X} {data}"


def split_id(can_id: int) -> tuple[int, int, int, int]:
    """Split a 29-bit NMEA 2000 ID into (priority, PGN, source, destination).

    PDU1 (PF < 240): the PS byte is the destination and is not part of the PGN.
    PDU2 (PF >= 240): the PS byte is part of the PGN; the destination is 255.
    """
    priority = (can_id >> 26) & 0x7
    source = can_id & 0xFF
    dp_pf_ps = (can_id >> 8) & 0x3FFFF
    pf = (dp_pf_ps >> 8) & 0xFF
    if pf < 240:
        return priority, dp_pf_ps & 0x3FF00, source, dp_pf_ps & 0xFF
    return priority, dp_pf_ps, source, 255
