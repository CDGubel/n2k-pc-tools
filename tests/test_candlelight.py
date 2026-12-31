"""candlelight.py without hardware: bit timing, BT_CONST_EXT parsing, frame packing."""

import struct

import can
import pytest

from n2k_tools import candlelight as cl

# The WeAct USB to CAN V2 reports a 160 MHz CAN clock, brp up to 512, tseg1
# up to 256, tseg2 up to 128 (2026-12-25). The minimums and the data-phase
# limits are typical FDCAN values, used here only as test input.
NOMINAL = cl.Limits(160_000_000, 1, 256, 1, 128, 128, 1, 512)
DATA = cl.Limits(160_000_000, 1, 32, 1, 16, 16, 1, 32)


def test_nominal_250k_unchanged():
    # The classic timing the 2026-12-25 bench run used.
    assert cl.bit_timing(NOMINAL, 250_000) == (16, 34, 5, 4)


def test_nominal_500k():
    brp, tseg1, tseg2, sjw = cl.bit_timing(NOMINAL, 500_000)
    assert 160_000_000 // (brp * (1 + tseg1 + tseg2)) == 500_000
    assert (1 + tseg1) / (1 + tseg1 + tseg2) == pytest.approx(0.875)


def test_data_2m_sample_point_75():
    brp, tseg1, tseg2, sjw = cl.bit_timing(DATA, 2_000_000, cl.DATA_SAMPLE_POINT, sjw=None)
    assert 160_000_000 // (brp * (1 + tseg1 + tseg2)) == 2_000_000
    assert (1 + tseg1) / (1 + tseg1 + tseg2) == pytest.approx(0.75)
    assert tseg1 <= DATA.tseg1_max and tseg2 <= DATA.tseg2_max
    assert sjw == tseg2


def test_no_timing_raises():
    with pytest.raises(can.exceptions.CanInitializationError):
        cl.bit_timing(cl.Limits(48_000_000, 1, 16, 1, 8, 4, 1, 1), 7_000)


def test_parse_bt_const_ext():
    values = [0x4E53B, 160_000_000, 1, 256, 1, 128, 128, 1, 512, 1,
              1, 32, 1, 16, 16, 1, 32, 1]
    feature, nominal, data = cl.parse_bt_const_ext(struct.pack("<18I", *values))
    assert feature == 0x4E53B
    assert nominal == NOMINAL
    assert data == DATA


def test_pack_fd_frame():
    payload = bytes(range(64))
    msg = can.Message(arbitration_id=0x00FD0032, is_extended_id=True, is_fd=True,
                      bitrate_switch=True, data=payload)
    raw = cl.pack_frame(msg)
    assert len(raw) == 12 + 64
    echo_id, can_id, dlc, channel, flags, _ = cl.HEADER.unpack_from(raw)
    assert can_id == 0x00FD0032 | cl.CAN_EFF_FLAG
    assert dlc == 15
    assert flags == cl.FLAG_FD | cl.FLAG_BRS
    assert raw[12:] == payload


def test_pack_classic_frame_is_20_bytes():
    msg = can.Message(arbitration_id=0x09F11216, is_extended_id=True, data=b"\x01\x02\x03")
    raw = cl.pack_frame(msg)
    assert len(raw) == 20
    assert cl.HEADER.unpack_from(raw)[2] == 3          # DLC
    assert cl.HEADER.unpack_from(raw)[4] == 0          # no FD flags


def test_pack_rejects_bad_fd_length():
    msg = can.Message(arbitration_id=1, is_extended_id=True, is_fd=True, data=bytes(13))
    with pytest.raises(ValueError):
        cl.pack_frame(msg)


def test_unpack_fd_rx_frame():
    payload = bytes((i * 3) & 0xFF for i in range(64))
    raw = cl.HEADER.pack(cl.ECHO_ID_RX, 0x00FD0016 | cl.CAN_EFF_FLAG, 15, 0,
                         cl.FLAG_FD | cl.FLAG_BRS, 0) + payload
    echo_id, msg = cl.unpack_frame(raw)
    assert echo_id == cl.ECHO_ID_RX and msg.is_rx
    assert msg.arbitration_id == 0x00FD0016 and msg.is_extended_id
    assert msg.is_fd and msg.bitrate_switch and not msg.error_state_indicator
    assert msg.dlc == 64 and bytes(msg.data) == payload


def test_unpack_echo_and_classic():
    raw = cl.HEADER.pack(0, 0x18EEFF16 | cl.CAN_EFF_FLAG, 8, 0, 0, 0) + bytes(range(8))
    echo_id, msg = cl.unpack_frame(raw)
    assert echo_id == 0 and not msg.is_rx
    assert not msg.is_fd and msg.dlc == 8 and bytes(msg.data) == bytes(range(8))


def test_round_trip_all_fd_lengths():
    for length in cl.DLC_BYTES:
        msg = can.Message(arbitration_id=0x123, is_extended_id=True, is_fd=True,
                          bitrate_switch=True, data=bytes([length]) * length)
        raw = cl.pack_frame(msg)
        # The device sends the same layout back, with echo_id RX.
        _, back = cl.unpack_frame(struct.pack("<I", cl.ECHO_ID_RX) + raw[4:])
        assert back.dlc == length and bytes(back.data) == bytes(msg.data)


class _FakeGsUsb:
    def __init__(self):
        self.gs_usb = object()      # stands for the pyusb device
        self.stopped = False

    def stop(self):
        self.stopped = True


def test_shutdown_gives_the_usb_device_back(monkeypatch):
    """Windows allows one handle to the device: a bus that's shut down must
    close its handle, or the next open in the same program is refused."""
    released = []
    monkeypatch.setattr(cl.usb.util, "dispose_resources", released.append)
    bus = cl.WallClockGsUsbBus.__new__(cl.WallClockGsUsbBus)
    bus._is_shutdown, bus._periodic_tasks = False, []
    bus.gs_usb = dev = _FakeGsUsb()
    bus.shutdown()
    bus.shutdown()                  # a second call does nothing
    assert dev.stopped and released == [dev.gs_usb]


def test_release_ignores_errors(monkeypatch):
    def fail(_dev):
        raise RuntimeError("gone")
    monkeypatch.setattr(cl.usb.util, "dispose_resources", fail)
    cl.release(_FakeGsUsb())
