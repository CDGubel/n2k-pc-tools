"""The sniffer's decoders: DBC (cantools) and NMEA 2000 (nmea2000). No hardware.

The test that uses a real, private DBC file runs only when the environment
variable N2K_TEST_DBC names it; the file is never part of this repo.
"""

from __future__ import annotations

import os
import random
from pathlib import Path

import pytest

from n2k_tools.sniff.decode import DbcDecoder, DecoderChain, N2kDecoder
from n2k_tools.sniff.frame import Frame

ROOT = Path(__file__).resolve().parent.parent
FD_DBC = ROOT / "dbc" / "h723zg_fd_test.dbc"
T = 1766923875.0


def board_fd_frame(counter: int, can_id: int = 0x00FD0016) -> Frame:
    """A frame of the board's CAN FD test build: counter in bytes 0..3,
    little-endian; byte i = (counter + i) & 0xFF from byte 4 on."""
    data = bytearray((counter + i) & 0xFF for i in range(64))
    data[0:4] = counter.to_bytes(4, "little")
    return Frame(T, can_id, bytes(data), fd=True, brs=True)


# ------------------------------------------------------------------- DBC

def test_fd_dbc_decodes_the_board_frames():
    dbc = DbcDecoder([FD_DBC])
    assert dbc.message_count == 3
    for counter in (1, 255, 0x12345678):
        d = dbc.decode(board_fd_frame(counter))
        values = {s.name: s.value for s in d.signals}
        assert d.source == "dbc" and d.name == "FdTestBoard" and not d.problem
        assert values == {"Counter": counter, "Byte4": (counter + 4) & 0xFF,
                          "Byte5": (counter + 5) & 0xFF, "Byte63": (counter + 63) & 0xFF}
    assert dbc.decode(board_fd_frame(7, 0x00FD0116)).name == "FdTestEcho"
    assert dbc.decode(board_fd_frame(7, 0x00FD0032)).name == "FdTestPc"


def test_dbc_matches_id_and_its_kind():
    dbc = DbcDecoder([FD_DBC])
    assert dbc.decode(board_fd_frame(1, 0x00FD0017)) is None        # another ID
    f = board_fd_frame(1)
    assert dbc.decode(Frame(T, 0x016, f.data[:8], extended=False)) is None   # 11-bit 0x016
    # a short frame still decodes what it can, and says so
    short = dbc.decode(Frame(T, 0x00FD0016, f.data[:8], fd=True))
    assert short.problem == "8 bytes, the DBC says 64"
    assert {s.name for s in short.signals} == {"Counter", "Byte4", "Byte5"}


SMALL_DBC = """VERSION ""
NS_ :
BS_:
BU_: ECU TESTER

BO_ 291 Status: 8 ECU
 SG_ Gear : 0|4@1+ (1,0) [0|15] "" TESTER
 SG_ Speed : 8|16@1+ (0.1,0) [0|6553.5] "km/h" TESTER
 SG_ Temp : 24|8@1- (1,-40) [-168|87] "degC" TESTER

BO_ 292 Muxed: 8 ECU
 SG_ Page M : 0|8@1+ (1,0) [0|255] "" TESTER
 SG_ Volts m1 : 8|16@1+ (0.01,0) [0|655.35] "V" TESTER
 SG_ Amps m2 : 8|16@1- (0.1,0) [-3276.8|3276.7] "A" TESTER

VAL_ 291 Gear 0 "Park" 1 "Reverse" 2 "Neutral" 3 "Drive" ;
"""


@pytest.fixture
def small_dbc(tmp_path):
    p = tmp_path / "small.dbc"
    p.write_text(SMALL_DBC)
    return DbcDecoder([p])


def test_dbc_scaling_units_and_value_tables(small_dbc):
    d = small_dbc.decode(Frame(T, 0x123, bytes([1, 0xE8, 0x03, 0xE2, 0, 0, 0, 0]), extended=False))
    s = {x.name: x for x in d.signals}
    assert s["Gear"].text == "Reverse" and s["Gear"].value == 1
    assert s["Speed"].value == pytest.approx(100.0) and s["Speed"].unit == "km/h"
    assert s["Temp"].value == -70          # 0xE2 = -30 signed, offset -40
    assert str(s["Gear"]) == "Gear=Reverse" and str(s["Speed"]) == "Speed=100 km/h"


def test_dbc_multiplexed(small_dbc):
    d1 = small_dbc.decode(Frame(T, 0x124, bytes([1, 0x10, 0x27, 0, 0, 0, 0, 0]), extended=False))
    d2 = small_dbc.decode(Frame(T, 0x124, bytes([2, 0x0C, 0xFE, 0, 0, 0, 0, 0]), extended=False))
    assert {s.name: s.value for s in d1.signals} == {"Page": 1, "Volts": pytest.approx(100.0)}
    assert {s.name: s.value for s in d2.signals} == {"Page": 2, "Amps": pytest.approx(-50.0)}
    # a page the DBC doesn't define: the frame is reported, not lost
    d9 = small_dbc.decode(Frame(T, 0x124, bytes([9, 0, 0, 0, 0, 0, 0, 0]), extended=False))
    assert d9.failed and d9.problem.startswith("cannot decode")


# ----------------------------------------------------------- NMEA 2000

# The board's Product Information (126996) to address 90, 20 Fast Packet
# frames, as its console printed them on 2026-12-27.
PRODUCT_INFO = """
00 86 35 08 01 00 68 37
01 32 33 7A 67 2D 6E 32
02 6B 20 74 65 73 74 20
03 6E 6F 64 65 FF FF FF
04 FF FF FF FF FF FF FF
05 FF FF 30 2E 31 2E 30
06 20 44 65 63 20 32 37
07 20 32 30 32 36 FF FF
08 FF FF FF FF FF FF FF
09 FF FF FF FF FF FF 4E
0A 75 63 6C 65 6F 2D 48
0B 37 32 33 5A 47 FF FF
0C FF FF FF FF FF FF FF
0D FF FF FF FF FF FF FF
0E FF FF FF 48 37 32 33
0F 2D 30 30 30 31 FF FF
10 FF FF FF FF FF FF FF
11 FF FF FF FF FF FF FF
12 FF FF FF FF FF FF FF
13 00 01 FF FF FF FF FF
""".split("\n")


def test_n2k_single_frame():
    d = N2kDecoder().decode(Frame(T, 0x09F11216, bytes.fromhex("01AF00FF7FFF7FFC")))
    s = {x.name: x for x in d.signals}
    assert d.source == "n2k" and d.key == "n2k 127250 from 22" and d.complete
    assert d.name == "PGN 127250 Vessel Heading" and d.detail == "22 -> all P2"
    assert s["sid"].value == 1 and s["heading"].value == pytest.approx(0.0175) and s["heading"].unit == "rad"
    assert not any(x.name.startswith("reserved") for x in d.signals)


def test_n2k_fast_packet():
    n2k = N2kDecoder()
    rows = [bytes.fromhex(r) for r in PRODUCT_INFO if r.strip()]
    results = [n2k.decode(Frame(T, 0x19F01416, r)) for r in rows]
    assert all(not d.complete for d in results[:-1])
    last = results[-1]
    s = {x.name: x.value for x in last.signals}
    assert last.complete and last.key == "n2k 126996 from 22" and last.detail == "22 -> all P6"
    assert s["modelId"] == "h723zg-n2k test node" and s["modelSerialCode"] == "H723-0001"


def test_n2k_repeated_fields_are_plain_values():
    # the board's receive PGN list (126464), 4 Fast Packet frames, 2026-12-27
    n2k = N2kDecoder()
    rows = ["20 19 01 00 E8 00 00 EA", "21 00 00 EB 00 00 EC 00",
            "22 00 EE 00 D8 FE 00 00", "23 ED 01 12 F1 01 FF FF"]
    d = [n2k.decode(Frame(T, 0x19EE5A16, bytes.fromhex(r))) for r in rows][-1]
    s = {x.name: x.value for x in d.signals}
    assert s["list"] == [59392, 59904, 60160, 60416, 60928, 65240, 126208, 127250]
    assert "list=[59392, 59904" in d.summary()


def test_n2k_skips_what_it_cannot_be():
    n2k = N2kDecoder()
    assert n2k.decode(board_fd_frame(1)) is None                                   # FD
    assert n2k.decode(Frame(T, 0x123, bytes(8), extended=False)) is None           # 11-bit
    assert n2k.decode(Frame(T, 0x1F00FF16, bytes(8))) is None                      # unknown PGN


def test_chain_prefers_dbc_then_n2k(small_dbc):
    chain = DecoderChain(dbc=DbcDecoder([FD_DBC]), n2k=N2kDecoder())
    assert chain.decode(board_fd_frame(3)).source == "dbc"
    assert chain.decode(Frame(T, 0x09F11216, bytes.fromhex("01AF00FF7FFF7FFC"))).source == "n2k"
    assert chain.decode(Frame(T, 0x555, bytes(2), extended=False)) is None
    assert DecoderChain().decode(Frame(T, 0x09F11216, bytes(8))) is None           # N2K off


# ------------------------------------------------- a real DBC, kept private

REAL_DBC = os.environ.get("N2K_TEST_DBC")


@pytest.mark.skipif(not REAL_DBC, reason="set N2K_TEST_DBC to a DBC file to run this test")
def test_real_dbc_agrees_with_cantools():
    """Every message of a real DBC, with random payloads: the decoder gives
    the same signals as cantools itself, and never raises."""
    import cantools

    db = cantools.database.load_file(REAL_DBC, strict=False)
    dec = DbcDecoder([REAL_DBC])
    rng = random.Random(1)
    decoded = failed = 0
    for m in db.messages:
        for _ in range(50):
            data = bytes(rng.randrange(256) for _ in range(m.length))
            frame = Frame(T, m.frame_id, data, extended=m.is_extended_frame, fd=m.is_fd and m.length > 8)
            d = dec.decode(frame)
            assert d is not None and d.name == m.name
            try:
                want = m.decode(data, decode_choices=True, scaling=True)
            except Exception:
                assert d.failed
                failed += 1
                continue
            got = {s.name: (s.text or s.value) for s in d.signals}
            assert got == {k: (str(v.name) if hasattr(v, "name") else v) for k, v in want.items()}
            decoded += 1
    assert decoded > 0
    print(f"real DBC: {len(db.messages)} messages, {decoded} payloads decoded, "
          f"{failed} rejected by cantools as well")
