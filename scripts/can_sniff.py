"""Sniffer for CAN, CAN FD and NMEA 2000, with DBC decoding. Prints every
frame, decoded where it can, and a table per ID and per message at the end.

It never sends. By default the adapter is listen-only: it doesn't
acknowledge frames either, so another node on the bus must (on a bus with
only the board and this adapter, add --normal).

Examples (stop with Ctrl+C, or after --duration seconds):

  NMEA 2000 on the WeAct, logged to YD RAW:
    python scripts\\can_sniff.py --adapter weact --n2k --log captures\\n2k.txt
  The board's CAN FD test on the PCAN-USB FD, decoded with the DBC, logged to candump .log:
    python scripts\\can_sniff.py --adapter pcan-fd --fd --dbc dbc\\h723zg_fd_test.dbc --log captures\\fd.log
  Replay a log, with no adapter:
    python scripts\\can_sniff.py --replay captures\\fd.log --dbc dbc\\h723zg_fd_test.dbc
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from n2k_tools.adapters import AdapterUnavailable
from n2k_tools.pcan import status_summary
from n2k_tools.sniff.bus import BusConfig, adapter_names, config_notes, open_bus
from n2k_tools.sniff.decode import DbcDecoder, DecoderChain, N2kDecoder
from n2k_tools.sniff.engine import Engine, Event, Snapshot
from n2k_tools.sniff.logs import LogWriter, read_log


def event_line(e: Event, raw: bool) -> str | None:
    f, d = e.frame, e.decoded
    if f.error:
        return f"{f.time_text}  ERROR FRAME  {f.id_text} {f.data_text}"
    head = f"{f.time_text}  {f.id_text:>8} {f.flags_text:<10} [{f.length:2d}]"
    if d is None:
        return f"{head}  {f.data_text}"
    if not d.complete:
        return f"{head}  {d.name} (Fast Packet frame)  {f.data_text}" if raw else None
    detail = f"  {d.detail}" if d.detail else ""
    problem = f"  [{d.problem}]" if d.problem else ""
    data = f"  | {f.data_text}" if raw else ""
    return f"{head}  {d.name}{detail}  {d.summary()}{problem}{data}"


def print_summary(s: Snapshot, elapsed: float) -> None:
    c = s.counters
    print(f"\nsniffer: {c.frames} frames ({c.fd_frames} FD), {c.messages} decoded messages, "
          f"{c.undecoded} not decoded, {c.error_frames} error frames, "
          f"{c.problems} with problems, in {elapsed:.1f} s")
    if s.ids:
        print("  per ID:")
        for (fid, ext), st in sorted(s.ids.items()):
            f = st.last_frame
            rate = f"{st.rate:6.1f}/s" if st.rate is not None else "       -"
            name = st.last_decoded.name if st.last_decoded else ""
            print(f"    {f.id_text:>8} {f.flags_text:<10} {st.count:6d} frames {rate}  {name}")
    if s.messages:
        print("  per message (latest values):")
        for key, st in sorted(s.messages.items()):
            d = st.last_decoded
            print(f"    {key:<32} {st.count:6d}  {d.summary(6)}")


def main() -> int:
    ap = argparse.ArgumentParser(description="CAN / CAN FD / NMEA 2000 sniffer (never sends)")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--adapter", help=f"adapter: {', '.join(adapter_names())}")
    src.add_argument("--replay", type=Path, help="read frames from a candump .log or YD RAW file")
    ap.add_argument("--fd", action="store_true", help="CAN FD (default: classic CAN)")
    ap.add_argument("--bitrate", type=int, help="arbitration bit rate (default 250000, FD 500000)")
    ap.add_argument("--data-bitrate", type=int, help="FD data bit rate (default 2000000)")
    ap.add_argument("--normal", action="store_true",
                    help="acknowledge frames (default: listen-only). Bench only")
    ap.add_argument("--n2k", action="store_true", help="decode NMEA 2000 (29-bit classic frames)")
    ap.add_argument("--dbc", type=Path, action="append", default=[],
                    help="decode with this DBC (or KCD, SYM, ARXML) file; can be given more than once")
    ap.add_argument("--log", type=Path, help="write every frame: .log = candump, other = YD RAW")
    ap.add_argument("--duration", type=float, default=0, help="seconds to run (0 = until Ctrl+C)")
    ap.add_argument("--speed", type=float, default=0,
                    help="replay speed: 0 = as fast as possible (default), 1 = as recorded")
    ap.add_argument("--raw", action="store_true", help="also print the data of decoded frames")
    ap.add_argument("--quiet", action="store_true", help="print only the summary")
    args = ap.parse_args()

    dbc = DbcDecoder()
    for p in args.dbc:
        print(f"DBC {p}: {dbc.add_file(p)} messages")
    engine = Engine(DecoderChain(dbc=dbc, n2k=N2kDecoder() if args.n2k else None))
    if args.log:
        engine.log = LogWriter(args.log)

    def show() -> None:
        for e in engine.drain():
            if not args.quiet:
                line = event_line(e, args.raw)
                if line:
                    print(line)

    t_start = time.monotonic()
    bus = None
    try:
        if args.replay:
            print(f"replaying {args.replay}")
            deadline = (t_start + args.duration) if args.duration else None

            def stop_replay() -> bool:
                show()          # print as we go
                return deadline is not None and time.monotonic() > deadline

            engine.replay(read_log(args.replay), speed=args.speed, stop=stop_replay)
        else:
            config = BusConfig(args.adapter, fd=args.fd, bitrate=args.bitrate,
                               data_bitrate=args.data_bitrate, listen_only=not args.normal)
            print(f"sniffer: {config.describe()}"
                  f"{f', decoding NMEA 2000' if args.n2k else ''}"
                  f"{f', logging to {args.log}' if args.log else ''}")
            for note in config_notes(config):
                print(f"  note: {note}")
            try:
                bus = open_bus(config)
            except AdapterUnavailable as e:
                print(f"--adapter {args.adapter}: {e}")
                return 2
            engine.start(bus, channel=args.adapter)
            while not args.duration or time.monotonic() - t_start < args.duration:
                time.sleep(0.1)
                show()
                if not engine.running:
                    print(f"reader stopped: {engine.error!r}")
                    break
    except KeyboardInterrupt:
        pass
    finally:
        engine.stop()
        show()
        if bus is not None:
            bus.shutdown()
            if line := status_summary(bus):
                print(line)
        if engine.log is not None:
            engine.log.close()
            skipped = f", {engine.log.skipped} skipped (the format can't hold them)" if engine.log.skipped else ""
            print(f"log: {engine.log.written} frames written to {engine.log.path}{skipped}")
        print_summary(engine.snapshot(), time.monotonic() - t_start)
    return 1 if engine.error else 0


if __name__ == "__main__":
    sys.exit(main())
