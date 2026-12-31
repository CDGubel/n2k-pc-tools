"""Bench set-up shared by the scripts: which adapter does what, and frame helpers."""

from __future__ import annotations

import datetime as dt

import can

BITRATE = 250_000

# CAN FD test (firmware build CAN_FD_TEST=ON): arbitration and data bit rates.
FD_BITRATE = 500_000
FD_DATA_BITRATE = 2_000_000

# PCAN-USB FD timing for the FD test: its CAN clock is 80 MHz, like the
# board's, so the board's own settings are used (prescaler 2 in both phases,
# 87.5 % and 75 % sample points). Not yet tried on the bench.
PCAN_FD_TIMING = {
    "f_clock": 80_000_000,
    "nom_brp": 2, "nom_tseg1": 69, "nom_tseg2": 10, "nom_sjw": 10,
    "data_brp": 2, "data_tseg1": 14, "data_tseg2": 5, "data_sjw": 5,
}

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

# Adapters. Every script takes --adapter with one of these names.
#   PCANs are picked by PEAK device ID (set in PCAN-View), so plug-in order
#   does not matter; with device_id given, the channel name is only a
#   starting point.
#   candleLight adapters (gs_usb) are picked by index, 0 = the first one
#   found; see candlelight.py for the interface "gs_usb_n2k".
#   PCANs use the interface "pcan_n2k" (pcan.py): python-can's own, without
#   PEAK's status messages showing up as frames.
ADAPTERS: dict[str, dict] = {
    "pcan": {
        "label": "PCAN-USB (device ID 255)",
        "interface": "pcan_n2k", "channel": "PCAN_USBBUS2",
        "options": {"device_id": 255, "fd": False},
    },
    "pcan-fd": {
        "label": "PCAN-USB FD (device ID 0, classic CAN)",
        "interface": "pcan_n2k", "channel": "PCAN_USBBUS1",
        "options": {"device_id": 0, "fd": False},
    },
    "weact": {
        "label": "WeAct USB to CAN V2 (candleLight, gs_usb index 0)",
        "interface": "gs_usb_n2k", "channel": 0,
        "options": {},
    },
}
# Defaults. The classic PCAN-USB is optional: the bench now runs with the
# PCAN-USB FD and the WeAct, so a node or checker and a sniffer each get one.
NODE_ADAPTER = "pcan-fd"      # default for the PC node and the checker
SNIFFER_ADAPTER = "weact"     # default for n2k_sniff.py


def require_or_exit(adapter: str) -> None:
    """Stop the script with a plain sentence if ``adapter`` isn't plugged in
    or another program has it (see adapters.py)."""
    from n2k_tools.adapters import AdapterUnavailable, require
    try:
        require(adapter)
    except AdapterUnavailable as e:
        raise SystemExit(f"--adapter {adapter}: {e}") from None


def open_bus(adapter: str, listen_only: bool = False) -> can.BusABC:
    """Open one of ADAPTERS at BITRATE, classic CAN.

    Normal mode acknowledges frames (needed on a two-node bench bus).
    listen_only never drives the bus; only the PCANs support it here.
    """
    require_or_exit(adapter)
    a = ADAPTERS[adapter]
    options = dict(a["options"])
    if a["interface"] == "pcan_n2k":
        options["state"] = can.BusState.PASSIVE if listen_only else can.BusState.ACTIVE
    elif listen_only:
        raise SystemExit(f"--listen-only is not supported on {a['label']}")
    return can.Bus(interface=a["interface"], channel=a["channel"], bitrate=BITRATE, **options)


def open_fd_bus(adapter: str) -> can.BusABC:
    """Open one of ADAPTERS for CAN FD at FD_BITRATE / FD_DATA_BITRATE.

    Only for the CAN FD test, never for NMEA 2000 (classic CAN only).
    """
    require_or_exit(adapter)
    a = ADAPTERS[adapter]
    if a["interface"] == "gs_usb_n2k":
        return can.Bus(interface=a["interface"], channel=a["channel"], fd=True,
                       bitrate=FD_BITRATE, data_bitrate=FD_DATA_BITRATE)
    if adapter == "pcan-fd":
        return can.Bus(interface=a["interface"], channel=a["channel"], device_id=a["options"]["device_id"],
                       fd=True, state=can.BusState.ACTIVE, **PCAN_FD_TIMING)
    raise SystemExit(f"{a['label']} cannot do CAN FD")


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
