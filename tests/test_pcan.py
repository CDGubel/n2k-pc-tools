"""pcan.py without hardware: PEAK status messages are kept out of recv().

A stand-in for PCAN-Basic hands python-can's own receive code a queue of
messages. The bus object is made without opening an adapter.
"""

from collections import deque

import pytest
from can import CanProtocol
from can.interfaces.pcan import basic

from n2k_tools import pcan
from n2k_tools.bench import ADAPTERS
from n2k_tools.sniff.bus import BusConfig


def classic(msg_id, data, msg_type):
    m = basic.TPCANMsg()
    m.ID, m.MSGTYPE, m.LEN = msg_id, msg_type, len(data)
    for i, b in enumerate(data):
        m.DATA[i] = b
    return m


def fd(msg_id, data, msg_type):
    m = basic.TPCANMsgFD()
    m.ID, m.MSGTYPE, m.DLC = msg_id, msg_type, {8: 8, 64: 15}.get(len(data), len(data))
    for i, b in enumerate(data):
        m.DATA[i] = b
    return m


class FakeBasic:
    """Read / ReadFD from a list of messages, then 'receive queue empty'."""

    def __init__(self, messages):
        self.queue = deque(messages)
        self.other_calls = 0

    def _read(self, channel, stamp):
        if not self.queue:
            return basic.PCAN_ERROR_QRCVEMPTY, None, None
        return basic.PCAN_ERROR_OK, self.queue.popleft(), stamp

    def Read(self, channel):        # noqa: N802
        return self._read(channel, basic.TPCANTimestamp())

    def ReadFD(self, channel):      # noqa: N802
        return self._read(channel, basic.TPCANTimestampFD())

    def GetStatus(self, channel):   # noqa: N802
        self.other_calls += 1
        return basic.PCAN_ERROR_OK


def make_bus(messages, protocol=CanProtocol.CAN_20):
    bus = pcan.StatusFilterPcanBus.__new__(pcan.StatusFilterPcanBus)
    bus.status_count = 0
    bus.status_messages = deque(maxlen=pcan.STATUS_KEPT)
    bus._can_protocol = protocol
    bus.channel_info = "test"
    bus.m_PcanHandle = 0
    fake = FakeBasic(messages)
    bus.m_objPCANBasic = pcan._StatusFilter(fake, bus)
    return bus, fake


def receive_all(bus):
    out = []
    while True:
        msg, _ = bus._recv_internal(timeout=0)
        if msg is None:
            return out
        out.append(msg)


EXT = basic.PCAN_MESSAGE_EXTENDED.value
STATUS = basic.PCAN_MESSAGE_STATUS.value
FD_BRS = EXT | basic.PCAN_MESSAGE_FD.value | basic.PCAN_MESSAGE_BRS.value


def test_status_message_left_out_classic():
    # The 2026-12-30 case: ID 1, 4 zero bytes, between two real frames.
    bus, _ = make_bus([
        classic(0x09F11216, b"\x01\x02\x03\x04\x05\x06\x07\x08", EXT),
        classic(0x00000001, b"\x00\x00\x00\x00", STATUS),
        classic(0x18EEFF16, b"\xAA" * 8, EXT),
    ])
    frames = receive_all(bus)
    assert [m.arbitration_id for m in frames] == [0x09F11216, 0x18EEFF16]
    assert bus.status_count == 1
    status = bus.status_messages[-1]
    assert (status.id, status.data) == (1, b"\x00\x00\x00\x00")
    assert str(status) == "PEAK status ID 00000001 data [00 00 00 00]"


def test_status_message_left_out_fd():
    payload = bytes(range(64))
    bus, _ = make_bus([
        fd(0x00000001, b"\x00\x00\x00\x00", STATUS),
        fd(0x00FD0016, payload, FD_BRS),
        fd(0x00000001, b"\x00\x00\x00\x08", STATUS),
    ], protocol=CanProtocol.CAN_FD)
    frames = receive_all(bus)
    assert len(frames) == 1
    m = frames[0]
    assert (m.arbitration_id, m.is_fd, m.bitrate_switch, bytes(m.data)) == (0x00FD0016, True, True, payload)
    assert bus.status_count == 2
    assert bus.status_messages[-1].data == b"\x00\x00\x00\x08"


def test_only_status_messages_means_nothing_received():
    bus, _ = make_bus([classic(1, b"\x00" * 4, STATUS)] * 3)
    assert receive_all(bus) == []
    assert bus.status_count == 3


def test_kept_status_messages_are_capped():
    bus, _ = make_bus([classic(1, b"\x00" * 4, STATUS)] * (pcan.STATUS_KEPT + 5))
    receive_all(bus)
    assert bus.status_count == pcan.STATUS_KEPT + 5
    assert len(bus.status_messages) == pcan.STATUS_KEPT


def test_other_pcan_basic_calls_pass_through():
    bus, fake = make_bus([])
    assert bus.m_objPCANBasic.GetStatus(0) == basic.PCAN_ERROR_OK
    assert fake.other_calls == 1


def test_status_summary():
    bus, _ = make_bus([classic(1, b"\x00" * 4, STATUS)])
    assert pcan.status_summary(bus) is None             # nothing read yet
    receive_all(bus)
    assert pcan.status_summary(bus) == ("PEAK status messages (not frames, left out): 1, "
                                        "last: PEAK status ID 00000001 data [00 00 00 00]")
    assert pcan.status_summary(object()) is None        # not a PCAN bus


@pytest.mark.parametrize("name", ["pcan", "pcan-fd"])
def test_bench_pcans_use_the_filter(name):
    assert ADAPTERS[name]["interface"] == pcan.INTERFACE
    assert BusConfig(name).kind == "pcan"


def test_interface_registered():
    from can.interfaces import BACKENDS
    assert BACKENDS[pcan.INTERFACE] == ("n2k_tools.pcan", "StatusFilterPcanBus")
