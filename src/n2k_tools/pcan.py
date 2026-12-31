"""PEAK PCAN adapters for python-can, without PEAK's status messages.

PCAN-Basic can put a *status message* in the receive queue alongside the
frames, for example when the adapter's bus state changes. PCAN-Basic marks it
with the message type PCAN_MESSAGE_STATUS (0x80). python-can 4.6 doesn't look
at that flag, so a status message comes out of ``recv()`` looking like an
ordinary classic frame (seen on the bench on 2026-12-30: ID 00000001, 4 data
bytes, all zero, in the middle of a CAN FD test).

``StatusFilterPcanBus`` takes those out. They never reach ``recv()``; the bus
counts them in ``status_count`` and keeps the most recent ones, with their
raw ID and data bytes, in ``status_messages``. What the ID and data bytes of a
status message mean isn't checked here (unconfirmed), so they're kept as
they are.

Everything else is python-can's own ``PcanBus``. Registered as the python-can
interface ``pcan_n2k`` (entry point in pyproject.toml), so
N2KDevice.for_python_can("pcan_n2k", ...) works too.
"""

from __future__ import annotations

import logging
import time
from collections import deque
from dataclasses import dataclass

from can.interfaces.pcan import PcanBus
from can.interfaces.pcan.basic import PCAN_ERROR_OK, PCAN_MESSAGE_STATUS, TPCANMsgFD
from can.util import dlc2len

log = logging.getLogger(__name__)

INTERFACE = "pcan_n2k"
STATUS_FLAG = PCAN_MESSAGE_STATUS.value     # 0x80
STATUS_KEPT = 100                           # status messages kept for display


@dataclass(frozen=True)
class StatusMessage:
    """One PEAK status message, as PCAN-Basic delivered it."""

    t: float            # PC time it was read
    id: int
    data: bytes

    def __str__(self) -> str:
        return f"PEAK status ID {self.id:08X} data [{self.data.hex(' ').upper()}]"


def is_status(msg_type: int) -> bool:
    """True if a PCAN-Basic message type marks a status message."""
    return bool(msg_type & STATUS_FLAG)


class _StatusFilter:
    """Stands in for PcanBus's PCANBasic object: Read and ReadFD skip status
    messages and hand them to the bus; every other call goes straight through."""

    def __init__(self, basic, bus: StatusFilterPcanBus) -> None:
        self._basic = basic
        self._bus = bus

    def __getattr__(self, name):
        return getattr(self._basic, name)

    def _filtered(self, read, channel):
        while True:
            result, msg, timestamp = read(channel)
            if result != PCAN_ERROR_OK or not is_status(msg.MSGTYPE):
                return result, msg, timestamp
            length = dlc2len(msg.DLC) if isinstance(msg, TPCANMsgFD) else msg.LEN
            self._bus._add_status(StatusMessage(time.time(), msg.ID, bytes(msg.DATA[:length])))

    def Read(self, channel):        # noqa: N802 (PCAN-Basic's name)
        return self._filtered(self._basic.Read, channel)

    def ReadFD(self, channel):      # noqa: N802
        return self._filtered(self._basic.ReadFD, channel)


class StatusFilterPcanBus(PcanBus):
    """python-can's PcanBus, with PEAK status messages kept out of ``recv()``."""

    def __init__(self, *args, **kwargs) -> None:
        self.status_count = 0
        self.status_messages: deque[StatusMessage] = deque(maxlen=STATUS_KEPT)
        super().__init__(*args, **kwargs)
        self.m_objPCANBasic = _StatusFilter(self.m_objPCANBasic, self)

    def _add_status(self, status: StatusMessage) -> None:
        self.status_count += 1
        self.status_messages.append(status)
        log.info("%s", status)


def status_summary(bus) -> str | None:
    """One line about the PEAK status messages a bus filtered out, or None if
    the bus doesn't filter them (not a PCAN) or there were none."""
    count = getattr(bus, "status_count", 0)
    if not count:
        return None
    last = bus.status_messages[-1]
    return f"PEAK status messages (not frames, left out): {count}, last: {last}"
