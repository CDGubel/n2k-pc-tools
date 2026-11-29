"""Stage 3: check an NMEA 2000 node from the PC, PASS or FAIL per check.

Made for the STM32 node (h723zg-n2k, Phase 4), and works on any node,
for example the PC node (scripts/n2k_node.py).

The checker talks to the bus frame by frame, not through N2KDevice, so every
frame it sends is under its control: when it sends its requests, which
address it sends them from, and the NAME it claims with (one that wins every
address contest, for check 8).

  1. Find the nodes: ISO Request for Address Claim from the null address
     (254); claim an address for the checker (90, or the next one not heard
     on the bus); ask again from that address. nmea2000 (Python) nodes answer
     only the second request: their decoder drops messages from addresses
     without a claimed NAME, 254 included. The target is picked by NAME
     (manufacturer code and unique number) or by --address.
  2. Nobody contests the checker's address.
  3. Product Information (126996): requested, reassembled, 134 bytes.
  4. PGN lists (126464): the transmit list contains --expect-pgn.
  5. A request for a PGN the node does not send (--nak-pgn): a NAK (59392).
  6. --expect-pgn arrives about once a second, its SID counting up.
  7. (--heartbeat) A heartbeat (126993) within 65 s.
  8. (--conflict) The checker claims the node's address with a lower NAME;
     the node must move to another address and claim it. Always last.

The checker's NAME has the arbitrary-address-capable bit at 0, so it is lower
than any node's that has it at 1 (both libraries set it): the checker wins
every address contest. Bench use only.

Run, against the board (checker on the PCAN-USB, the default):
  .venv\\Scripts\\python.exe scripts\\n2k_check_node.py --log captures\\check.txt

Against the PC node, which already uses the PCAN-USB:
  .venv\\Scripts\\python.exe scripts\\n2k_check_node.py --adapter sniffer --unique 1 --nak-pgn 129025
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Callable, TextIO

import can

from n2k_tools.bench import (
    BITRATE,
    MANUFACTURER_CODE,
    NODE_CHANNEL,
    NODE_DEVICE_ID,
    SNIFFER_CHANNEL,
    SNIFFER_DEVICE_ID,
    TESTER_PREFERRED_ADDRESS,
    TESTER_UNIQUE_NUMBER,
    yd_raw_line,
)
from n2k_tools.raw import (
    BROADCAST,
    NULL_ADDRESS,
    Assembler,
    Message,
    Name,
    iso_ack,
    iso_request_data,
    make_id,
    pgn_list,
    product_info,
)

PGN_ISO_REQUEST = 59904
PGN_ISO_ACK = 59392
PGN_ADDRESS_CLAIM = 60928
PGN_PGN_LIST = 126464
PGN_HEARTBEAT = 126993
PGN_PRODUCT_INFO = 126996

TESTER_NAME = Name(unique_number=TESTER_UNIQUE_NUMBER, manufacturer_code=MANUFACTURER_CODE,
                   arbitrary_address_capable=False)


class Bus:
    """python-can bus + Fast Packet reassembly + YD RAW log of both directions."""

    def __init__(self, bus: can.BusABC, log: TextIO | None, verbose: bool) -> None:
        self.bus = bus
        self.log = log
        self.verbose = verbose
        self.asm = Assembler()
        self.address = NULL_ADDRESS
        self.history: list[Message] = []      # every complete message received

    def send(self, priority: int, pgn: int, dest: int, data: bytes,
             source: int | None = None) -> None:
        msg = can.Message(arbitration_id=make_id(priority, pgn,
                                                 self.address if source is None else source, dest),
                          data=data, is_extended_id=True)
        msg.timestamp = time.time()
        self.bus.send(msg)
        self._trace(msg, "T")

    def request(self, pgn: int, dest: int) -> None:
        self.send(6, PGN_ISO_REQUEST, dest, iso_request_data(pgn))

    def collect(self, seconds: float,
                until: Callable[[Message], bool] | None = None) -> list[Message]:
        """Messages received for `seconds`, or until one matches `until`."""
        end = time.monotonic() + seconds
        got: list[Message] = []
        while (left := end - time.monotonic()) > 0:
            frame = self.bus.recv(timeout=min(left, 0.1))
            if frame is None or frame.is_error_frame or not frame.is_extended_id:
                continue
            self._trace(frame, "R")
            m = self.asm.add(frame.timestamp or time.time(), frame.arbitration_id,
                             bytes(frame.data))
            if m is None:
                continue
            got.append(m)
            self.history.append(m)
            if until is not None and until(m):
                break
        return got

    def _trace(self, msg: can.Message, direction: str) -> None:
        line = yd_raw_line(msg, direction)
        if self.log:
            self.log.write(line + "\n")
        if self.verbose:
            print(f"    {line}")


class Report:
    def __init__(self) -> None:
        self.results: list[tuple[str, bool]] = []

    def check(self, label: str, ok: bool, detail: str = "") -> bool:
        self.results.append((label, ok))
        print(f"[{'PASS' if ok else 'FAIL'}] {label}{': ' + detail if detail else ''}")
        return ok

    def summary(self) -> bool:
        failed = [label for label, ok in self.results if not ok]
        print(f"\nRESULT {'PASS' if not failed else 'FAIL'}: "
              f"{len(self.results) - len(failed)} passed, {len(failed)} failed")
        for label in failed:
            print(f"  failed: {label}")
        return not failed


def find_nodes(bus: Bus, nodes: dict[int, Name] | None = None) -> dict[int, Name]:
    """Address -> NAME of every node that answers a request for Address Claim,
    sent from the checker's current address (254 before it has claimed one)."""
    bus.request(PGN_ADDRESS_CLAIM, BROADCAST)
    nodes = dict(nodes or {})
    for m in bus.collect(1.5):
        if m.pgn == PGN_ADDRESS_CLAIM and len(m.data) == 8 and m.source < NULL_ADDRESS:
            nodes[m.source] = Name.from_bytes(m.data)
    return nodes


def claim_address(bus: Bus, taken: set[int]) -> int:
    address = TESTER_PREFERRED_ADDRESS
    while address in taken:
        address = (address + 1) % NULL_ADDRESS
    bus.address = address
    bus.send(6, PGN_ADDRESS_CLAIM, BROADCAST, TESTER_NAME.to_bytes())
    # The checker's NAME wins every contest (see the top of this file), so
    # 250 ms of quiet is all ISO 11783-5 asks for before using the address.
    bus.collect(0.25)
    return address


def run(bus: Bus, args: argparse.Namespace) -> bool:
    rep = Report()

    # 1. Find the nodes, then claim an address for the checker (step 2), then
    # ask again from that address: nodes built on nmea2000 (Python) drop every
    # message from an address without a claimed NAME, the null address 254
    # included, so they answer only the second request.
    nodes = find_nodes(bus)
    print(f"Answers to the request from address {NULL_ADDRESS}: {sorted(nodes)}")
    # Avoid every address heard so far, not only those that answered.
    me = claim_address(bus, set(nodes) | {m.source for m in bus.history})
    print(f"Checker claimed address {me}, NAME {TESTER_NAME.describe()}")
    nodes = find_nodes(bus, nodes)
    print(f"Nodes on the bus ({len(nodes)}):")
    for addr, name in sorted(nodes.items()):
        print(f"  {addr:3d}  {name.describe()}")
    if args.address is not None:
        target = args.address if args.address in nodes else None
    else:
        matches = [a for a, n in nodes.items()
                   if n.manufacturer_code == args.manufacturer and n.unique_number == args.unique]
        target = matches[0] if len(matches) == 1 else None
    wanted = (f"address {args.address}" if args.address is not None
              else f"manufacturer {args.manufacturer}, unique number {args.unique}")
    if not rep.check(f"1 target found ({wanted})", target is not None,
                     f"address {target}" if target is not None else "not found"):
        return rep.summary()
    assert target is not None

    # 2. Nobody else claims the checker's address.
    claims_on_me = [m for m in bus.history if m.pgn == PGN_ADDRESS_CLAIM and m.source == me]
    rep.check("2 checker address not contested", not claims_on_me)

    # 3. Product information.
    bus.request(PGN_PRODUCT_INFO, target)
    got = bus.collect(2.0, lambda m: m.pgn == PGN_PRODUCT_INFO and m.source == target)
    pi = [m for m in got if m.pgn == PGN_PRODUCT_INFO and m.source == target]
    if pi:
        info = product_info(pi[-1].data)
        for k, v in info.items():
            print(f"      {k:20s} {v}")
        rep.check("3 Product Information (126996)", info["length"] == 134,
                  f"{info['length']} bytes, model '{info['model_id']}'")
    else:
        rep.check("3 Product Information (126996)", False, "no answer within 2 s")

    # 4. PGN lists.
    bus.request(PGN_PGN_LIST, target)
    lists: dict[int, list[int]] = {}
    def both_lists(m: Message) -> bool:
        if m.pgn == PGN_PGN_LIST and m.source == target:
            code, pgns = pgn_list(m.data)
            lists[code] = pgns
        return 0 in lists and 1 in lists
    bus.collect(2.0, both_lists)
    tx, rx = lists.get(0), lists.get(1)
    print(f"      transmit list {tx}\n      receive list  {rx}")
    rep.check(f"4 transmit list (126464) contains {args.expect_pgn}",
              tx is not None and args.expect_pgn in tx,
              "no transmit list" if tx is None else "")

    # 5. NAK for a PGN the node does not send.
    bus.request(args.nak_pgn, target)
    got = bus.collect(1.0, lambda m: m.pgn == PGN_ISO_ACK and m.source == target)
    acks = [iso_ack(m.data) for m in got
            if m.pgn == PGN_ISO_ACK and m.source == target and m.dest == me]
    rep.check(f"5 NAK (59392) for a request for {args.nak_pgn}",
              any(c == 1 and p == args.nak_pgn for c, p in acks),
              f"answers {acks}" if acks else "no answer within 1 s")

    # 6. The node's own PGN, about once a second.
    print(f"Listening {args.listen:.0f} s for PGN {args.expect_pgn} from {target} ...")
    got = [m for m in bus.collect(args.listen)
           if m.pgn == args.expect_pgn and m.source == target]
    sids = [m.data[0] for m in got]
    rate = len(got) / args.listen
    # Valid SIDs are 0..252; after 252 a sender may start again at 0.
    counting = all(((b - a) % 256) == 1 or b == 0 for a, b in zip(sids, sids[1:]))
    rep.check(f"6 PGN {args.expect_pgn} about once a second, SID counting up",
              0.7 <= rate <= 1.3 and counting,
              f"{len(got)} in {args.listen:.0f} s, SIDs {sids}")
    if args.expect_pgn == 127250 and got:
        degs = [round(int.from_bytes(m.data[1:3], "little") * 1e-4 * 57.29578, 1) for m in got]
        print(f"      headings (deg) {degs}")

    # 7. Heartbeat.
    if args.heartbeat:
        print("Waiting up to 65 s for a heartbeat ...")
        seen = [m for m in bus.history if m.pgn == PGN_HEARTBEAT and m.source == target]
        if not seen:
            seen = [m for m in bus.collect(65.0, lambda m: m.pgn == PGN_HEARTBEAT
                                           and m.source == target)
                    if m.pgn == PGN_HEARTBEAT and m.source == target]
        interval = int.from_bytes(seen[-1].data[0:2], "little") if seen else None
        rep.check("7 heartbeat (126993)", bool(seen),
                  f"interval {interval} ms" if seen else "none within 65 s")

    # 8. Address conflict.
    if args.conflict:
        print(f"Checker claims the node's address {target} with its lower NAME ...")
        bus.send(6, PGN_ADDRESS_CLAIM, BROADCAST, TESTER_NAME.to_bytes(), source=target)
        target_name = nodes[target].to_int()
        got = bus.collect(2.0, lambda m: m.pgn == PGN_ADDRESS_CLAIM and len(m.data) == 8
                          and Name.from_bytes(m.data).to_int() == target_name)
        moved = [m.source for m in got if m.pgn == PGN_ADDRESS_CLAIM and len(m.data) == 8
                 and Name.from_bytes(m.data).to_int() == target_name]
        new = moved[-1] if moved else None
        rep.check("8 node moves to a new address after losing a conflict",
                  new is not None and new not in (target, me),
                  f"claimed {new}" if new is not None else "no new claim within 2 s")

    return rep.summary()


def main() -> None:
    ap = argparse.ArgumentParser(description="Check an NMEA 2000 node from the PC")
    ap.add_argument("--adapter", choices=("node", "sniffer"), default="node",
                    help="PCAN adapter for the checker (bench.py): node = PCAN-USB (default), "
                         "sniffer = PCAN-USB FD")
    ap.add_argument("--manufacturer", type=int, default=MANUFACTURER_CODE,
                    help=f"target's manufacturer code (default {MANUFACTURER_CODE})")
    ap.add_argument("--unique", type=int, default=2,
                    help="target's unique number (default 2: the STM32 node; the PC node is 1)")
    ap.add_argument("--address", type=int, help="pick the target by address instead of NAME")
    ap.add_argument("--expect-pgn", type=int, default=127250,
                    help="a PGN the target sends about once a second (default 127250)")
    ap.add_argument("--nak-pgn", type=int, default=129025,
                    help="a PGN the target does not send (default 129025)")
    ap.add_argument("--listen", type=float, default=5.0, help="seconds for check 6 (default 5)")
    ap.add_argument("--heartbeat", action="store_true", help="also wait up to 65 s for a heartbeat")
    ap.add_argument("--conflict", action="store_true",
                    help="also test the address conflict (the node changes address)")
    ap.add_argument("--log", type=Path, help="write every frame, both directions, in YD RAW")
    ap.add_argument("-v", "--verbose", action="store_true", help="print every frame")
    args = ap.parse_args()

    channel, device_id = ((NODE_CHANNEL, NODE_DEVICE_ID) if args.adapter == "node"
                          else (SNIFFER_CHANNEL, SNIFFER_DEVICE_ID))
    raw = can.Bus(interface="pcan", channel=channel, device_id=device_id,
                  bitrate=BITRATE, fd=False, state=can.BusState.ACTIVE)
    log = None
    if args.log:
        args.log.parent.mkdir(parents=True, exist_ok=True)
        log = args.log.open("w", encoding="ascii", newline="\n")
    print(f"checker: {raw.channel_info}, {BITRATE} bit/s"
          f"{f', logging to {args.log}' if log else ''}")
    try:
        ok = run(Bus(raw, log, args.verbose), args)
    finally:
        raw.shutdown()
        if log:
            log.close()
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
