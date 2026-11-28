"""Stage 2, step 2: are the two PCAN adapters on one working CAN bus?

Opens both adapters at 250 kbit/s, classic CAN, normal (acknowledging) mode.
Sends 10 frames with 29-bit IDs from the PCAN-USB to the PCAN-USB FD, then 10
the other way, and checks that each arrives unchanged. Prints each adapter's
bus status at the end.

Adapters are chosen by PEAK device ID, not channel number, so plug-in order
does not matter. Device IDs are set in PCAN-View; change them here if needed.

Run:  .venv\\Scripts\\python.exe scripts\\pcan_pair_test.py
"""

from __future__ import annotations

import time

import can
from can.interfaces.pcan.basic import (
    PCAN_ERROR_BUSHEAVY,
    PCAN_ERROR_BUSLIGHT,
    PCAN_ERROR_BUSOFF,
    PCAN_ERROR_BUSPASSIVE,
    PCAN_ERROR_OK,
)

BITRATE = 250_000
FRAMES = 10
RX_TIMEOUT_S = 1.0

ADAPTERS = {
    "PCAN-USB": 255,      # classic adapter, PEAK device ID
    "PCAN-USB FD": 0,     # FD adapter, used here in classic CAN mode
}


def status_text(bus: can.BusABC) -> str:
    code = bus.status()
    if code == PCAN_ERROR_OK:
        return "OK"
    names = [n for flag, n in (
        (PCAN_ERROR_BUSLIGHT, "error warning (bus light)"),
        (PCAN_ERROR_BUSHEAVY, "error warning (bus heavy)"),
        (PCAN_ERROR_BUSPASSIVE, "error passive"),
        (PCAN_ERROR_BUSOFF, "BUS-OFF"),
    ) if code & flag]
    return f"0x{code:X} " + (", ".join(names) if names else "(see PCAN-Basic error codes)")


def run_direction(tx_name: str, tx: can.BusABC, rx_name: str, rx: can.BusABC) -> int:
    """Send FRAMES frames from tx to rx. Returns the number received correctly."""
    ok = 0
    print(f"\n{tx_name} -> {rx_name}")
    for i in range(FRAMES):
        # A Vessel Heading-like ID (priority 2, PGN 127250); the source
        # address byte carries the frame number so every frame is different.
        frame_id = 0x09F11200 | i
        data = bytes((i + k) & 0xFF for k in range(8))
        tx.send(can.Message(arbitration_id=frame_id, is_extended_id=True, data=data),
                timeout=0.2)
        t0 = time.perf_counter()
        got = None
        while time.perf_counter() - t0 < RX_TIMEOUT_S:
            msg = rx.recv(timeout=RX_TIMEOUT_S)
            if msg is None:
                break
            if msg.is_error_frame:
                print(f"  #{i}: ERROR FRAME seen on {rx_name}: {msg}")
                continue
            got = msg
            break
        if got is None:
            print(f"  #{i}: tx {frame_id:08X} -> nothing received within {RX_TIMEOUT_S} s")
            continue
        match = (got.arbitration_id == frame_id and got.is_extended_id
                 and bytes(got.data) == data)
        ok += match
        print(f"  #{i}: tx {frame_id:08X} {data.hex(' ').upper()} -> "
              f"rx {got.arbitration_id:08X} {bytes(got.data).hex(' ').upper()} "
              f"{'OK' if match else 'MISMATCH'}")
    return ok


def main() -> None:
    buses: dict[str, can.BusABC] = {}
    try:
        for name, dev_id in ADAPTERS.items():
            buses[name] = can.Bus(interface="pcan", device_id=dev_id,
                                  bitrate=BITRATE, fd=False)
            print(f"opened {name} (device ID {dev_id}) on "
                  f"{buses[name].channel_info} at {BITRATE} bit/s")

        names = list(buses)
        for b in buses.values():          # drop anything left from before
            while b.recv(timeout=0) is not None:
                pass

        ok_ab = run_direction(names[0], buses[names[0]], names[1], buses[names[1]])
        ok_ba = run_direction(names[1], buses[names[1]], names[0], buses[names[0]])

        print()
        for name, b in buses.items():
            print(f"{name} bus status: {status_text(b)}")
        total = ok_ab + ok_ba
        print(f"\n{total}/{2 * FRAMES} frames OK -> "
              f"{'PASS' if total == 2 * FRAMES else 'FAIL'}")
    finally:
        for b in buses.values():
            b.shutdown()


if __name__ == "__main__":
    main()
