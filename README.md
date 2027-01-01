# n2k-pc-tools

Windows PC tools for NMEA 2000 bench work, alongside the STM32 firmware
[h723zg-n2k](https://github.com/CDGubel/h723zg-n2k):

- a **sniffer**: live decode from a PEAK PCAN-USB, logging in Yacht Devices
  RAW (the same format the board's sniffer will produce);
- a **test node**: an NMEA 2000 device on the PC;
- a **node checker**: PASS/FAIL checks of the board's address claim,
  product information, PGN list, NAKs, heartbeat and address-conflict
  handling;
- later, if still needed, a **GUI**.

Personal, non-commercial bench project. Not NMEA 2000 certified. Never
transmit on a bus with real boat equipment until the node logic is proven on
the bench.

## Quick start

You need:
- Windows;
- Python 3.13 or later;
- a USB to CAN adapter from the table under [Adapters](#adapters). The PEAK
  adapters need PEAK's Windows driver.

Install:

```
git clone https://github.com/CDGubel/n2k-pc-tools.git
cd n2k-pc-tools
py -3.13 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e .
```

For the sniffer window as well, install the optional `gui` extra (PySide6):

```
python -m pip install -e .[gui]
```

In each new terminal, activate the environment again with
`.venv\Scripts\Activate.ps1`. If PowerShell refuses to run it, first run
`Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` in that
window.

Then:

| To | Run | Needs |
|---|---|---|
| See it work with no hardware | `python scripts\sim_bus_demo.py` | Nothing. Ends with `RESULT: PASS` |
| See which adapters are plugged in | `python scripts\n2k_adapters.py` | Nothing. Opens no bus |
| Sniff CAN, CAN FD or NMEA 2000, with DBC decoding | `python scripts\can_sniff.py --adapter weact --n2k` (more under [Stage 4](#stage-4-step-1-the-sniffer-engine-and-can_sniffpy)) | An adapter on a bus, or `--replay` a log |
| Sniff in a window | `n2k-sniffer` (after installing `.[gui]`; more under [Stage 4, step 2a](#stage-4-step-2a-the-sniffer-window)) | An adapter on a bus, or a log to replay |
| Watch a bus | `python scripts\n2k_sniff.py --adapter weact` (add `--log captures\run.txt` to save it) | An adapter on a bus |
| Check the board | `python scripts\n2k_check_node.py --adapter pcan-fd --heartbeat --conflict` | The h723zg-n2k board on the bus. 8 PASS/FAIL checks, about 75 s |
| Be a node | `python scripts\n2k_node.py --adapter pcan-fd` | An adapter on a bus |
| CAN FD test | `python scripts\can_fd_test.py --adapter weact` | The board's CAN FD test build |
| Run the unit tests | `python -m pip install -e .[dev]`, then `python -m pytest` | Nothing |

Change `--adapter` to match yours. A CAN bus needs a 120 Ω terminator at
each end. To watch a sniffer and a checker together, run each one in its
own terminal, with a different adapter.

The rest of this README is a lab notebook: how each stage was built and the
measured results, dated.

## Built on

| Package | Licence | For |
|---|---|---|
| [`nmea2000`](https://github.com/tomer-w/nmea2000) (tomer-w) | Apache-2.0 | Decoding and encoding with the canboat database (Fast Packet included), `N2KDevice` (address claim, product info, heartbeat), `nmea2000-cli` |
| [`python-can`](https://python-can.readthedocs.io/) `[pcan,gs-usb]` | LGPL-3.0 | PCAN-USB and candleLight adapter access |
| [`gs_usb`](https://github.com/jxltom/gs_usb) (with `pyusb`) | MIT (`pyusb`: BSD) | candleLight adapters such as the WeAct USB to CAN V2 |
| [`libusb`](https://pypi.org/project/libusb/) | Zlib (the libusb-1.0 DLL it ships: LGPL-2.1) | The USB library `gs_usb` needs on Windows |
| [`cantools`](https://github.com/cantools/cantools) | MIT | DBC (and KCD, SYM, ARXML) decoding in the sniffer |
| [`PySide6`](https://doc.qt.io/qtforpython-6/) (Qt for Python), optional: `.[gui]` | LGPL-3.0 | The sniffer window |

## Set-up

Python 3.13 or later, as `pyproject.toml` requires. (`nmea2000` itself ships
one Windows wheel that works from 3.11, so no Rust compiler is needed.)

```
cd C:\Projects\Python_projects\n2k-pc-tools
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -e .
```

Check which adapters are plugged in (nothing is opened):

```
.venv\Scripts\python.exe scripts\n2k_adapters.py
```

It lists PEAK adapters (device ID, CAN FD or not, free or in use by another
program), candleLight adapters such as the WeAct, and other CAN adapters
these tools can't use, with their driver state on Windows. It ends with the
`--adapter` names and whether each is ready. On 2026-12-31:

```
PEAK:
  PCAN-USB FD, device ID 0, CAN FD, free  (--adapter pcan-fd)
candleLight:
  candleLight adapter, gs_usb index 0, serial 207333914C45500B2  (--adapter weact)
Other CAN adapters (these tools can't use them):
  ZLG USBCAN-I/II or a copy ("ZLG USBCAN"), USB 0471:1200, driver not working (Windows code 39), not supported here

--adapter names:
  pcan     PCAN-USB (device ID 255) not found
  pcan-fd  ready
  weact    ready
```

The ZLG board is a USBCAN-II-style adapter of unknown origin. Its Windows
driver doesn't load on Windows 11 (code 39), and these tools don't support
it. `--quick` skips the search for other adapters, which takes about 2 s.

When a script's `--adapter` isn't plugged in, or another program has it
open, the script says so and lists what it found, for example:

```
--adapter pcan: PCAN-USB (device ID 255) not found. Found: PCAN-USB FD, device ID 0, CAN FD, free  (--adapter pcan-fd); candleLight adapter, gs_usb index 0, serial 207333914C45500B2  (--adapter weact).
```

### Adapters

Every script takes `--adapter` (names in `src/n2k_tools/bench.py`):

| `--adapter` | Adapter | Default for |
|---|---|---|
| `pcan` | PEAK PCAN-USB, device ID 255. Optional: not on the bench since 2026-12-30 | |
| `pcan-fd` | PEAK PCAN-USB FD, device ID 0 (classic CAN, or CAN FD where a script asks for it) | `n2k_node.py`, `n2k_check_node.py` |
| `weact` | WeAct USB to CAN V2 with candleLight firmware, the first candleLight adapter found | `n2k_sniff.py`, `can_fd_test.py` |

With these defaults a node or checker and a sniffer run side by side, each on
its own adapter, without `--adapter`. Until 2026-12-30 the node and the
checker used the classic PCAN-USB and `n2k_sniff.py` the PCAN-USB FD; the
older runs below still show that.

PCANs are picked by device ID, so plug-in order does not matter. The WeAct
goes through `src/n2k_tools/candlelight.py`, a python-can interface
(`gs_usb_n2k`) built on python-can's `gs_usb`. It adds four things that
`gs_usb` lacks:

- it loads the libusb DLL, which Windows does not find on its own ("No backend available");
- it gives received frames the PC's time of day, not the adapter's own clock;
- it drops the adapter's echoes of the frames it sent itself;
- it works out the bit timing from the adapter's own limits. Its CAN clock is
  160 MHz, which python-can's generic timing search cannot handle ("No
  suitable bit timings found"). At 250 kbit/s: prescaler 16, 40 time quanta,
  sample point 87.5 %.

It also adds CAN FD, which python-can's `gs_usb` does not have (see "CAN FD
test" below).

The PCANs go through `src/n2k_tools/pcan.py`, the python-can interface
`pcan_n2k`. It is python-can's own `pcan` with one change: PEAK's status
messages are left out of the received frames. PCAN-Basic puts them in the
receive queue with a STATUS flag that python-can 4.6 ignores, so without this
they look like classic frames (ID 1 in the S5 run below). The scripts print
how many were left out, and the last one, at the end of a run. After pulling
this change, run `pip install -e .` again so python-can finds the new
interface.

Bench check (2026-12-30): the PCAN-USB FD listened for 5 s at 500 k / 2 M,
listen-only, while the board was running the classic 250 k build. With the bit
rates mismatched, nothing could decode and every frame showed up as errors,
the same with both interfaces. The point of the run was the status message:

| Interface | Board frames | Error frames | "Other" frames | Status messages left out |
|---|---|---|---|---|
| `pcan` (python-can's own) | 0 | 8,129 | 1 | not tracked |
| `pcan_n2k` | 0 | 8,125 | 0 | 1 |

`can_fd_test.py` on the same mismatched bus also printed
`PEAK status messages (not frames, left out): 1, last: PEAK status ID 00000001 data [00 00 00 00]`
and no "other" frame. The classic path through `pcan_n2k` works:
`n2k_check_node.py --adapter pcan-fd` against the board gave
`RESULT PASS: 6 passed, 0 failed`. A full CAN FD test through `pcan_n2k`, with
the board on the CAN FD build, hasn't been run yet.

`n2k_sniff.py --listen-only` works on the PCANs only. The newer `can_sniff.py`
is listen-only by default on every adapter, the WeAct included.

## Stage plan

| Stage | What | Needs | Status |
|---|---|---|---|
| 1 | Install; decode frames offline; simulated two-node bus | Nothing | **done** (2026-11-28) |
| 2 | Sniffer: live decode from PCAN-USB, YD RAW logging | A real bus (board + transceiver, or two PCAN channels) | **working** on two PCANs (2026-11-28) |
| 3 | Node checker: PASS/FAIL checks of a node from the PC | Board at phase 4 on a real bus | **working** against the PC node (2026-11-28) and against the board (2026-12-06 on a PCAN-USB, 2026-12-25 on a WeAct, 2026-12-27 on a PCAN-USB FD with the WeAct sniffing) |
| 4 | GUI: a sniffer for CAN, CAN FD and NMEA 2000 with DBC decoding, then more | Stages 2 and 3 | **step 1 working** (2026-12-30): the engine and `can_sniff.py`. **step 2a working** (2026-12-31): the window with the per-ID table, checked on the bench. **step 2b-1 working** (2026-12-31): the messages tree and the frames list, checked on the bench |
| - | CAN FD test (not NMEA 2000): 500 kbit/s / 2 Mbit/s against the board's `CAN_FD_TEST` build | Board with the FD build, WeAct | **working** on the WeAct and the PCAN-USB FD (2026-12-26) |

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

Output with nmea2000 2026.11.4, 2026-11-29 (product-information frames left
out):

```
Starting two nodes that both want address 100 ...
  sniffer | 11:10:44.411 R 18EAFFFE 00 EE 00   (PGN 59904, src 254)
  sniffer | 11:10:44.412 R 18EAFFFE 00 EE 00   (PGN 59904, src 254)
  sniffer | 11:10:45.427 R 18EEFF64 01 00 C0 FF 00 82 33 C0   (PGN 60928, src 100)
  sniffer | 11:10:45.427 R 18EEFF64 02 00 C0 FF 00 82 33 C0   (PGN 60928, src 100)
  sniffer | 11:10:45.427 R 18EEFF64 01 00 C0 FF 00 82 33 C0   (PGN 60928, src 100)
  sniffer | 11:10:45.427 R 18EEFF65 02 00 C0 FF 00 82 33 C0   (PGN 60928, src 101)
Node A claimed address 100, node B claimed address 101
Node A sends Vessel Heading (PGN 127250) ...
  sniffer | 11:10:46.197 R 09F11264 01 5C 3D FF 7F FF 7F FC   (PGN 127250, src 100)
Node B received PGN 127250 'Vessel Heading' from address 100: {'heading': 1.5708, 'reference': 'True'}
RESULT: PASS
```

With 2026.11.3 the same run also showed ISO Requests from address 0 after
the heading (`18EAFF00 00 EE 00`, issue #109 below). 2026.11.4 no longer
sends them.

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

### Results (2026-11-28, one terminator, nmea2000 2026.11.3)

Measured with nmea2000 2026.11.3. The three ISO Requests from address 0 in
it (issue #109) are gone with 2026.11.4: see the next section.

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

### Again with nmea2000 2026.11.4 (2026-11-29, one terminator)

Same set-up and commands (sniffer started first, node for 30 s). Start of
the sniffer output:

```
12:27:17.262  254 -> all  P6  PGN  59904 ISO Request                   pgn=60928
12:27:18.277  100 -> all  P6  PGN  60928 ISO Address Claim             uniqueNumber=1, deviceInstanceLower=0, deviceInstanceUpper=0, deviceFunction=PC Gateway
12:27:18.549  100 -> all  P6  PGN 126996 Product Information           nmea2000Version=1.3, productCode=667, modelId=n2k-pc-tools test node, softwareVersionCode=n2k-pc-tools 0.1.0
12:27:18.549  100 -> all  P2  PGN 127250 Vessel Heading                sid=0, heading=0 rad, reference=True
12:27:18.550  100 -> all  P5  PGN 130312 Temperature                   sid=0, instance=0, source=Sea Temperature, actualTemperature=293.2 K
```

End of the output:

```
sniffer: 67 frames, 48 messages, 0 error frames in 90.8 s; adapter status 0x0 (OK)
  PGN  59904 from 254: 1
  PGN  60928 from 100: 1
  PGN 126996 from 100: 1
  PGN 127250 from 100: 30
  PGN 130312 from 100: 15
```

67 frames: the same as before less the three ISO Requests from address 0.
The node printed no bus errors.

Both scripts must run at the same time, in two windows: start the sniffer,
leave it running, then start the node. The sniffer is the node's only
partner on this bus. Without it nothing acknowledges the node's frames, and
the node prints "Bus error: an error counter reached the 'heavy'/'warning'
limit" every second.

## Stage 3: the node checker

`scripts/n2k_check_node.py` checks a node from the PC and prints PASS or FAIL
for each check. It is made for the STM32 node (firmware phase 4), and works
on any node. It sends raw frames through python-can, not through
`N2KDevice`, so it controls every frame it sends: which address its requests
come from, and the NAME it claims with.

| # | Check |
|---|---|
| 1 | The target answers a request for Address Claim. Picked by NAME (manufacturer 2046 and `--unique`, default 2 = the board) or by `--address` |
| 2 | Nobody contests the checker's own address (90, or the next one not heard on the bus) |
| 3 | Product Information (126996): requested, reassembled from Fast Packet, 134 bytes; its fields are printed |
| 4 | The transmit PGN list (126464) contains `--expect-pgn` (default 127250) |
| 5 | A request for a PGN the node does not send (`--nak-pgn`, default 129025) gets a NAK (59392) |
| 6 | `--expect-pgn` arrives about once a second, with the SID counting up |
| 7 | (`--heartbeat`) A heartbeat (126993) within 65 s |
| 8 | (`--conflict`) The checker claims the node's address; the node must move to another one. Always last |

The checker's NAME (unique number 10, `TESTER_UNIQUE_NUMBER` in `bench.py`)
has the arbitrary-address-capable bit at 0. That makes it lower than the
NAME of any node with the bit at 1 (both libraries set it), so the checker
wins every address contest. Bench use only.

Against the board, once it is on the bus (checker on the PCAN-USB):

```
.venv\Scripts\python.exe scripts\n2k_check_node.py --heartbeat --conflict --log captures\check_board.txt
```

Against the PC node, which already uses the PCAN-USB (checker on the
PCAN-USB FD):

```
.venv\Scripts\python.exe scripts\n2k_node.py --duration 110
.venv\Scripts\python.exe scripts\n2k_check_node.py --adapter pcan-fd --unique 1 --heartbeat --conflict --log captures\check_pc_node.txt
```

The exit code is 0 when every check passes, 1 otherwise. `-v` prints every
frame.

### Results against the PC node (2026-11-28, two PCANs, one terminator)

First run, on a python-can `virtual` bus against an `N2KDevice`: 7 passed,
1 failed. Check 4 failed because `N2KDevice` lists only its
network-management PGNs unless `transmit_pgns` is given. `n2k_node.py` now
passes `transmit_pgns=[127250, 130312]`.

Then on the real bus, `n2k_node.py` on the PCAN-USB, the checker on the
PCAN-USB FD:

```
Answers to the request from address 254: [100]
Checker claimed address 90, NAME 0x40328200FFC0000A (unique 10, manufacturer 2046, function 130, class 25, instance 0)
Nodes on the bus (1):
  100  0xC0338200FFC00001 (unique 1, manufacturer 2046, function 130, class 25, instance 0)
[PASS] 1 target found (manufacturer 2046, unique number 1): address 100
[PASS] 2 checker address not contested
      length               134
      n2k_version          1300
      product_code         667
      model_id             n2k-pc-tools test node
      software_version     n2k-pc-tools 0.1.0
      model_version        0.1
      serial_code          1
      certification_level  0
      load_equivalency     1
[PASS] 3 Product Information (126996): 134 bytes, model 'n2k-pc-tools test node'
      transmit list [59392, 59904, 60928, 126208, 126464, 126993, 126996, 126998, 127250, 130312]
      receive list  [59904, 60928, 126208]
[PASS] 4 transmit list (126464) contains 127250
[PASS] 5 NAK (59392) for a request for 129025: answers [(1, 129025)]
Listening 5 s for PGN 127250 from 100 ...
[PASS] 6 PGN 127250 about once a second, SID counting up: 5 in 5 s, SIDs [8, 9, 10, 11, 12]
      headings (deg) [80.0, 90.0, 100.0, 110.0, 120.0]
Waiting up to 65 s for a heartbeat ...
[PASS] 7 heartbeat (126993): interval 60000 ms
Checker claims the node's address 100 with its lower NAME ...
[PASS] 8 node moves to a new address after losing a conflict: claimed 101

RESULT PASS: 8 passed, 0 failed
```

The "answer" from 100 to the request from 254 was not an answer. The node
had started 5 s earlier, alone on the bus. With no other adapter active,
nothing acknowledged its frames, so they waited in its adapter (the node
printed "an error counter reached the 'heavy'/'warning' limit" six times).
When the checker opened the second adapter, they all went out within 16 ms:
the node's own start-up request, its claim, its Product Information and the
first headings. The node answered only the request from address 90 (see the
next section). To avoid the burst, start `n2k_sniff.py` before the node.

### Again with nmea2000 2026.11.4 (2026-11-29, two PCANs, one terminator)

Same commands (node for 110 s, then the checker on the PCAN-USB FD):

```
Answers to the request from address 254: [100]
Checker claimed address 90, NAME 0x40328200FFC0000A (unique 10, manufacturer 2046, function 130, class 25, instance 0)
Nodes on the bus (1):
  100  0xC0338200FFC00001 (unique 1, manufacturer 2046, function 130, class 25, instance 0)
[PASS] 1 target found (manufacturer 2046, unique number 1): address 100
[PASS] 2 checker address not contested
[PASS] 3 Product Information (126996): 134 bytes, model 'n2k-pc-tools test node'
[PASS] 4 transmit list (126464) contains 127250
[PASS] 5 NAK (59392) for a request for 129025: answers [(1, 129025)]
[PASS] 6 PGN 127250 about once a second, SID counting up: 5 in 5 s, SIDs [18, 19, 20, 21, 22]
[PASS] 7 heartbeat (126993): interval 60000 ms
[PASS] 8 node moves to a new address after losing a conflict: claimed 101

RESULT PASS: 8 passed, 0 failed
```

The Product Information fields and PGN lists were the same as above. The
"answer" from 100 to the request from 254 was again the node's own start-up
traffic: the node printed "Bus error" every second until about SID 15, when
the checker opened the second adapter, and none after.

The node crashed after check 8, at SID 59:
`RuntimeError: Device has not claimed an address yet`. After losing address
100 to the checker, `N2KDevice` takes about 250 ms to claim a new one (101
here), and `send()` raises an error in between; a heading send fell into
that gap (on 2026-11-28 none did). Not a library change: 2026.11.3 does the
same. `n2k_node.py` now waits for the new address before sending. Re-run on
the PCANs with the fix (checker again 8 passed, 0 failed), the node printed:

```
  node tx | PGN 127250 Vessel Heading 230 deg  (SID 59)
node: lost its address, claiming a new one ...
node: address 101 claimed
  node tx | PGN 127250 Vessel Heading 240 deg  (SID 60)
```

and ran on to the end (`node: done, 110 heading frames sent`). Its "Bus
error" lines after check 8 are expected: the checker has exited, so the
node is alone on the bus again.

The same day, a 110 s run of the node with the sniffer (no checker) showed
188 frames, 0 error frames, a heartbeat 60 s after the claim, and no
requests from address 0.

### Results against the board (2026-12-25, WeAct USB to CAN V2)

Bus: the board (h723zg-n2k built with `CAN_TRANSCEIVER=ON`, MikroE CAN FD
Click with a TLE9252V) and a WeAct USB to CAN V2 with candleLight firmware
("Candlelight 2.5 - WeAct Studio v2"), DE-9 to DE-9. Each board has a 120 ohm
terminator; measured with the power off: 120 ohm on each board alone, 60 ohm
with both joined. One adapter, so the scripts ran one after the other.

The board had been running alone for about 1.5 hours before the sniffer
opened the WeAct. Until then nobody acknowledged its frames: its status line
showed `TEC 128` (error passive) and the 16-frame transmit queue full.

Sniffer:

```
.venv\Scripts\python.exe scripts\n2k_sniff.py --adapter weact --log captures\weact1.txt
sniffer: WeAct USB to CAN V2 (candleLight, gs_usb index 0), 250000 bit/s, normal mode (acknowledging), logging to captures\weact1.txt
13:27:48.192   22 -> all  P6  PGN  60928 ISO Address Claim             uniqueNumber=2, deviceInstanceLower=0, deviceInstanceUpper=0, deviceFunction=PC Gateway
13:27:48.193   22 -> all  P2  PGN 127250 Vessel Heading                sid=0, heading=0 rad, reference=True
...
13:27:48.198   22 -> all  P7  PGN 126993 Heartbeat                     dataTransmitOffset=60 s, sequenceCounter=0
...
13:27:48.366   22 -> all  P2  PGN 127250 Vessel Heading                sid=52, heading=0.9076 rad, reference=True
13:27:48.535   22 -> all  P2  PGN 127250 Vessel Heading                sid=125, heading=5.079 rad, reference=True
13:27:49.536   22 -> all  P2  PGN 127250 Vessel Heading                sid=126, heading=5.096 rad, reference=True
...
13:28:04.548   22 -> all  P2  PGN 127250 Vessel Heading                sid=141, heading=5.358 rad, reference=True

sniffer: 72 frames, 72 messages, 0 error frames in 17.4 s
  PGN  60928 from  22: 1
  PGN 126993 from  22: 1
  PGN 127250 from  22: 70
```

The first 0.2 s is the board's backlog: its start-up address claim and
heartbeat and SIDs 0 to 52, all at once, then a jump to SID 125 and one
heading a second from there. Frames with SIDs 53 to 124 never reached the
bus; unconfirmed: the firmware library's send buffer was full and dropped
them while nobody acknowledged.

Checker:

```
.venv\Scripts\python.exe scripts\n2k_check_node.py --adapter weact --heartbeat --conflict --log captures\check_weact.txt
checker: WeAct USB to CAN V2 (candleLight, gs_usb index 0), 250000 bit/s, logging to captures\check_weact.txt
Answers to the request from address 254: [22]
Checker claimed address 90, NAME 0x40328200FFC0000A (unique 10, manufacturer 2046, function 130, class 25, instance 0)
Nodes on the bus (1):
   22  0xC0328200FFC00002 (unique 2, manufacturer 2046, function 130, class 25, instance 0)
[PASS] 1 target found (manufacturer 2046, unique number 2): address 22
[PASS] 2 checker address not contested
      length               134
      n2k_version          2101
      product_code         1
      model_id             h723zg-n2k test node
      software_version     0.1.0 Dec  6 2026
      model_version        Nucleo-H723ZG
      serial_code          H723-0001
      certification_level  0
      load_equivalency     1
[PASS] 3 Product Information (126996): 134 bytes, model 'h723zg-n2k test node'
      transmit list [59392, 59904, 60160, 60416, 60928, 126208, 126464, 126993, 126996, 126998, 127250]
      receive list  [59392, 59904, 60160, 60416, 60928, 65240, 126208, 127250]
[PASS] 4 transmit list (126464) contains 127250
[PASS] 5 NAK (59392) for a request for 129025: answers [(1, 129025)]
Listening 5 s for PGN 127250 from 22 ...
[PASS] 6 PGN 127250 about once a second, SID counting up: 5 in 5 s, SIDs [29, 30, 31, 32, 33]
      headings (deg) [88.0, 89.0, 90.0, 91.0, 92.0]
Waiting up to 65 s for a heartbeat ...
[PASS] 7 heartbeat (126993): interval 60000 ms
Checker claims the node's address 22 with its lower NAME ...
[PASS] 8 node moves to a new address after losing a conflict: claimed 23

RESULT PASS: 8 passed, 0 failed
```

Check 2 passing also shows the echo filter works: the checker did not take
its own Address Claim, handed back by the adapter, for another device's.
The same checker passed 8/8 against the board on a PCAN-USB on 2026-12-06
(h723zg-n2k, `docs/n2k-bring-up-notes.md`, Phase 2).

### Three devices on the bus (2026-12-27, WeAct sniffing, PCAN-USB FD checking)

Same bus as the CAN FD runs: the board + Click, the WeAct and the PCAN-USB
FD on a Y cable, about 65 ohm. The board ran the NMEA 2000 build
(`CAN_TRANSCEIVER=ON`, FDCAN1 at 80 MHz), flashed about 12 s before the
sniffer opened. For the first time two adapters were open at once, both in
normal (acknowledging) mode, in two windows:

```
Window 1:  .venv\Scripts\python.exe scripts\n2k_sniff.py --adapter weact --log captures\three_node.txt
Window 2:  .venv\Scripts\python.exe scripts\n2k_check_node.py --adapter pcan-fd --heartbeat --conflict
```

The checker passed 8/8 on the PCAN-USB FD, with the same output as on
2026-12-25 apart from the build date, SIDs and headings:

```
[PASS] 6 PGN 127250 about once a second, SID counting up: 5 in 5 s, SIDs [32, 33, 34, 35, 36]
...
[PASS] 8 node moves to a new address after losing a conflict: claimed 23

RESULT PASS: 8 passed, 0 failed
```

The sniffer's log, `captures\three_node.txt`, has 144 frames over 89 s:

- the board's backlog (address claim, heading SIDs 0 to 11, heartbeat)
  within 5 ms of the WeAct opening;
- then one heading a second, 101 in all, SIDs 0 to 100, none missing;
- every frame of the checker's run: its claim of 90, its requests, the
  board's answers;
- the conflict: the checker's claim of 22 at 12:12:13.642, the board's
  claim of 23 at 12:12:13.649, and headings from 23 straight after.

The board's console (COM10) matches the log frame for frame:
`tx full 0, fifo lost 0, queue full 0` throughout, and TEC down from 128 to
0 once the adapters acknowledged. Its heartbeats went out exactly 60 s
apart. They are 58 s apart in the sniffer log only because the first one
waited in the board's queue until the WeAct opened.

The sniffer's summary line was not recorded. YD RAW holds only data frames,
so the log does not show the error-frame count. The full checker output, a
timeline of the log and the console lines are in h723zg-n2k,
`docs/n2k-bring-up-notes.md`, "Classic NMEA 2000 run with three devices on
the bus".

## CAN FD test

Not NMEA 2000, which is classic CAN only. A hardware test of the board,
the Click, the cable and the PC adapter at CAN FD rates, against the
board's `CAN_FD_TEST` build (h723zg-n2k, developer guide section 8).

| | Arbitration | Data |
|---|---|---|
| Bit rate | 500 kbit/s | 2 Mbit/s |
| Sample point | 87.5 % | 75 % |

Frames: 64 bytes, extended IDs, bit rate switching. Bytes 0..3 are a counter,
byte i is counter + i (modulo 256), so every byte can be checked.

| ID | Sent by |
|---|---|
| `0x00FD0016` | the board, once a second |
| `0x00FD0032` | the PC (`scripts/can_fd_test.py`), every 0.2 s |
| `0x00FD0116` | the board: each PC frame sent back unchanged |

`scripts/can_fd_test.py` checks every board frame and every echo, and ends
with three PASS/FAIL checks: board frames intact, every PC frame echoed
intact, no error frames.

```
.venv\Scripts\python.exe scripts\can_fd_test.py --probe
.venv\Scripts\python.exe scripts\can_fd_test.py --adapter weact --duration 20
```

`--probe` only reads the WeAct's FD limits and prints the timing it would
use; it does not start CAN.

**CAN FD on the WeAct.** python-can's `gs_usb` interface and the `gs_usb`
package are classic CAN only (the package has its FD flag commented out).
`candlelight.py` does the FD part itself, following the Linux `gs_usb`
driver and the candleLight firmware source:

- control request 11 (BT_CONST_EXT) gives the data-phase limits;
- request 1 sets the arbitration timing, request 10 the data timing;
- the channel starts with mode flag FD (bit 8), without hardware timestamps;
- a frame on USB is a 12-byte header and 8 (classic) or 64 (FD) data bytes,
  with flags FD, BRS and ESI. Received frames have echo ID 0xFFFFFFFF;
  others are echoes of frames sent here, and are dropped.

`tests/test_candlelight.py` checks the timing and the frame layout without
hardware (`pytest`).

The WeAct's transmitter delay compensation is left to its firmware; this
code does not set it. The PCAN-USB FD (`--adapter pcan-fd`) uses the board's
own timing through python-can (`PCAN_FD_TIMING` in `bench.py`).

Only on the bench: never on a bus with real equipment, and never with a
classic-only device on the bus, which would destroy the FD frames with error
frames.

### Results against the board (2026-12-26, WeAct USB to CAN V2)

Bus: board (h723zg-n2k, `CAN_FD_TEST=ON`, `CAN_TRANSCEIVER=ON`) with the
CAN FD Click, and the WeAct; 120 Ω at each end.

```
python scripts\can_fd_test.py --probe
Candlelight 2.5 - WeAct Studio v2 (<DEVICE ID 1d50:606f on Bus 002 Address 014>)
  feature 0x0004E53B: CAN FD yes, BT_CONST_EXT yes
  arbitration limits: clock 160000000 Hz, brp 1..512, tseg1 1..256, tseg2 1..128, sjw <= 128
  arbitration 500000 bit/s: prescaler 8 | 1 + 34 + 5 = 40 tq | sample point 87.5 % | SJW 4
  data limits: clock 160000000 Hz, brp 1..32, tseg1 1..32, tseg2 1..16, sjw <= 16
  data 2000000 bit/s: prescaler 2 | 1 + 29 + 10 = 40 tq | sample point 75.0 % | SJW 10
```

The board was reset a few seconds before the run:

```
python scripts\can_fd_test.py --adapter weact --duration 20
can_fd_test: WeAct USB to CAN V2 (candleLight, gs_usb index 0), 500000 bit/s arbitration, 2000000 bit/s data
  arbitration: prescaler 8 | 1 + 34 + 5 = 40 tq | sample point 87.5 % | SJW 4
  data: prescaler 2 | 1 + 29 + 10 = 40 tq | sample point 75.0 % | SJW 10
board 00FD0016 [64] FD BRS ESI #1 data ok
board 00FD0016 [64] FD BRS #2 data ok
...
board 00FD0016 [64] FD BRS #25 data ok

[PASS] 1 board frames: FD, BRS, 64 bytes, data ok, about 1 per second: 25 good, 0 bad in 20 s, counters [1]..[25], gaps 0
[PASS] 2 every PC frame echoed back intact (FD, BRS, 64 bytes): sent 98, echoed 98, missing 0, bad 0, send failed 0, round trip median 5.7 ms, max 10.4 ms
[PASS] 3 no error frames and no other frames: error frames 0, other frames 0

RESULT PASS: 3 passed, 0 failed
```

- The board's timing differs in tq (80 and 20 tq per bit at 25 ns) but has
  the same bit rates and sample points; that is what has to match.
- Frame #1 carried ESI: the board was error passive (TEC 128 from sending
  with nobody acknowledging) when it sent it. From #2 on, without ESI.
- 25 frames in 20 s: the frames queued on the board before the WeAct was
  opened went out at the start.
- Round trip 5.7 ms median: unconfirmed, mostly USB and the board printing
  its `fd R` line before it sends the echo.

### Three devices on the bus (2026-12-26, PCAN-USB FD and WeAct)

A Y cable added the PCAN-USB FD: board + Click, WeAct, PCAN-USB FD. CANH to
CANL with everything unplugged: about 65 Ω (two terminators; the rest
unconfirmed, contacts and leads). Each run used one adapter; the other was
connected but not opened, so it stayed off the bus. Board reset a few
seconds before each run. Only the end of each output was captured.

PCAN-USB FD (`--adapter pcan-fd`, the board's timing), first run of this
path:

```
[PASS] 1 board frames: FD, BRS, 64 bytes, data ok, about 1 per second: 23 good, 0 bad in 20 s, counters [1]..[23], gaps 0
[PASS] 2 every PC frame echoed back intact (FD, BRS, 64 bytes): sent 98, echoed 98, missing 0, bad 0, send failed 0, round trip median 5.7 ms, max 11.7 ms
[PASS] 3 no error frames and no other frames: error frames 0, other frames 0

RESULT PASS: 3 passed, 0 failed
```

WeAct again (`--adapter weact`), the PCAN-USB FD idle:

```
[PASS] 1 board frames: FD, BRS, 64 bytes, data ok, about 1 per second: 23 good, 0 bad in 20 s, counters [1]..[23], gaps 0
[PASS] 2 every PC frame echoed back intact (FD, BRS, 64 bytes): sent 98, echoed 98, missing 0, bad 0, send failed 0, round trip median 5.7 ms, max 7.9 ms
[PASS] 3 no error frames and no other frames: error frames 0, other frames 0

RESULT PASS: 3 passed, 0 failed
```

## Stage 4, step 1: the sniffer engine and `can_sniff.py`

The GUI will be a sniffer first: CAN, CAN FD and NMEA 2000, with DBC
decoding, on Windows now and Linux later. Step 1 is everything except the
window: `src/n2k_tools/sniff/`, and a command-line sniffer on top of it.

| Module | Does |
|---|---|
| `frame.py` | One frame, the same whatever adapter or log it came from: ID (11 or 29 bit), FD, BRS, ESI, up to 64 bytes, error frames |
| `bus.py` | Opens any adapter, classic or CAN FD, at any bit rate. **Listen-only by default** |
| `decode.py` | DBC decoding with [`cantools`](https://github.com/cantools/cantools) (also KCD, SYM, ARXML), then NMEA 2000 with `nmea2000`, Fast Packet included. Anything else is shown raw |
| `logs.py` | Writes and reads candump `.log` (CAN and CAN FD, the Linux format) and YD RAW (NMEA 2000) |
| `engine.py` | Reads the bus in a background thread, decodes, and keeps a table per ID and per message (count, rate, latest values). It never sends a frame |

`can_sniff.py` never sends either. Listen-only means the adapter doesn't
acknowledge frames. That suits a bus where another node acknowledges, such
as the three-device bench or a real boat bus. With only the board and one
adapter, add `--normal`: otherwise the board's frames go unacknowledged and
it goes error passive.

| To | Run |
|---|---|
| NMEA 2000 on the WeAct, logged to YD RAW | `python scripts\can_sniff.py --adapter weact --n2k --log captures\n2k.txt` |
| The board's CAN FD test on the PCAN-USB FD, with its DBC, logged to candump | `python scripts\can_sniff.py --adapter pcan-fd --fd --dbc dbc\h723zg_fd_test.dbc --log captures\fd.log` |
| Other bit rates | add `--bitrate 500000` (and `--data-bitrate 4000000` with `--fd`) |
| Replay a log, no adapter | `python scripts\can_sniff.py --replay captures\fd.log --dbc dbc\h723zg_fd_test.dbc` (`--speed 1` for real time) |
| On Linux (not yet tried) | `--adapter socketcan:can0`. The bit rates and listen-only are set with `ip link`; the sniffer prints the command |

Each frame prints on one line, decoded where possible. At the end comes a
table per ID (count, rate) and per message (latest values).

`dbc/h723zg_fd_test.dbc` describes the board's CAN FD test frames, written
for this project. Other DBC files are often someone else's, so
`.gitignore` keeps any other `.dbc` out of the repo. `tests/test_sniff_decode.py`
can check the decoder against a DBC of your own, without adding it: set
`N2K_TEST_DBC` to its path and run `python -m pytest`.

### Bench results (2026-12-30)

Bus: the board (h723zg-n2k) + Click, the WeAct and the PCAN-USB FD on the Y
cable. The sniffer always ran on the WeAct.

**S1, the WeAct listen-only, nobody else acknowledging.** Board on its NMEA
2000 build, PCAN-USB FD connected but not opened:
`can_sniff.py --adapter weact --n2k --duration 30`.

```
14:43:29.148  18EEFF16            [ 8]  PGN 60928 ISO Address Claim  22 -> all P6  uniqueNumber=2, ...
14:43:29.148  18EEFF16            [ 8]  PGN 60928 ISO Address Claim  22 -> all P6  uniqueNumber=2, ...
...   (the same frame, about every 0.6 ms)

sniffer: 39788 frames (0 FD), 39788 decoded messages, 0 not decoded, 0 error frames, 0 with problems, in 25.4 s
```

The board's console at the same time:

```
n2k | address 22 | can tx 16 rx 0, tx full 234476, fifo lost 0, queue full 0 | TEC 128 REC 0 bus-off 0 | ...
n2k | address 22 | can tx 16 rx 0, tx full 244454, fifo lost 0, queue full 0 | TEC 128 REC 0 bus-off 0 | ...
```

- The board's first frame never got an acknowledgement: `can tx` stays at 16
  (its transmit queue) and TEC at 128. That shows the listen-only WeAct sent
  no acknowledgement.
- Its CAN controller resent that one frame about 1,570 times a second, the
  bus fully busy. The WeAct received every resend as a whole frame.
  Unconfirmed: an error-passive sender flags the missing acknowledgement with
  recessive bits, which a listener doesn't see.
- The sniffer kept up with that rate, with nothing lost.

**S2, the WeAct in normal mode.** `can_sniff.py --adapter weact --n2k --normal --duration 30`,
right after S1:

```
14:46:40.723  18EEFF16            [ 8]  PGN 60928 ISO Address Claim  22 -> all P6  uniqueNumber=2, ...
14:46:40.724  18EEFF16            [ 8]  PGN 60928 ISO Address Claim  22 -> all P6  uniqueNumber=2, ...
14:46:40.724  09F11216            [ 8]  PGN 127250 Vessel Heading  22 -> all P2  sid=0, heading=0 rad, reference=True
...
14:46:40.901  09F11216            [ 8]  PGN 127250 Vessel Heading  22 -> all P2  sid=52, heading=0.9076 rad, reference=True
14:46:41.274  09F11216            [ 8]  PGN 127250 Vessel Heading  22 -> all P2  sid=106, heading=6.2657 rad, reference=True
14:46:42.274  09F11216            [ 8]  PGN 127250 Vessel Heading  22 -> all P2  sid=107, heading=0 rad, reference=True
...
14:46:51.442  1DF01116            [ 8]  PGN 126993 Heartbeat  22 -> all P7  dataTransmitOffset=60 s, sequenceCounter=6
```

As soon as the WeAct acknowledged, the board's backlog went out: SIDs 0 to
52 and a heartbeat (sequence 0). Then one heading a second. SIDs 53 to 105
and heartbeats 1 to 5 never reached the bus. Unconfirmed: the firmware's
NMEA 2000 library dropped them while its send buffer was full. That's a
board matter, the same as on 2026-12-25.

**S3, the WeAct listen-only while the PCAN-USB FD acknowledges.**
`n2k_sniff.py --adapter pcan-fd` in one window, and in a second
`can_sniff.py --adapter weact --n2k --log captures\s3.txt --duration 30`.
The log, replayed:

```
sniffer: 31 frames (0 FD), 31 decoded messages, 0 not decoded, 0 error frames, 0 with problems, in 0.0 s
  per ID:
    09F11216                30 frames    1.0/s  PGN 127250 Vessel Heading
    1DF01116                 1 frames        -  PGN 126993 Heartbeat
```

SIDs 124 to 153, none missing. This is how the sniffer is meant to run on a
bus with other nodes.

**S5, CAN FD with the DBC.** The board on its `CAN_FD_TEST` build.
`can_fd_test.py --adapter pcan-fd --duration 30` in one window, and in a
second, listen-only:
`can_sniff.py --adapter weact --fd --dbc dbc\h723zg_fd_test.dbc --log captures\s5.log --duration 25`.

```
15:37:26.491  00FD0032 FD BRS     [64]  FdTestPc  Counter=14, Byte4=18, Byte5=19, Byte63=77
15:37:26.496  00FD0116 FD BRS     [64]  FdTestEcho  Counter=14, Byte4=18, Byte5=19, Byte63=77
15:37:26.500  00FD0016 FD BRS     [64]  FdTestBoard  Counter=12, Byte4=16, Byte5=17, Byte63=75
...
log: 276 frames written to captures\s5.log

sniffer: 276 frames (276 FD), 276 decoded messages, 0 not decoded, 0 error frames, 0 with problems, in 25.3 s
  per ID:
    00FD0016 FD BRS         25 frames    1.0/s  FdTestBoard
    00FD0032 FD BRS        126 frames    5.0/s  FdTestPc
    00FD0116 FD BRS        125 frames    5.0/s  FdTestEcho
  per message (latest values):
    dbc 00FD0016 FdTestBoard             25  Counter=36, Byte4=40, Byte5=41, Byte63=99
    dbc 00FD0032 FdTestPc               126  Counter=136, Byte4=140, Byte5=141, Byte63=199
    dbc 00FD0116 FdTestEcho             125  Counter=135, Byte4=139, Byte5=140, Byte63=198
```

`can_fd_test.py` on the PCAN-USB FD at the same time:

```
other 00000001 [4] classic #0
board 00FD0016 [64] FD BRS ESI #1 data ok
...
[PASS] 1 board frames: FD, BRS, 64 bytes, data ok, about 1 per second: 38 good, 0 bad in 30 s, counters [1]..[38], gaps 0
[PASS] 2 every PC frame echoed back intact (FD, BRS, 64 bytes): sent 148, echoed 148, missing 0, bad 0, send failed 0, round trip median 6.7 ms, max 31.3 ms
[FAIL] 3 no error frames and no other frames: error frames 0, other frames 1

RESULT FAIL: 2 passed, 1 failed
```

- Every signal matches the pattern: Byte4 = Counter + 4 and Byte63 =
  Counter + 63, modulo 256.
- The "other" frame (classic, ID 1, 4 zero bytes, at the start) was most
  likely a PEAK status message, not CAN traffic. PCAN-Basic marks those with
  a STATUS flag that python-can ignores, so it arrives looking like a frame.
  The listen-only WeAct saw nothing like it on the bus. The A/B check under
  "Adapters" later saw the same message (ID 1, four zero bytes) flagged as
  a status message. Since
  then `pcan.py` leaves status messages out of the frames (see "Adapters"
  above); the full CAN FD test hasn't been rerun with it yet.
- Two echoes took 29 ms and 19 ms (15:37:34.520 and 15:37:44.510), exactly
  10 s apart, as are the board's status lines. Unconfirmed: printing them
  delays the echo.

**S6, replaying the S5 log.** `can_sniff.py --replay captures\s5.log --dbc dbc\h723zg_fd_test.dbc --quiet`
gave the same summary as S5, all of it: 276 frames, the same rows and
latest values. The candump `.log` keeps CAN FD frames whole.

## Stage 4, step 2a: the sniffer window

A desktop window on the step 1 engine, PySide6 (Qt). Like `can_sniff.py`, it
never sends a frame. Start it with `n2k-sniffer` (or
`python -m n2k_tools.gui.app`) after `pip install -e .[gui]`.

What 2a has:

- **Connection bar.**
  - The adapter list comes from the same detection as `n2k_adapters.py`;
    adapters that aren't plugged in, or are in use, are listed but greyed
    out. **Refresh** looks again, and so does a Start that finds the adapter
    gone or in use.
  - Classic or FD, the bit rate and, for FD, the data bit rate.
  - **Listen-only** is on by default. Turning it off asks first ("Bench
    only"), and the status bar then shows an orange `ACK ON, bench only`.
  - **NMEA 2000** decoding, on by default. **DBC…** loads DBC (or KCD, SYM,
    ARXML) files, also while running: frames decode with them from the next
    one on. Turning NMEA 2000 off, or changing the DBC files, clears the
    names the old decoders gave at once.
  - **Start / Stop** a live bus. **Open log…** replays a candump `.log` or YD
    RAW file at 1×, 2×, 10× or as fast as possible. **Clear** empties the
    table and the counters.
- **Per-ID table**: ID, flags, length, count, rate, decoded name, and the
  latest data. Bytes that changed since the frame before are bold on a yellow
  background that fades out over 1 s, so the bytes carrying a signal stand
  out. A row's rate shows `-` once its sender has been quiet for 3 of its
  intervals (at least 2 s): after Stop, or when a node stops sending. In a
  replay this goes by the log's clock, so the rates at the end of the log
  stay; rows from a live run before the replay show `-`.
- **Status bar**: the bus set-up, frames per second, total frames, error
  frames (red when not 0), the estimated bus load, and events the display
  dropped (if any). On Stop it adds the PEAK status-message line, if there
  were any.

Bus load is estimated from each frame's length in bits, without stuff bits
(see `src/n2k_tools/sniff/busload.py`), so it's a lower bound. Replays use the
bit rates set in the connection bar.

How it works: the engine reads the bus, or replays a log, in its own thread.
A timer in the window, 10 times a second, drains the engine and refreshes the
table and status bar from a snapshot. So the window doesn't handle each
frame on its own, which keeps it responsive at high frame rates.

Colours live in one place, `src/n2k_tools/gui/style.py`, with a light and a
dark set picked from the system colours. Colour is never the only sign:

| What | Look | Also shown as |
|---|---|---|
| Changed byte | bold, yellow background fading over 1 s | — |
| CAN FD frame | blue Flags text | `FD`, `BRS`, `ESI` in Flags |
| Not decoded | grey ID and name | empty name, tooltip "not decoded" |
| Decode problem (short frame, decode failed) | amber name | the problem text as a tooltip |
| Error frames | red count in the status bar | `errors N` |
| Listen-only off | orange label | `ACK ON, bench only` |

Tests: `tests/test_gui.py` drives the window with no screen (pytest-qt, Qt's
offscreen platform). Frames come from python-can's virtual bus and from a
replayed log. It covers: changed-byte marking, row order and colours, live
frames, swapping the DBC while running, replay (and a missing file), the
listen-only question, a missing adapter, the FD bit rates, rates going quiet,
and the adapter list refreshing after a refused Start. `tests/test_candlelight.py`
checks that closing a candleLight adapter gives the USB device back.
`tests/test_busload.py` checks the frame lengths and the load estimate.
Install with `pip install -e .[dev,gui]` to run them.

### Bench check (2026-12-31)

Board on the classic NMEA 2000 build; PCAN-USB FD and WeAct on the Y cable.

| Step | What was done | What was seen |
|---|---|---|
| G1 | `n2k-sniffer` | The window opened with `pcan-fd` picked (the first usable adapter) |
| G2 | GUI on `weact`, listen-only, while `n2k_sniff.py --adapter pcan-fd` acknowledged | Address Claim 1, Heartbeat 1, Vessel Heading 11 at 1.0/s; errors 0; load 0.1% |
| G3 | Listen-only unticked | The "Bench only" question; with Yes, `ACK ON, bench only` in the status bar |
| G3, first try | Stop, then Start again on `weact` | **"Access denied"**: closing the adapter didn't give the USB device back, and Windows allows one handle. Fixed in `candlelight.py` |
| G3c, after the fix | Start, Stop, Start again on `weact` | Opened every time; the heading at 1.0/s, with the changed bytes flashing; the Heartbeat once a minute |
| G3d | Nucleo paused in the debugger, then resumed | The heading's rate went to `-`, then back as soon as the board resumed |
| G4 | GUI on `pcan-fd`, listen-only, nobody acknowledging | The board resent the same heading frame at about 1,636/s (63,615 frames on screen). The window stayed smooth; errors 0, nothing dropped, load 86% (once 99%; a lower bound, the bus was in fact full) |
| G5 | `dbc/h723zg_fd_test.dbc`, FD, replay of `captures/s5.log` | `FdTestBoard` 25, `FdTestPc` 126, `FdTestEcho` 125: all 276 frames, decoded, 64 bytes, `FD BRS` |
| G6 | GUI Start on `pcan-fd` while `n2k_sniff.py` held it | The warning "PCAN-USB FD (device ID 0) is in use by another program", naming the adapters found |

Also seen: 4 error frames in one session that included a flood with nobody
acknowledging, before and after the PCAN joined. Where they came from wasn't
checked (perhaps a node joining the bus mid-frame; unconfirmed).

Two things changed after the check, from what it showed: a row's rate now
shows `-` once its sender is quiet (G2 showed `1.0/s` still there after
Stop), and the adapter list refreshes after a refused Start (in G6 it still
said "free"). The quiet rate was then seen in G3c and G3d; the refresh is
covered by tests only.

Found after the PR was opened: unticking **NMEA 2000** while running left the
PGN names on the rows (a row kept its last decoded name when a frame decoded
to nothing). Now changing the decoders clears those names at once. Covered
by a test, and seen on the bench afterwards: the names went blank on
unticking and came back on ticking again.

## Stage 4, step 2b-1: the messages tree and the frames list

The window now has two tabs, **Per ID** and **Messages**, and below them the
**frames list**, in a splitter: drag the handle to share the height, or all
the way down to close the list.

- **Messages tree**: one row per decoded message: a DBC message, or an
  NMEA 2000 PGN from one sender. Columns: name, source (`dbc`, or the
  NMEA 2000 sender, destination and priority), ID, count, rate, and a
  summary of the signals. Expand a message to see each signal with its
  value and unit. A value that changed is bold on the same fading yellow
  as a changed byte. Only complete messages count: a Fast Packet message
  shows once all its frames are in. Messages are in order: DBC first, then
  NMEA 2000 by PGN number. Rows keep their place, and stay expanded, as
  new messages arrive. Rates below 0.1 a second show per minute, so the
  Heartbeat reads `1.0/min`, not `0.0/s`.
- **Frames list**: every frame in order, newest at the bottom: time, ID,
  flags, length, name, signals and data. It keeps the last 100,000 frames
  (about a minute at a full 250 kbit/s bus, more than a day at 1 frame a
  second).
  - **Filter**: text matched, case ignored, against the ID, the flags, the
    name and the signals. It applies a quarter of a second after typing
    stops. **Errors only** shows only error frames (red rows, `ERR`).
  - **Pause** freezes the list. Frames still arrive, are counted, and are
    kept; the bar shows `paused, N new`, and they appear on resume.
  - **Follow** keeps the newest frame in view. Scrolling up turns it off;
    tick it again to jump back to the end.
  - A Fast Packet frame shows its PGN with `(part)`, in grey.
- **Clear** empties all three views.

Timing, measured with the window on screen (not on the bench): with the
list full at 100,000 frames and 1,600 frames a second arriving, a refresh
took about 5 ms (at most 16 ms) of the 100 ms between refreshes. A filter
over 100,000 frames took about 0.17 s the first time and about 11 ms after.

Tests: `tests/test_gui_views.py` checks the tree (order, signals, changed
values, rows keeping their place, quiet rates; Qt's model checker on the
tree) and the frames list (colours, filter, errors only, dropping the
oldest, Pause, Follow turning off, the filter waiting for typing to pause).

### Bench check (2026-12-31)

Board on the classic NMEA 2000 build; PCAN-USB FD and WeAct on the Y cable;
the GUI on the WeAct, listen-only.

| Step | What was done | What was seen |
|---|---|---|
| V1 | Messages tab, `PGN 127250 Vessel Heading` expanded, while `n2k_sniff.py --adapter pcan-fd` acknowledged | `sid` and `heading` flashed yellow every second; `reference` and the n/a fields didn't. Source `22 -> all P2`. Address Claim and Heartbeat listed with all their fields |
| V2 | Filter `heart` | Only the Heartbeat frames |
| V3 | Pause for a while, then resume | The list stood still, then the frames came back |
| V4 | Scrolled the list up | Follow turned itself off; ticking it jumped back to the newest frame |
| V5 | Board started with nobody acknowledging | The board resent its Address Claim (101,687 times in one run). The window stayed smooth; the list held at 100,000 frames |
| V6 | Test DBC, FD, replay of `captures/s5.log` (stopped partway) | FdTestBoard, FdTestPc and FdTestEcho decoded; their counters counted up in the frames list, at 1/s and 5/s |
| V7 | Splitter handle dragged down, then up | The frames list closed and came back |

Also seen in the frames list:
- After nobody had acknowledged for a while, headings `sid=101` to `109`
  arrived within 5 ms once the PCAN started acknowledging. In another run,
  the heading count was 109 with `sid` at 207. Both fit the board dropping
  or queueing frames while nobody acknowledges (unconfirmed, firmware side).
- Once, two Heartbeats were about 35 s apart (`1.7/min`), not 60 s
  (unconfirmed; perhaps the first one after a reset).

Fixed after what the check showed:
- The Heartbeat's rate showed `0.0/s`; rates below 0.1 a second now show
  per minute.
- During the replay, the live Address Claim row still showed `1646/s`: its
  frames were later than the log's clock. Such rows now show `-`.

Both are covered by tests, not yet seen on the bench.

Still to come in step 2b-2: recording to a file (candump `.log` by default)
and saving the list, remembered settings (listen-only always starts on),
managing the DBC list, and a smoothed bus-load figure.

## Things to know about `nmea2000`

- **It ignores everything from an address without a claimed NAME,
  including requests from the null address 254.** The decoder drops such
  messages ("No ISO name found for source 254 ... Skipping the message for
  now" in its debug log). ISO 11783-5 lets a device that has not claimed an
  address yet ask for Address Claims from 254, and `N2KDevice` itself
  sends such a request at start-up, but it never answers one. Seen on a
  `virtual` bus: requests from 254, 90 and 0 all went unanswered until the
  sender had claimed an address. `n2k_check_node.py` asks from 254 first and
  then again from its own address. Still so in 2026.11.4. Reported as
  [tomer-w/nmea2000#112](https://github.com/tomer-w/nmea2000/issues/112).
- **The PGN list holds only network-management PGNs unless told.** Pass
  `transmit_pgns=[...]` (and `receive_pgns=[...]`) to `N2KDevice`; other
  devices ask for this list (PGN 126464).

- **It remembers addresses.** `N2KDevice` saves its last claimed address and
  unique number in `%USERPROFILE%\.nmea2000\default.json` and starts from
  there next time. Every device that is not given its own
  `persistence_key` or `persistence_path` shares that one file. The demo
  gives each node its own temporary file.
- **ISO Requests from address 0: fixed in 2026.11.4.** Up to 2026.11.3,
  the python-can client sent three ISO Requests (PGN 59904) from **source
  address 0**, an address it had not claimed, all asking for PGN 60928.
  Reported as
  [tomer-w/nmea2000#109](https://github.com/tomer-w/nmea2000/issues/109),
  fixed by [#111](https://github.com/tomer-w/nmea2000/pull/111). Since
  2026.11.4 `N2KDevice` turns these requests off (its address claim already
  asks who is on the bus), and a plain python-can client sends only one, from
  254. This project needs 2026.11.4 or later (`pyproject.toml`). The old
  behaviour is explained [below](#the-iso-requests-from-address-0-in-detail-issue-109),
  because older captures show it.
- **Manufacturer code: this project uses 2046.** `N2KDevice` defaults to
  999, which the library describes as a nonexistent manufacturer code, but
  **canboat decodes 999 as "Signal K"**. canboat has no manufacturer for
  2046, and ttlappalainen/NMEA2000 (the firmware's future stack) uses 2046 in
  its examples. Decided 2026-11-28; set once as `MANUFACTURER_CODE` in
  `src/n2k_tools/bench.py`, and the STM32 node will use the same code. Never
  use a real manufacturer's code. Checked on the bus: the address claim
  carries 2046, and the sniffer shows no manufacturer for it.
- **The unique number is set by this project.** `n2k_node.py` passes
  `NODE_UNIQUE_NUMBER = 1` (`bench.py`): NAME `0xC0338200FFC00001` on every
  run and every PC, which is what the checker's `--unique 1` relies on. The
  STM32 node must use a different unique number. Up to 2026.11.3, `N2KDevice`
  did not remember a unique number it had picked itself (saved as
  `unique_number`, read back as `uniqueNumber`): reported as
  [tomer-w/nmea2000#108](https://github.com/tomer-w/nmea2000/issues/108),
  fixed in 2026.11.4 by [#110](https://github.com/tomer-w/nmea2000/pull/110).
- **`nmea2000-cli decode --file` prints nothing.** It decodes each line (they
  appear in `parser.log`) but does not print the results. Decode files from
  Python with `NMEA2000Decoder` instead, one line at a time.
- It writes a `parser.log` in the current folder (ignored by git).

## The ISO Requests from address 0 in detail (issue #109)

Fixed in nmea2000 2026.11.4. This section explains what 2026.11.3 did, as
seen in the stage 2 captures.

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
- **On a real boat bus:** with 2026.11.3 the PC node must not run there.
  2026.11.4 fixes this, but the PC node still stays on the bench until it
  has been proven there, like everything in this project.

## Licence

MIT: see [LICENSE](LICENSE). The packages under [Built on](#built-on) are
installed by pip, not included here, and keep their own licences.
