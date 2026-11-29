# n2k-pc-tools

Windows PC tools for NMEA 2000 bench work, alongside the STM32 firmware in
`C:\STM32\projects\h723zg-n2k`:

- a **sniffer**: live decode from a PEAK PCAN-USB, logging in Yacht Devices
  RAW (the same format the board's sniffer will produce);
- a **test node**: an NMEA 2000 device on the PC that checks the board's
  address claim, heartbeat and product information;
- later, if still needed, a **GUI**.

Personal, non-commercial bench project. Not NMEA 2000 certified. Never
transmit on a bus with real boat equipment until the node logic is proven on
the bench.

## Built on

| Package | Licence | For |
|---|---|---|
| [`nmea2000`](https://github.com/tomer-w/nmea2000) (tomer-w) | Apache-2.0 | Decoding and encoding with the canboat database (Fast Packet included), `N2KDevice` (address claim, product info, heartbeat), `nmea2000-cli` |
| [`python-can`](https://python-can.readthedocs.io/) `[pcan]` | LGPL-3.0 | PCAN-USB access |

## Set-up

Python 3.13 (3.11 or later works: `nmea2000` ships one Windows wheel for all
of them, so no Rust compiler is needed).

```
cd C:\Projects\Python_projects\n2k-pc-tools
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -e .
```

Check that the PCAN adapters are visible (nothing is opened):

```
.venv\Scripts\python.exe -c "import can; print(can.detect_available_configs(interfaces=['pcan']))"
```

## Stage plan

| Stage | What | Needs | Status |
|---|---|---|---|
| 1 | Install; decode frames offline; simulated two-node bus | Nothing | **done** (2026-11-28) |
| 2 | Sniffer: live decode from PCAN-USB, YD RAW logging | A real bus (board + transceiver, or two PCAN channels) | **working** on two PCANs (2026-11-28) |
| 3 | Test node: `N2KDevice` on the PC against the board's node firmware | Board at phase 4 | |
| 4 | GUI | Stages 2 and 3 | |

## Stage 1: what works

Decode one frame (Yacht Devices RAW input is detected automatically):

```
.venv\Scripts\python.exe -m nmea2000.cli decode --frame "12:00:00.000 R 09F11223 01 5C 3D FF 7F FF 7F FC"
```

gives PGN 127250 Vessel Heading, heading 1.5708 rad, reference True,
source 35, priority 2.

Simulated bus, no hardware (`scripts/sim_bus_demo.py`): two `N2KDevice`
nodes that both want address 100, plus a raw sniffer, on a python-can
`virtual` bus.

```
.venv\Scripts\python.exe scripts\sim_bus_demo.py
```

Output (product-information frames left out):

```
Starting two nodes that both want address 100 ...
  sniffer | 11:00:07.468 R 18EAFFFE 00 EE 00   (PGN 59904, src 254)
  sniffer | 11:00:07.468 R 18EAFFFE 00 EE 00   (PGN 59904, src 254)
  sniffer | 11:00:08.483 R 18EEFF64 01 00 E0 7C 00 82 33 C0   (PGN 60928, src 100)
  sniffer | 11:00:08.483 R 18EEFF64 02 00 E0 7C 00 82 33 C0   (PGN 60928, src 100)
  sniffer | 11:00:08.483 R 18EEFF64 01 00 E0 7C 00 82 33 C0   (PGN 60928, src 100)
  sniffer | 11:00:08.483 R 18EEFF65 02 00 E0 7C 00 82 33 C0   (PGN 60928, src 101)
Node A claimed address 100, node B claimed address 101
Node A sends Vessel Heading (PGN 127250) ...
  sniffer | 11:00:09.263 R 09F11264 01 5C 3D FF 7F FF 7F FC   (PGN 127250, src 100)
  sniffer | 11:00:09.470 R 18EAFF00 00 EE 00   (PGN 59904, src 0)
  sniffer | 11:00:09.470 R 18EAFF00 00 EE 00   (PGN 59904, src 0)
Node B received PGN 127250 'Vessel Heading' from address 100: {'heading': 1.5708, 'reference': 'True'}
RESULT: PASS
```

Reading it: both nodes ask who is on the bus (ISO Request for PGN 60928, from
the null address 254), both claim address 100, node A has the lower NAME
(its unique number is 1) and claims 100 again, and node B moves to 101.
Each node then sends its Product Information (PGN 126996, 20 Fast Packet
frames, left out above).

## Stage 2: two PCANs on a real bus

Bench: PCAN-USB (PEAK device ID 255) and PCAN-USB FD (device ID 0, used in
classic CAN mode), DE-9 to DE-9: CAN_H pin 7, CAN_L pin 2, GND pin 3.
250 kbit/s. **Only one 120 ohm terminator** so far; a second one is to be
added (two in total, 60 ohm between CAN_H and CAN_L with power off). The
adapters are chosen by device ID (`src/n2k_tools/bench.py`), not by channel
number.

| Script | Adapter | Does |
|---|---|---|
| `scripts/pcan_pair_test.py` | both | 10 frames each way, checks each one, prints both adapters' bus status |
| `scripts/n2k_node.py` | PCAN-USB | NMEA 2000 node: address claim, product info, heartbeat; sends Vessel Heading (127250) every 1 s and Temperature (130312) every 2 s |
| `scripts/n2k_sniff.py` | PCAN-USB FD | Live decode (Fast Packet reassembled), `--raw` for every frame, `--log FILE` for a YD RAW file, `--listen-only` for a real boat bus |

Run the sniffer first, then the node, in two terminals:

```
.venv\Scripts\python.exe scripts\n2k_sniff.py --log captures\run1.txt
.venv\Scripts\python.exe scripts\n2k_node.py --duration 30
```

On a two-node bench bus the sniffer must run in normal mode (the default):
it acknowledges frames but never sends any. A listen-only adapter gives no
ACK, and the node's frames would then fail.

### Results (2026-11-28, one terminator)

`pcan_pair_test.py`: 20/20 frames OK, both adapters' status OK.

Sniffer (40 s) with the node running for 30 s, start of the output:

```
12:35:13.637  254 -> all  P6  PGN  59904 ISO Request                   pgn=60928
12:35:14.648  100 -> all  P6  PGN  60928 ISO Address Claim             uniqueNumber=145788, manufacturerCode=Signal K, deviceInstanceLower=0, deviceInstanceUpper=0   <- before the switch to 2046
12:35:14.933  100 -> all  P6  PGN 126996 Product Information           nmea2000Version=1.3, productCode=667, modelId=n2k-pc-tools test node, softwareVersionCode=n2k-pc-tools 0.1.0
12:35:14.934  100 -> all  P2  PGN 127250 Vessel Heading                sid=0, heading=0 rad, reference=True
12:35:14.935  100 -> all  P5  PGN 130312 Temperature                   sid=0, instance=0, source=Sea Temperature, actualTemperature=293.2 K
12:35:15.638    0 -> all  P6  PGN  59904 ISO Request                   pgn=60928
```

End of the output:

```
sniffer: 70 frames, 51 messages, 0 error frames in 40.2 s; adapter status 0x0 (OK)
  PGN  59904 from   0: 3
  PGN  59904 from 254: 1
  PGN  60928 from 100: 1
  PGN 126996 from 100: 1
  PGN 127250 from 100: 30
  PGN 130312 from 100: 15
```

70 frames = 1 + 3 ISO Requests, 1 address claim, 20 Product Information
(Fast Packet), 30 headings, 15 temperatures. The YD RAW log decodes back to
exactly the same messages with `NMEA2000Decoder`.

## Things to know about `nmea2000`

- **It remembers addresses.** `N2KDevice` saves its last claimed address and
  unique number in `%USERPROFILE%\.nmea2000\default.json` and starts from
  there next time. Every device that is not given its own
  `persistence_key` or `persistence_path` shares that one file. The demo
  gives each node its own temporary file.
- **ISO Requests from address 0.** After connecting, the python-can client
  sends ISO Requests (PGN 59904) with **source address 0**, even though no
  node has claimed 0. It does this to build its map of the network, and the
  python-can client does not let you turn it off. Confirmed on the real bus
  in stage 2: three of them, 2 s apart, starting 2 s after connecting. On a
  bench bus that is harmless. On a bus where a real device owns address 0 it
  would look like that device sent them. All three also ask for PGN 60928,
  although the code means to ask for 60928, 126996 and 126998. Reported as
  [tomer-w/nmea2000#109](https://github.com/tomer-w/nmea2000/issues/109);
  explained in detail [below](#the-iso-requests-from-address-0-in-detail-issue-109).
- **Manufacturer code: this project uses 2046.** `N2KDevice` defaults to
  999, which the library describes as a nonexistent manufacturer code, but
  **canboat decodes 999 as "Signal K"**. canboat has no manufacturer for
  2046, and ttlappalainen/NMEA2000 (the firmware's future stack) uses 2046 in
  its examples. Decided 2026-11-28; set once as `MANUFACTURER_CODE` in
  `src/n2k_tools/bench.py`, and the STM32 node will use the same code. Never
  use a real manufacturer's code. Checked on the bus: the address claim
  carries 2046, and the sniffer shows no manufacturer for it.
- **The unique number is not remembered (library bug).** `N2KDevice` saves
  it as `unique_number` but reads it back as `uniqueNumber`, so unless it is
  passed in, every run picks a new random one and the node gets a new NAME.
  On a real bus, other devices would then see a new device at each start.
  `n2k_node.py` sets it explicitly (`NODE_UNIQUE_NUMBER = 1` in `bench.py`):
  NAME `0xC0338200FFC00001` on every run. The STM32 node must use a
  different unique number. Reported as
  [tomer-w/nmea2000#108](https://github.com/tomer-w/nmea2000/issues/108); keep
  the explicit unique number even after a fix, so the NAME is fixed by this
  project rather than by a saved file.
- **`nmea2000-cli decode --file` prints nothing.** It decodes each line (they
  appear in `parser.log`) but does not print the results. Decode files from
  Python with `NMEA2000Decoder` instead, one line at a time.
- It writes a `parser.log` in the current folder (ignored by git).

## The ISO Requests from address 0 in detail (issue #109)

### What an ISO Request is

An **ISO Request** (PGN 59904) is a short message that means "whoever has
PGN X, please send it now". It is normally sent to everyone (destination
255), and every device that has PGN X answers.

The library uses requests to build a list of the devices on the bus. About
2 s after connecting, its python-can client sends three of them, 2 s apart:

| Request | Asks for | Meaning |
|---|---|---|
| 1 | PGN 60928, Address Claim | "Who is on the bus?" |
| 2 | PGN 126996, Product Information | "What are you?" (model, software version) |
| 3 | PGN 126998, Configuration Information | "How are you set up?" |

### The frame on the bus

All three requests were identical on the bus:

```
18EAFF00  00 EE 00
```

The 29-bit ID `18EAFF00`:

| Part | Value | Meaning |
|---|---|---|
| Priority | 6 | Normal priority |
| PDU format | `EA` | PGN 59904, ISO Request |
| Destination | `FF` | Everyone (255) |
| **Source** | **`00`** | **Sent "from address 0"** |

The 3 data bytes are the requested PGN, low byte first: `00 EE 00` =
0x00EE00 = **60928**. Correct second and third requests would carry
`14 F0 01` (126996) and `16 F0 01` (126998).

### Problem 1: the wrong sender address

Every NMEA 2000 frame carries its sender's address in the last byte of its
ID, and a device may only send from an address it has claimed. The one
exception: before claiming, a device may ask "who is on the bus?" from the
null address 254.

The stage 2 capture shows the library getting this right once, then wrong:

```
12:35:13.637  src 254  ISO Request pgn=60928   <- address-claim logic: correct, from 254
12:35:14.648  src 100  ISO Address Claim       <- the PC node claims address 100
12:35:15.638  src   0  ISO Request pgn=60928   <- network-map code: wrong, should be from 100
12:35:17.638  src   0  ISO Request pgn=60928
12:35:19.639  src   0  ISO Request pgn=60928
```

The network-map code (`_seed_network_map` in `ioclient.py`) builds its
request with source 0 written into it, and sends it directly through the
client, without using the address the node claimed. Nobody owns address 0 on
our bench. On a boat, address 0 may belong to a real device, and then:

- any bus monitor shows these requests as coming from that device;
- a device that cannot answer a request replies with a "not available"
  acknowledgement sent to the requester's address, so that reply goes to the
  real device at address 0, which never asked.

### Problem 2: all three requests ask for the same PGN

The first request is built from a text template in which the requested PGN
appears twice, as `value` and as `raw_value`, both 60928. For the second and
third requests the code changes only `value`. The encoder builds the frame
from `raw_value`, so all three still ask for 60928.

So the library asks "who is on the bus?" three times and never asks for
product or configuration information, and its device list ends up less
complete than intended. Mostly harmless, just pointless traffic.

`n2k_node.py` ran into the same behaviour: changing only the heading's
`value` left the frame unchanged. That is why its `set_field()` sets both.

### What it means for this project

- **Reading captures:** the `src 0` requests come from this PC library, not
  from a device at address 0, and not from the board. The board's sniffer
  (firmware phase 3) will see them too; they are not a firmware bug.
- **The board's node (firmware phase 4):** it should answer these requests
  with its own address claim. That is correct behaviour, and a good test.
- **On a real boat bus:** do not run the PC node until #109 is fixed. On a
  bench bus with only our own devices, it is harmless.
