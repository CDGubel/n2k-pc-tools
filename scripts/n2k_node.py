"""Stage 2, step 3: a simulated NMEA 2000 node, by default on the PCAN-USB.

Claims an address (ISO 11783-5), answers the network-management requests
(product information, heartbeat, PGN lists come from the nmea2000 library),
and sends two PGNs:

  127250 Vessel Heading   every 1 s, turning 10 degrees each time
  130312 Temperature      every 2 s, sea temperature drifting around 20 C

Run (stop with Ctrl+C, or after --duration seconds):
  .venv\\Scripts\\python.exe scripts\\n2k_node.py --duration 30
"""

from __future__ import annotations

import argparse
import asyncio
import math

from nmea2000 import N2KDevice, NMEA2000Decoder, NMEA2000Message

from n2k_tools.bench import (
    BITRATE,
    MANUFACTURER_CODE,
    ADAPTERS,
    NODE_ADAPTER,
    require_or_exit,
    NODE_UNIQUE_NUMBER,
)

# Templates in YD RAW. Source 00 is replaced by the claimed address.
HEADING_RAW = "00:00:00.000 R 09F11200 00 00 00 FF 7F FF 7F FC"       # True reference
TEMPERATURE_RAW = "00:00:00.000 R 15FD0800 00 00 00 83 72 FF FF FF"   # sea temp, 293.15 K


def set_field(msg: NMEA2000Message, field_id: str, value: float | int) -> None:
    """The encoder uses raw_value; keep value in step for printing."""
    f = msg.get_field_by_id(field_id)
    f.value = f.raw_value = value


async def main(duration: float, preferred_address: int, adapter: str) -> None:
    decoder = NMEA2000Decoder()
    a = ADAPTERS[adapter]
    print(f"node: {a['label']}, {BITRATE} bit/s")
    node = N2KDevice.for_python_can(
        a["interface"], a["channel"],
        client_options={"bitrate": BITRATE, **a["options"]},
        # Remembered between runs in %USERPROFILE%\.nmea2000\<key>.json, as a
        # real node keeps its address across power cycles.
        persistence_key="n2k-pc-tools-node",
        preferred_address=preferred_address,
        manufacturer_code=MANUFACTURER_CODE,
        unique_number=NODE_UNIQUE_NUMBER,
        model_id="n2k-pc-tools test node",
        model_version="0.1",
        software_version_code="n2k-pc-tools 0.1.0",
        # Announced in the node's PGN list (126464); other devices ask for it.
        transmit_pgns=[127250, 130312],
    )

    received = 0

    async def on_receive(message: NMEA2000Message) -> None:
        nonlocal received
        received += 1
        print(f"  node rx | PGN {message.PGN} {message.description} from {message.source}")

    node.set_receive_callback(on_receive)

    async def send(message: NMEA2000Message) -> bool:
        """Send, first waiting for an address if the node has just lost its own.

        After losing an address contest, N2KDevice takes about 250 ms to claim
        a new one, and send() raises RuntimeError in between.
        """
        if not node.ready:
            print("node: lost its address, claiming a new one ...")
            if not await node.wait_ready(timeout=10):
                print("node: no address after 10 s, message not sent")
                return False
            print(f"node: address {node.address} claimed")
        await node.send(message)
        return True

    await node.start()
    try:
        print(f"node: claiming an address (preferred {node.preferred_address}) ...")
        await node.wait_ready(timeout=10)
        print(f"node: address {node.address} claimed, NAME 0x{node.own_name:016X}")

        sid = 0
        loop = asyncio.get_running_loop()
        t_end = loop.time() + duration
        tick = 0
        while loop.time() < t_end:
            heading = decoder.decode(HEADING_RAW)
            set_field(heading, "sid", sid)
            deg = (tick * 10) % 360
            set_field(heading, "heading", round(math.radians(deg), 4))
            heading.source = 0
            if await send(heading):
                print(f"  node tx | PGN 127250 Vessel Heading {deg:3d} deg  (SID {sid})")

            if tick % 2 == 0:
                temp = decoder.decode(TEMPERATURE_RAW)
                set_field(temp, "sid", sid)
                kelvin = round(293.15 + 0.5 * math.sin(tick / 5), 2)
                set_field(temp, "actualTemperature", kelvin)
                temp.source = 0
                if await send(temp):
                    print(f"  node tx | PGN 130312 Temperature {kelvin - 273.15:5.2f} C  (SID {sid})")

            sid = (sid + 1) % 253
            tick += 1
            await asyncio.sleep(1.0)
        print(f"node: done, {tick} heading frames sent, {received} messages received")
    finally:
        await node.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--adapter", choices=sorted(ADAPTERS), default=NODE_ADAPTER,
                    help=f"adapter (bench.py), default {NODE_ADAPTER}")
    ap.add_argument("--duration", type=float, default=30.0, help="seconds to run (default 30)")
    ap.add_argument("--address", type=int, default=100,
                    help="preferred source address on first run (default 100)")
    args = ap.parse_args()
    require_or_exit(args.adapter)
    try:
        asyncio.run(main(args.duration, args.address, args.adapter))
    except KeyboardInterrupt:
        pass
