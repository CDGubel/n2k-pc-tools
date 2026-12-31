"""busload.py and the engine's bus-load estimate."""

import pytest

from n2k_tools.sniff.busload import LoadMeter, frame_seconds
from n2k_tools.sniff.engine import Engine
from n2k_tools.sniff.frame import Frame


def test_classic_extended_8_bytes_at_250k():
    # 67 bits outside the data + 64 data bits = 131 bits
    f = Frame(0.0, 0x09F11216, bytes(8))
    assert frame_seconds(f, 250_000) == pytest.approx(131 / 250_000)


def test_classic_standard_and_remote():
    assert frame_seconds(Frame(0.0, 0x123, bytes(2), extended=False), 500_000) == \
        pytest.approx((47 + 16) / 500_000)
    remote = Frame(0.0, 0x123, b"", extended=False, remote=True, dlc=8)
    assert frame_seconds(remote, 500_000) == pytest.approx(47 / 500_000)


def test_fd_64_bytes_brs_500k_2m():
    # nominal: 36 + 13 = 49 bits at 500 k; data phase: 1 + 4 + 512 + 4 + 21 = 542 bits at 2 M
    f = Frame(0.0, 0x00FD0016, bytes(64), fd=True, brs=True)
    assert frame_seconds(f, 500_000, 2_000_000) == pytest.approx(49 / 500_000 + 542 / 2_000_000)


def test_fd_without_brs_runs_at_nominal():
    f = Frame(0.0, 0x00FD0016, bytes(12), fd=True)
    assert frame_seconds(f, 500_000, 2_000_000) == pytest.approx((49 + 1 + 4 + 96 + 4 + 17) / 500_000)


def test_error_frame_counts_zero():
    assert frame_seconds(Frame(0.0, 0, b"", error=True), 250_000) == 0.0


def test_load_meter_one_frame_per_ms():
    # 8-byte extended frames at 250 k take 524 us; one every 1 ms is about 52 % load
    m = LoadMeter(250_000)
    assert m.load is None
    for i in range(1101):
        m.add(Frame(i / 1000, 0x09F11216, bytes(8)))
    assert m.load == pytest.approx(0.524, abs=0.01)
    assert m.load_at(1.1) == m.load
    assert m.load_at(5.0) == 0.0         # nothing for longer than two windows


def test_engine_bus_load():
    e = Engine()
    assert e.bus_load() is None          # off until the bit rates are known
    e.set_bitrates(250_000)
    for i in range(30):
        e.process(Frame(i * 0.1, 0x09F11216, bytes(8)))
    assert e.bus_load(now=2.9) == pytest.approx(0.00524, rel=0.05)
    e.clear()
    assert e.bus_load(now=2.9) is None   # cleared, the meter starts again
    e.set_bitrates(None)
    assert e.load_meter is None
