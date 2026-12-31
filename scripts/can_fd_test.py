"""CAN FD test against the board's CAN_FD_TEST firmware build.

Not NMEA 2000 (which is classic CAN only): a hardware test of the board, the
Click, the cable and the PC adapter at 500 kbit/s arbitration and 2 Mbit/s
data, 64-byte frames with bit rate switching.

The board (h723zg-n2k, CMake CAN_FD_TEST=ON and CAN_TRANSCEIVER=ON):
  - sends 0x00FD0016 once a second;
  - sends every 0x00FD0032 frame back unchanged as 0x00FD0116.
Data of every test frame: bytes 0..3 a counter (little-endian), byte i
(4..63) = counter + i, modulo 256.

This script sends 0x00FD0032 frames every --period seconds, checks every
frame from the board and every echo, and ends with PASS/FAIL checks.

Run, with the board already running the FD build:
  .venv\\Scripts\\python.exe scripts\\can_fd_test.py --adapter weact --duration 20
Look at the WeAct's FD limits first, without starting CAN:
  .venv\\Scripts\\python.exe scripts\\can_fd_test.py --probe

Only on the bench: never on a bus with real equipment, and never while a
classic-only device is on the bus (it would destroy the FD frames).
"""

from __future__ import annotations

import argparse
import time

import can

from n2k_tools.bench import ADAPTERS, FD_BITRATE, FD_DATA_BITRATE, open_fd_bus
from n2k_tools.pcan import status_summary

ID_BOARD = 0x00FD0016
ID_PC = 0x00FD0032
ID_ECHO = 0x00FD0116
FD_LEN = 64


def pattern(counter: int) -> bytes:
    head = counter.to_bytes(4, "little")
    return head + bytes((counter + i) & 0xFF for i in range(4, FD_LEN))


def counter_of(data: bytes) -> int:
    return int.from_bytes(bytes(data[:4]), "little")


def is_good(msg: can.Message) -> bool:
    """64 bytes, FD with BRS, data matching the pattern of its own counter."""
    data = bytes(msg.data)
    return (msg.is_fd and msg.bitrate_switch and len(data) == FD_LEN
            and data == pattern(counter_of(data)))


def describe(msg: can.Message) -> str:
    kind = "FD" if msg.is_fd else "classic"
    brs = " BRS" if msg.bitrate_switch else ""
    esi = " ESI" if msg.error_state_indicator else ""
    return f"{msg.arbitration_id:08X} [{len(msg.data)}] {kind}{brs}{esi} #{counter_of(msg.data)}"


class Report:
    def __init__(self):
        self.passed = self.failed = 0

    def check(self, name: str, ok: bool, detail: str) -> None:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
        if ok:
            self.passed += 1
        else:
            self.failed += 1


def main() -> None:
    ap = argparse.ArgumentParser(description="CAN FD test against the board's CAN_FD_TEST build")
    ap.add_argument("--adapter", choices=sorted(ADAPTERS), default="weact",
                    help="adapter (bench.py), default weact")
    ap.add_argument("--duration", type=float, default=20.0, help="seconds to run (default 20)")
    ap.add_argument("--period", type=float, default=0.2,
                    help="seconds between PC frames (default 0.2)")
    ap.add_argument("-v", "--verbose", action="store_true", help="print every echo too")
    ap.add_argument("--probe", action="store_true",
                    help="WeAct only: print its FD limits and the timing it would get, "
                         "without starting CAN")
    args = ap.parse_args()

    if args.probe:
        if ADAPTERS[args.adapter]["interface"] != "gs_usb_n2k":
            raise SystemExit("--probe works on the WeAct (candleLight) only")
        from n2k_tools.candlelight import probe
        print(probe(ADAPTERS[args.adapter]["channel"], FD_BITRATE, FD_DATA_BITRATE))
        return

    bus = open_fd_bus(args.adapter)
    print(f"can_fd_test: {ADAPTERS[args.adapter]['label']}, "
          f"{FD_BITRATE} bit/s arbitration, {FD_DATA_BITRATE} bit/s data")
    timing = getattr(bus, "timing", None)
    if timing:
        for name, t in zip(("arbitration", "data"), timing):
            if t:
                brp, tseg1, tseg2, sjw = t
                nbt = 1 + tseg1 + tseg2
                print(f"  {name}: prescaler {brp} | 1 + {tseg1} + {tseg2} = {nbt} tq | "
                      f"sample point {100 * (1 + tseg1) / nbt:.1f} % | SJW {sjw}")

    board, board_bad = [], []
    sent: dict[int, float] = {}
    echo_ok: dict[int, float] = {}
    echo_bad, other, errors = [], [], 0
    send_failed = 0
    counter = 1

    start = time.monotonic()
    end = start + args.duration
    next_send = start + 0.5
    try:
        while True:
            now = time.monotonic()
            if now >= end:
                break
            if now >= next_send:
                next_send += args.period
                msg = can.Message(arbitration_id=ID_PC, is_extended_id=True, is_fd=True,
                                  bitrate_switch=True, data=pattern(counter))
                try:
                    bus.send(msg, timeout=0.5)
                    sent[counter] = time.monotonic()
                except can.CanError as e:
                    send_failed += 1
                    print(f"send #{counter} failed: {e}")
                counter += 1

            msg = bus.recv(timeout=max(0.0, min(next_send, end) - time.monotonic()))
            if msg is None:
                continue
            if msg.is_error_frame:
                errors += 1
                print(f"error frame: {msg}")
            elif msg.arbitration_id == ID_BOARD:
                (board if is_good(msg) else board_bad).append(counter_of(msg.data))
                print(f"board {describe(msg)} {'data ok' if is_good(msg) else 'BAD'}")
            elif msg.arbitration_id == ID_ECHO:
                c = counter_of(msg.data)
                if is_good(msg) and c in sent and c not in echo_ok:
                    echo_ok[c] = time.monotonic() - sent[c]
                    if args.verbose:
                        print(f"echo  {describe(msg)} {echo_ok[c] * 1000:.1f} ms")
                else:
                    echo_bad.append(c)
                    print(f"echo  {describe(msg)} BAD or unexpected")
            else:
                other.append(msg)
                print(f"other {describe(msg)}")
    except KeyboardInterrupt:
        print("stopped")
    finally:
        # Collect echoes still in flight.
        stop = time.monotonic() + 0.3
        while time.monotonic() < stop:
            msg = bus.recv(timeout=0.05)
            if msg is not None and msg.arbitration_id == ID_ECHO and is_good(msg):
                c = counter_of(msg.data)
                if c in sent and c not in echo_ok:
                    echo_ok[c] = time.monotonic() - sent[c]
        bus.shutdown()

    elapsed = time.monotonic() - start
    rep = Report()
    print()
    gaps = [b - a for a, b in zip(board, board[1:]) if b - a != 1]
    rep.check("1 board frames: FD, BRS, 64 bytes, data ok, about 1 per second",
              len(board) >= max(1, int(elapsed) - 2) and not board_bad and not gaps,
              f"{len(board)} good, {len(board_bad)} bad in {elapsed:.0f} s, "
              f"counters {board[:1]}..{board[-1:]}, gaps {len(gaps)}")
    missing = sorted(set(sent) - set(echo_ok))
    times = sorted(echo_ok.values())
    rtt = (f", round trip median {times[len(times) // 2] * 1000:.1f} ms, "
           f"max {times[-1] * 1000:.1f} ms") if times else ""
    rep.check("2 every PC frame echoed back intact (FD, BRS, 64 bytes)",
              bool(sent) and not missing and not echo_bad and send_failed == 0,
              f"sent {len(sent)}, echoed {len(echo_ok)}, missing {len(missing)}, "
              f"bad {len(echo_bad)}, send failed {send_failed}{rtt}")
    rep.check("3 no error frames and no other frames", errors == 0 and not other,
              f"error frames {errors}, other frames {len(other)}")
    if line := status_summary(bus):
        print(line)
    print(f"\nRESULT {'PASS' if rep.failed == 0 else 'FAIL'}: "
          f"{rep.passed} passed, {rep.failed} failed")


if __name__ == "__main__":
    main()
