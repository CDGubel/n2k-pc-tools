"""Stage 1: a simulated NMEA 2000 bus on the PC, no hardware needed.

Three participants share one python-can "virtual" bus inside this process:

  node A    N2KDevice, wants address 100
  node B    N2KDevice, ALSO wants address 100 -> address-claim conflict
  sniffer   plain python-can bus, prints every frame in Yacht Devices RAW
            format (the format the STM32 sniffer will produce)

Then node A sends a Vessel Heading (PGN 127250) and node B prints it decoded.

Run:  .venv\\Scripts\\python.exe scripts\\sim_bus_demo.py
"""

from __future__ import annotations

import asyncio
import datetime as dt
import tempfile
from pathlib import Path

import can

from nmea2000 import N2KDevice, NMEA2000Decoder, NMEA2000Message

from n2k_tools.bench import MANUFACTURER_CODE

CHANNEL = "n2k-sim"      # any name; buses with the same name are connected
BITRATE = 250_000

# A Vessel Heading frame in YD RAW: heading 1.5708 rad (90 deg), deviation and
# variation "not available" (FF 7F), reference True. Source 00 is replaced by
# the sender's claimed address.
HEADING_RAW = "00:00:00.000 R 09F11200 01 5C 3D FF 7F FF 7F FC"


def yd_raw(msg: can.Message) -> str:
    """One CAN frame as a Yacht Devices RAW line: hh:mm:ss.ddd R ID data."""
    t = dt.datetime.now().strftime("%H:%M:%S.%f")[:-3]
    data = " ".join(f"{b:02X}" for b in msg.data)
    return f"{t} R {msg.arbitration_id:08X} {data}"


class RawPrinter(can.Listener):
    def on_message_received(self, msg: can.Message) -> None:
        pgn = (msg.arbitration_id >> 8) & 0x3FFFF
        if ((pgn >> 8) & 0xFF) < 240:          # PDU1: PS byte is the destination
            pgn &= 0x3FF00
        print(f"  sniffer | {yd_raw(msg)}   (PGN {pgn}, src {msg.arbitration_id & 0xFF})")


async def main() -> None:
    sniffer_bus = can.Bus(interface="virtual", channel=CHANNEL, bitrate=BITRATE)
    notifier = can.Notifier(sniffer_bus, [RawPrinter()])

    # N2KDevice remembers its last address in ~/.nmea2000/<key>.json and
    # starts from it next time. Give each simulated node its own file in a
    # temporary folder, so every run starts from address 100 again.
    tmp = tempfile.TemporaryDirectory()
    node_a = N2KDevice.for_python_can(
        "virtual", CHANNEL, client_options={"bitrate": BITRATE},
        persistence_path=Path(tmp.name) / "node_a.json",
        manufacturer_code=MANUFACTURER_CODE,
        preferred_address=100, unique_number=1, model_id="sim node A")
    node_b = N2KDevice.for_python_can(
        "virtual", CHANNEL, client_options={"bitrate": BITRATE},
        persistence_path=Path(tmp.name) / "node_b.json",
        manufacturer_code=MANUFACTURER_CODE,
        preferred_address=100, unique_number=2, model_id="sim node B")

    received: list[NMEA2000Message] = []

    async def on_b_receive(message: NMEA2000Message) -> None:
        if message.PGN == 127250:
            received.append(message)

    node_b.set_receive_callback(on_b_receive)

    try:
        print("Starting two nodes that both want address 100 ...")
        await node_a.start()
        await node_b.start()
        await asyncio.wait_for(
            asyncio.gather(node_a.wait_ready(), node_b.wait_ready()), timeout=10)
        await asyncio.sleep(0.5)                # let any re-claim settle
        print(f"Node A claimed address {node_a.address}, "
              f"node B claimed address {node_b.address}")

        heading = NMEA2000Decoder().decode(HEADING_RAW)
        assert heading is not None
        heading.source = 0                     # 0 = use the sender's claimed address
        print("Node A sends Vessel Heading (PGN 127250) ...")
        await node_a.send(heading)
        await asyncio.sleep(0.5)

        for m in received:
            fields = {f.id: f.value for f in m.fields if f.id in ("heading", "reference")}
            print(f"Node B received PGN {m.PGN} '{m.description}' from address "
                  f"{m.source}: {fields}")

        ok = (node_a.address != node_b.address and len(received) == 1
              and received[0].source == node_a.address)
        print("RESULT:", "PASS" if ok else "FAIL")
    finally:
        await node_a.close()
        await node_b.close()
        notifier.stop()
        sniffer_bus.shutdown()
        tmp.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
