"""The sniffer's Frame and its log files (candump .log and YD RAW). No hardware."""

from __future__ import annotations

import datetime as dt

import can
import pytest

from n2k_tools.sniff.frame import Frame
from n2k_tools.sniff.logs import (LogWriter, candump_line, log_format, parse_candump_line,
                                  parse_yd_line, read_log, yd_line)

T = 1766923875.123456
FD_DATA = bytes((7 + i) & 0xFF for i in range(64))

FRAMES = [
    Frame(T, 0x09F11216, bytes.fromhex("01AF00FF7FFF7FFC")),                       # NMEA 2000
    Frame(T + 0.001, 0x123, bytes.fromhex("DEADBEEF"), extended=False),            # 11-bit
    Frame(T + 0.002, 0x00FD0016, FD_DATA, fd=True, brs=True),                      # FD + BRS
    Frame(T + 0.003, 0x7FF, bytes(12), extended=False, fd=True, esi=True),         # FD, ESI, no BRS
    Frame(T + 0.004, 0x456, b"", extended=False, remote=True, dlc=4),              # remote
    Frame(T + 0.005, 0x123, b"", extended=False),                                  # no data
]


def test_frame_checks_lengths_and_ids():
    with pytest.raises(ValueError):
        Frame(T, 0x123, bytes(9), extended=False)              # classic: at most 8 bytes
    with pytest.raises(ValueError):
        Frame(T, 0x123, bytes(10), extended=False, fd=True)    # 10 isn't an FD length
    with pytest.raises(ValueError):
        Frame(T, 0x800, b"", extended=False)                   # too big for 11 bits
    Frame(T, 0x1FFFFFFF, bytes(64), fd=True)                   # the largest of each is fine


def test_frame_text():
    f = FRAMES[2]
    assert f.id_text == "00FD0016" and f.flags_text == "FD BRS" and f.length == 64
    assert FRAMES[1].id_text == "123" and FRAMES[1].flags_text == ""
    assert FRAMES[4].flags_text == "R" and FRAMES[4].length == 4


@pytest.mark.parametrize("frame", FRAMES)
def test_frame_message_round_trip(frame):
    assert Frame.from_message(frame.to_message()) == frame


def test_candump_lines():
    assert candump_line(FRAMES[0]) == "(1766923875.123456) can0 09F11216#01AF00FF7FFF7FFC"
    assert candump_line(FRAMES[1]) == "(1766923875.124456) can0 123#DEADBEEF"
    assert candump_line(FRAMES[2]).startswith("(1766923875.125456) can0 00FD0016##1070809")
    assert candump_line(FRAMES[3]).startswith("(1766923875.126456) can0 7FF##2000000")
    assert candump_line(FRAMES[4]) == "(1766923875.127456) can0 456#R4"


@pytest.mark.parametrize("frame", FRAMES)
def test_candump_round_trip(frame):
    back = parse_candump_line(candump_line(frame))
    assert back == Frame(**{**{s: getattr(frame, s) for s in frame.__slots__}, "channel": "can0"})


def test_candump_reads_lines_from_other_tools():
    # can-utils writes FDF (4) in the flags of newer versions; it is ignored
    f = parse_candump_line("(1700000000.000001) vcan0 1A2##5" + "11" * 8)
    assert (f.id, f.extended, f.fd, f.brs, f.esi, f.channel) == (0x1A2, False, True, True, False, "vcan0")
    assert parse_candump_line("  ") is None
    with pytest.raises(ValueError):
        parse_candump_line("12:00:00.000 R 09F11216 01")


def test_candump_error_frame():
    f = Frame(T, 0x4, bytes(8), error=True)
    line = candump_line(f)
    assert line == "(1766923875.123456) can0 20000004#0000000000000000"
    back = parse_candump_line(line)
    assert back.error and back.id == 0x4


def test_yd_lines():
    assert yd_line(FRAMES[0]).endswith(" R 09F11216 01 AF 00 FF 7F FF 7F FC")
    for f in FRAMES[1:]:
        assert yd_line(f) is None        # 11-bit, FD and remote frames don't fit YD RAW
    day = dt.date(2026, 12, 27)
    f = parse_yd_line("12:11:15.660 R 09F11216 01 AF 00 FF 7F FF 7F FC", day)
    assert f.id == 0x09F11216 and f.data == bytes.fromhex("01AF00FF7FFF7FFC") and f.rx
    assert dt.datetime.fromtimestamp(f.t) == dt.datetime(2026, 12, 27, 12, 11, 15, 660000)
    assert not parse_yd_line("12:11:15.660 T 18EAFF5A 00 EE 00", day).rx


def test_log_files(tmp_path):
    assert log_format("a.log") == "candump" and log_format("a.txt") == "yd"

    with LogWriter(tmp_path / "all.log") as w:
        for f in FRAMES:
            w.write(f)
    assert w.written == len(FRAMES) and w.skipped == 0
    back = list(read_log(tmp_path / "all.log"))
    assert [(f.id, f.data, f.fd, f.brs, f.esi, f.remote) for f in back] == \
           [(f.id, f.data, f.fd, f.brs, f.esi, f.remote) for f in FRAMES]

    with LogWriter(tmp_path / "n2k.txt") as w:
        for f in FRAMES:
            w.write(f)
    assert (w.written, w.skipped) == (1, len(FRAMES) - 1)
    back = list(read_log(tmp_path / "n2k.txt"))
    assert len(back) == 1 and back[0].data == FRAMES[0].data
    # YD RAW keeps the time of day to the millisecond; the date comes from the file
    assert back[0].time_text == FRAMES[0].time_text


def test_python_can_reads_our_candump_log(tmp_path):
    with LogWriter(tmp_path / "x.log") as w:
        for f in FRAMES[:4]:
            w.write(f)
    msgs = list(can.LogReader(str(tmp_path / "x.log")))
    assert [(m.arbitration_id, bytes(m.data), m.is_fd, m.bitrate_switch) for m in msgs] == \
           [(f.id, f.data, f.fd, f.brs) for f in FRAMES[:4]]
