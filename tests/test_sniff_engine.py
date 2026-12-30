"""The sniffer's engine and bus opener, with python-can's virtual bus. No hardware."""

from __future__ import annotations

import time
from pathlib import Path

import can
import pytest

from n2k_tools.candlelight import (FEATURE_LISTEN_ONLY, MODE_FLAG_FD, MODE_FLAG_HW_TIMESTAMP,
                                   MODE_FLAG_LISTEN_ONLY, start_flags)
from n2k_tools.sniff.bus import BusConfig, config_notes, open_bus
from n2k_tools.sniff.decode import DbcDecoder, DecoderChain, N2kDecoder
from n2k_tools.sniff.engine import Engine
from n2k_tools.sniff.frame import Frame
from n2k_tools.sniff.logs import LogWriter, read_log

ROOT = Path(__file__).resolve().parent.parent
FD_DBC = ROOT / "dbc" / "h723zg_fd_test.dbc"
T = 1766923875.0
HEADING = bytes.fromhex("01AF00FF7FFF7FFC")


def board_fd_frame(counter: int, t: float) -> Frame:
    data = bytearray((counter + i) & 0xFF for i in range(64))
    data[0:4] = counter.to_bytes(4, "little")
    return Frame(t, 0x00FD0016, bytes(data), fd=True, brs=True)


def make_engine(**kw) -> Engine:
    return Engine(DecoderChain(dbc=DbcDecoder([FD_DBC]), n2k=N2kDecoder()), **kw)


def test_tables_and_counters():
    e = make_engine()
    for i in range(10):                                     # 10 Hz heading
        e.process(Frame(T + i * 0.1, 0x09F11216, HEADING))
    for i in range(5):                                      # 1 Hz FD test frames
        e.process(board_fd_frame(i + 1, T + i))
    e.process(Frame(T + 5, 0x555, bytes(3), extended=False))    # unknown
    e.process(Frame(T + 5, 0x4, bytes(8), error=True))          # error frame

    s = e.snapshot()
    c = s.counters
    assert (c.frames, c.fd_frames, c.messages, c.undecoded, c.error_frames) == (17, 5, 15, 1, 1)
    assert s.ids[(0x09F11216, True)].count == 10
    assert s.ids[(0x09F11216, True)].rate == pytest.approx(10.0)
    assert s.ids[(0x00FD0016, True)].rate == pytest.approx(1.0)
    assert set(s.messages) == {"n2k 127250 from 22", "dbc 00FD0016 FdTestBoard"}
    latest = s.messages["dbc 00FD0016 FdTestBoard"].last_decoded
    assert {x.name: x.value for x in latest.signals}["Counter"] == 5
    assert len(e.drain()) == 17 and e.drain() == []


def test_snapshot_is_a_copy():
    e = make_engine()
    e.process(Frame(T, 0x09F11216, HEADING))
    s = e.snapshot()
    e.process(Frame(T + 1, 0x09F11216, HEADING))
    assert s.ids[(0x09F11216, True)].count == 1 and e.snapshot().ids[(0x09F11216, True)].count == 2


def test_events_are_bounded():
    e = make_engine(max_events=5)
    for i in range(8):
        e.process(Frame(T + i, 0x555, b"", extended=False))
    assert len(e.drain()) == 5 and e.dropped_events == 3


def test_log_and_replay(tmp_path):
    e = make_engine(log=LogWriter(tmp_path / "run.log"))
    for i in range(3):
        e.process(board_fd_frame(i + 1, T + i))
        e.process(Frame(T + i, 0x09F11216, HEADING))
    e.log.close()

    e2 = make_engine()
    assert e2.replay(read_log(tmp_path / "run.log")) == 6
    assert e2.snapshot().counters.messages == 6

    # replay at speed 1 takes about as long as the recording (2 s here; cut short)
    e3 = make_engine()
    t0 = time.monotonic()
    e3.replay(read_log(tmp_path / "run.log"), speed=1.0, stop=lambda: time.monotonic() - t0 > 1.2)
    assert 1.0 < time.monotonic() - t0 < 1.6 and e3.snapshot().counters.frames == 4


def test_engine_reads_a_bus_in_the_background():
    bus = open_bus(BusConfig("virtual:engine-test"))
    sender = can.Bus(interface="virtual", channel="engine-test")
    e = make_engine()
    try:
        e.start(bus, channel="virtual")
        for i in range(20):
            sender.send(board_fd_frame(i + 1, time.time()).to_message())
        deadline = time.monotonic() + 3
        while e.snapshot().counters.frames < 20 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert e.running
    finally:
        e.stop()
        bus.shutdown()
        sender.shutdown()
    s = e.snapshot()
    assert s.counters.frames == 20 and s.counters.messages == 20 and not e.running and e.error is None
    assert s.ids[(0x00FD0016, True)].last_frame.channel == "virtual"


def test_bus_config():
    assert BusConfig("weact").resolved().bitrate == 250_000
    fd = BusConfig("pcan-fd", fd=True).resolved()
    assert (fd.bitrate, fd.data_bitrate, fd.listen_only) == (500_000, 2_000_000, True)
    assert BusConfig("weact").describe() == \
        "WeAct USB to CAN V2 (candleLight, gs_usb index 0), classic CAN 250000 bit/s, listen-only"
    assert BusConfig("pcan-fd", fd=True, listen_only=False).describe().endswith(
        "CAN FD 500000 / 2000000 bit/s, normal mode (acknowledging)")
    assert BusConfig("socketcan:can0").kind == "socketcan"
    notes = config_notes(BusConfig("socketcan:can1", fd=True))
    assert "ip link set can1 up type can bitrate 500000 dbitrate 2000000 fd on listen-only on" in notes[0]
    with pytest.raises(ValueError):
        BusConfig("nonsense").kind
    with pytest.raises(ValueError):
        open_bus(BusConfig("pcan", fd=True))            # the classic PCAN-USB can't do FD


def test_pcan_fd_timing_for_other_rates():
    from n2k_tools.sniff.bus import _pcan_fd_timing
    assert _pcan_fd_timing(500_000, 2_000_000)["nom_brp"] == 2      # the board's own, as proven
    t = _pcan_fd_timing(1_000_000, 4_000_000)["timing"]
    assert (t.nom_bitrate, t.data_bitrate, t.f_clock) == (1_000_000, 4_000_000, 80_000_000)


def test_candlelight_start_flags():
    weact = 0x0004E53B
    assert start_flags(weact, False, False) == MODE_FLAG_HW_TIMESTAMP
    assert start_flags(weact, False, True) == MODE_FLAG_HW_TIMESTAMP | MODE_FLAG_LISTEN_ONLY
    assert start_flags(weact, True, True) == MODE_FLAG_FD | MODE_FLAG_LISTEN_ONLY
    assert start_flags(weact, True, False) == MODE_FLAG_FD
    with pytest.raises(can.CanInitializationError):
        start_flags(weact & ~FEATURE_LISTEN_ONLY, False, True)
