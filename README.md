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
| 2 | Sniffer: live decode from PCAN-USB, YD RAW logging | A real bus (board + transceiver, or two PCAN channels) | |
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

## Things to know about `nmea2000`

- **It remembers addresses.** `N2KDevice` saves its last claimed address and
  unique number in `%USERPROFILE%\.nmea2000\default.json` and starts from
  there next time. Every device that is not given its own
  `persistence_key` or `persistence_path` shares that one file. The demo
  gives each node its own temporary file.
- **ISO Requests from address 0.** About two seconds after connecting, the
  python-can client sends two ISO Requests (PGN 59904) with **source
  address 0**, even though no node has claimed 0 (the last two `18EAFF00`
  lines above). It does this to build its map of the network, and the
  python-can client does not let you turn it off. On a bench bus that is
  harmless. On a bus where a real device owns address 0 it would look like
  that device sent them. Watch for it in stage 2, and report it upstream if
  it matters.
- **Manufacturer code.** `N2KDevice` defaults to 999, which the library
  describes as a nonexistent manufacturer code. Keep that, or another code
  meant for experiments, and never use a real manufacturer's code.
- It writes a `parser.log` in the current folder (ignored by git).
