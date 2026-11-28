# Issues reported to tomer-w/nmea2000

**Posted 2026-11-28:**

| Issue | Upstream |
|---|---|
| 1. Unique number never reloaded | [tomer-w/nmea2000#108](https://github.com/tomer-w/nmea2000/issues/108) |
| 2. `_seed_network_map`: source address 0, all requests for PGN 60928 | [tomer-w/nmea2000#109](https://github.com/tomer-w/nmea2000/issues/109) |

The text below is what was posted. Before posting, no existing issue covered
these (searched open and closed issues for `uniqueNumber`, `unique_number`,
`seed_network_map`, `source 0`, `raw_value`).

Line numbers are from the installed 2026.11.3 package.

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
