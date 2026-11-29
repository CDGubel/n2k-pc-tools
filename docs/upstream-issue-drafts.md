# Issues reported to tomer-w/nmea2000

Issues 1 and 2 were posted on 2026-11-28, issue 3 on 2026-11-29.

| Issue | Upstream | Fix |
|---|---|---|
| 1. Unique number never reloaded | [tomer-w/nmea2000#108](https://github.com/tomer-w/nmea2000/issues/108) | [#110](https://github.com/tomer-w/nmea2000/pull/110), released in 2026.11.4 |
| 2. `_seed_network_map`: source address 0, all requests for PGN 60928 | [tomer-w/nmea2000#109](https://github.com/tomer-w/nmea2000/issues/109) | [#111](https://github.com/tomer-w/nmea2000/pull/111), released in 2026.11.4 |
| 3. Messages from addresses without a NAME are dropped, requests from 254 included | [tomer-w/nmea2000#112](https://github.com/tomer-w/nmea2000/issues/112) | open |

The text below is what was posted. Before posting, no existing issue covered
these. For issues 1 and 2 we searched open and closed issues for
`uniqueNumber`, `unique_number`, `seed_network_map`, `source 0` and
`raw_value`. For issue 3 we searched for `ISO name`, `network map`,
`build_network_map`, `null address`, `254` and `Skipping the message`.

Line numbers in issues 1 and 2 are from the installed 2026.11.3 package.

---

## Issue 1

**Title:** `N2KDevice` never reloads its persisted unique number: saved as `unique_number`, read as `uniqueNumber`

**Body:**

### Summary

`N2KDevice` persists its unique number under the key `unique_number`, but
reads it back under `uniqueNumber`. The key never matches, so unless
`unique_number` is passed to the constructor, every start generates a new
random unique number, and the device's ISO NAME changes on every run. Other
devices on the bus then see a new device at each start (new NAME at the same
address).

### Where

`nmea2000/device.py` (2026.11.3), in `N2KDevice.__init__`:

```python
persisted = self._load_persistence_data()
self.unique_number = (
    unique_number
    if unique_number is not None
    else int(persisted.get("uniqueNumber", self._generate_unique_number()))   # reads "uniqueNumber"
)
...
self._persist(unique_number=self.unique_number)                              # writes "unique_number"
```

`lastAddress` uses the same key for writing and reading, and it works.

### To reproduce

```python
import asyncio
from nmea2000 import N2KDevice

async def main():
    dev = N2KDevice.for_python_can("virtual", "test", persistence_key="repro")
    print(dev.unique_number)

asyncio.run(main())
asyncio.run(main())   # prints a different number
```

Output:

```
716789
1533213
```

and `~/.nmea2000/repro.json` then contains:

```json
{
  "unique_number": 1533213
}
```

### Expected

The second run reuses the persisted unique number, so the NAME stays the same
across restarts, as it does for the address.

### Suggested fix

Use one key for both, for example read `"unique_number"`. It may be worth
also accepting `"uniqueNumber"` when reading, in case some files already have
it.

### Environment

nmea2000 2026.11.3, python-can 4.6.1, Python 3.13, Windows 11; seen with the
`pcan` interface (PEAK PCAN-USB) and with `virtual`.

---

## Issue 2

**Title:** `_seed_network_map`: ISO Requests are sent from source address 0, and all three ask for PGN 60928

**Body:**

### Summary

About 2 s after connecting, `AsyncIOClient._seed_network_map()` sends three
ISO Requests (PGN 59904), 2 s apart. Two problems:

1. **They are sent with source address 0**, an address the client has not
   claimed. On a bus where another device owns address 0, these requests
   appear to come from that device. When the client belongs to an
   `N2KDevice`, it also does not match the address the device claimed.
2. **All three request PGN 60928.** The code means to request 60928, then
   126996, then 126998, but it changes only `fields[0].value`. The encoder
   uses `raw_value`, which stays at 60928.

### Where

`nmea2000/ioclient.py` (2026.11.3), `AsyncIOClient._seed_network_map()`:

```python
json_str = '{"PGN":59904, ... "value":60928,"raw_value":60928, ... "source":0,"destination":255,"priority":6, ...}'
msg = NMEA2000Message.from_json(json_str)
await self.send(msg)
await asyncio.sleep(2)
msg.fields[0].value = 126996      # raw_value is still 60928
await self.send(msg)
await asyncio.sleep(2)
msg.fields[0].value = 126998      # raw_value is still 60928
await self.send(msg)
```

`PythonCanAsyncIOClient` passes `seed_network_map=True` to the base class,
so this cannot be turned off for python-can clients, including those created
by `N2KDevice.for_python_can()`.

### Observed

`N2KDevice.for_python_can("pcan", ...)` on a two-node bench bus (PEAK
PCAN-USB), with a second adapter sniffing:

```
12:35:13.637  src 254  PGN 59904 ISO Request  pgn=60928    <- from the address claimer (null address 254: correct)
12:35:14.648  src 100  PGN 60928 ISO Address Claim
12:35:15.638  src   0  PGN 59904 ISO Request  pgn=60928    <- _seed_network_map
12:35:17.638  src   0  PGN 59904 ISO Request  pgn=60928    <- meant to be 126996
12:35:19.639  src   0  PGN 59904 ISO Request  pgn=60928    <- meant to be 126998
```

Raw frames of the seeded requests: `18EAFF00 00 EE 00` (all three
identical).

### Expected

- The requests are sent from the client's own claimed address. Before
  claiming, ISO 11783-5 allows the null address 254 only for a request for
  Address Claim. Alternatively, skip the seeding when an `N2KDevice` drives
  the client, since its claimer already sends a request for 60928.
- The second and third requests ask for 126996 and 126998.
- A way to turn the seeding off for python-can clients, for example through
  `client_options`.

### Suggested fix

Set `raw_value` together with `value` (or build each message fresh), and
send from the claimed address or 254, or let the caller disable seeding.

Related: setting only `field.value` on a decoded message and re-encoding it
leaves the frame unchanged; setting `raw_value` changes it. If that is
intended, a line in the README would help users who build messages by
editing decoded ones.

### Environment

nmea2000 2026.11.3, python-can 4.6.1, Python 3.13, Windows 11, PEAK PCAN-USB
and PCAN-USB FD at 250 kbit/s.

---

## Issue 3

**Title:** `N2KDevice` ignores messages from addresses without a claimed NAME, so it never answers a request for Address Claim from the null address 254

**Body:**

### Summary

`N2KDevice` turns on `build_network_map`. With it on, for the first 10
minutes after start the decoder drops every message whose source address has
no ISO NAME on record yet. That includes ISO Requests (PGN 59904) from the
null address 254, which are how a device that has not claimed an address yet
asks for Address Claims. So an `N2KDevice` never answers them, and a new
device on the bus does not learn that the `N2KDevice` is there.

`N2KDevice` itself sends this request from 254 at start-up, and since #111
the network-map seeding sends it from 254 too. So two `N2KDevice` nodes on
one bus do not answer each other's requests for Address Claim.

### Where

`nmea2000/decoder.py` (2026.11.4, unchanged from 2026.11.3), in
`NMEA2000Decoder._decode`:

```python
source_iso_name = self.source_to_iso_name.get(source_id, None)
if source_iso_name is None and self.build_network_map:
    if self.started_at > datetime.now() - timedelta(minutes=10):
        logger.debug(
            "No ISO name found for source %s in PGN id %s. Skipping the message for now.", ...)
        return None
```

and `nmea2000/device.py`, at the end of the client options:

```python
options["build_network_map"] = True
```

The message never reaches `N2KDevice._handle_iso_request`, which would
answer it.

### To reproduce

On the `virtual` interface: start an `N2KDevice`, then send a request for
PGN 60928 from 254 with a plain python-can bus on the same channel.

```python
import asyncio, logging
import can
from nmea2000 import N2KDevice

logging.basicConfig(level=logging.WARNING)
logging.getLogger("nmea2000.decoder").setLevel(logging.DEBUG)

def req(source, pgn=60928):
    # ISO Request (59904), priority 6, to broadcast
    return can.Message(arbitration_id=(6 << 26) | (0xEAFF << 8) | source,
                       data=pgn.to_bytes(3, "little"), is_extended_id=True)

async def main():
    dev = N2KDevice.for_python_can("virtual", "repro254", preferred_address=100,
                                   unique_number=1, manufacturer_code=2046)
    tester = can.Bus(interface="virtual", channel="repro254")
    await dev.start()
    await dev.wait_ready(timeout=10)
    print(f"device claimed address {dev.address}")
    while tester.recv(0.1) is not None:   # drain start-up traffic
        pass

    async def ask(source, label):
        tester.send(req(source))
        await asyncio.sleep(0.5)
        answers = []
        while (m := tester.recv(0)) is not None:
            if ((m.arbitration_id >> 8) & 0x3FF00) == 0xEE00:
                answers.append(f"{m.arbitration_id:08X}")
        print(f"request for 60928 from {label}: "
              f"{'answered ' + ' '.join(answers) if answers else 'no answer'}")

    await ask(254, "254 (null address)")
    await ask(90, "90 (no claim sent)")
    # claim 90 with a NAME, then ask again
    name = (1 << 63) | (4 << 60) | (25 << 49) | (130 << 40) | (2046 << 21) | 10
    tester.send(can.Message(arbitration_id=(6 << 26) | (0xEEFF << 8) | 90,
                            data=name.to_bytes(8, "little"), is_extended_id=True))
    await asyncio.sleep(0.5)
    while tester.recv(0) is not None:
        pass
    await ask(90, "90 (after its Address Claim)")
    tester.shutdown()
    await dev.close()

asyncio.run(main())
```

Output with 2026.11.4 (INFO lines removed; 2026.11.3 gives the same):

```
DEBUG:nmea2000.decoder:No ISO name found for source 254 in PGN id 59904. Skipping the message for now.
DEBUG:nmea2000.decoder:No ISO name found for source 90 in PGN id 59904. Skipping the message for now.
device claimed address 100
request for 60928 from 254 (null address): no answer
request for 60928 from 90 (no claim sent): no answer
request for 60928 from 90 (after its Address Claim): answered 18EEFF64
```

### Expected

An `N2KDevice` answers a request for PGN 60928 from any source, including
254. ISO 11783-5 uses this request from the null address so that a device
can find out which addresses are taken before it claims one.

### Suggested fix

Let ISO Requests (59904) through the "no ISO name" check, at least those from
254 and those asking for 60928, as Address Claims (60928) already are. A
source of 254 can never have a NAME, so it could always be let through.

It may also be worth deciding whether other requests from an address without
a known NAME should be answered rather than dropped for 10 minutes.

### Environment

nmea2000 2026.11.4 and 2026.11.3, python-can 4.6.1, Python 3.13, Windows 11,
`virtual` interface.
