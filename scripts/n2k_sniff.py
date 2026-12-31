"""Stage 2, step 3: NMEA 2000 sniffer, by default on the PCAN-USB FD (classic CAN).

Prints every decoded message (Fast Packet reassembled), optionally every raw
frame, and can log all frames to a Yacht Devices RAW file that canboat's
analyzer and `nmea2000-cli decode --file` can read back.

The adapter runs in NORMAL mode: it acknowledges frames but never sends any.
On a two-node bench bus it must: a listen-only adapter gives no ACK, and the
other node's frames would then fail. On a real boat bus, use --listen-only.

Run (stop with Ctrl+C, or after --duration seconds):
  .venv\\Scripts\\python.exe scripts\\n2k_sniff.py --duration 40 --log captures\\run1.txt
On the WeAct (candleLight) adapter instead:
  .venv\\Scripts\\python.exe scripts\\n2k_sniff.py --adapter weact --log captures\\run1.txt
"""

from __future__ import annotations

import argparse
import time
from collections import Counter
from pathlib import Path

from nmea2000 import NMEA2000Decoder

from n2k_tools.bench import ADAPTERS, BITRATE, SNIFFER_ADAPTER, open_bus, split_id, yd_raw_line
from n2k_tools.pcan import status_summary


def summary(message) -> str:
    """The first few named fields with a value, as 'name=value'."""
    parts = []
    for f in message.fields:
        if f.value is None or f.id.startswith("reserved"):
            continue
        val = f"{f.value:.4g}" if isinstance(f.value, float) else f.value
        unit = f" {f.unit_of_measurement}" if f.unit_of_measurement else ""
        parts.append(f"{f.id}={val}{unit}")
        if len(parts) == 4:
            break
    return ", ".join(str(p) for p in parts)


def main() -> None:
    ap = argparse.ArgumentParser(description="NMEA 2000 sniffer")
    ap.add_argument("--adapter", choices=sorted(ADAPTERS), default=SNIFFER_ADAPTER,
                    help=f"adapter (bench.py), default {SNIFFER_ADAPTER}")
    ap.add_argument("--duration", type=float, default=0, help="seconds to run (0 = until Ctrl+C)")
    ap.add_argument("--raw", action="store_true", help="also print every frame in YD RAW")
    ap.add_argument("--log", type=Path, help="write every frame to this YD RAW file")
    ap.add_argument("--listen-only", action="store_true",
                    help="do not acknowledge frames (for a real bus with other nodes)")
    args = ap.parse_args()

    bus = open_bus(args.adapter, listen_only=args.listen_only)
    decoder = NMEA2000Decoder()
    log = None
    if args.log:
        args.log.parent.mkdir(parents=True, exist_ok=True)
        log = args.log.open("w", encoding="ascii", newline="\n")

    frames = errors = messages = 0
    per_pgn: Counter[tuple[int, int]] = Counter()
    t_start = time.monotonic()
    print(f"sniffer: {ADAPTERS[args.adapter]['label']}, {BITRATE} bit/s, "
          f"{'listen-only' if args.listen_only else 'normal mode (acknowledging)'}"
          f"{f', logging to {args.log}' if log else ''}")
    try:
        while not args.duration or time.monotonic() - t_start < args.duration:
            msg = bus.recv(timeout=0.5)
            if msg is None:
                continue
            if msg.is_error_frame:
                errors += 1
                print(f"  ERROR FRAME: {msg}")
                continue
            if not msg.is_extended_id:
                continue                      # NMEA 2000 uses 29-bit IDs only
            frames += 1
            line = yd_raw_line(msg)
            if log:
                log.write(line + "\n")
            if args.raw:
                print(f"  raw | {line}")
            decoded = decoder.decode(msg)
            if decoded is None:               # a Fast Packet frame, not complete yet
                continue
            messages += 1
            prio, pgn, src, dst = split_id(msg.arbitration_id)
            per_pgn[(pgn, src)] += 1
            dest = "all" if dst == 255 else str(dst)
            print(f"{line[:12]}  {src:3d} -> {dest:>3}  P{prio}  "
                  f"PGN {decoded.PGN:6d} {decoded.description:<28.28}  {summary(decoded)}")
    except KeyboardInterrupt:
        pass
    finally:
        status = bus.status() if hasattr(bus, "status") else None   # PCAN only
        bus.shutdown()
        if log:
            log.close()
        elapsed = time.monotonic() - t_start
        status_text = ("" if status is None else
                       f"; adapter status 0x{status:X} ({'OK' if status == 0 else 'see PCAN-Basic codes'})")
        print(f"\nsniffer: {frames} frames, {messages} messages, {errors} error frames "
              f"in {elapsed:.1f} s{status_text}")
        if line := status_summary(bus):
            print(line)
        for (pgn, src), n in sorted(per_pgn.items()):
            print(f"  PGN {pgn:6d} from {src:3d}: {n}")


if __name__ == "__main__":
    main()
