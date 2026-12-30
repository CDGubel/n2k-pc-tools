"""One CAN or CAN FD frame, the same whatever adapter or log file it came from."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

import can

# Valid CAN FD data lengths. A classic frame carries 0 to 8 bytes.
FD_LENGTHS = (0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64)


@dataclass(frozen=True, slots=True)
class Frame:
    """A received (or sent) frame.

    t is the PC's wall-clock time in seconds since the epoch, as
    ``time.time()`` gives it: every adapter here stamps frames that way.
    """
    t: float
    id: int
    data: bytes = b""
    extended: bool = True
    fd: bool = False
    brs: bool = False           # bit rate switch: the data phase ran at the data bit rate
    esi: bool = False           # error state indicator: the sender was error passive
    remote: bool = False
    error: bool = False         # an error frame reported by the adapter
    rx: bool = True             # False: a frame this PC sent
    dlc: int | None = None      # remote frames: the requested length; else None
    channel: str = ""

    def __post_init__(self) -> None:
        if not self.error:
            limit = 0x1FFFFFFF if self.extended else 0x7FF
            if not 0 <= self.id <= limit:
                raise ValueError(f"ID 0x{self.id:X} too large for a "
                                 f"{'29' if self.extended else '11'}-bit frame")
            if self.fd and len(self.data) not in FD_LENGTHS:
                raise ValueError(f"{len(self.data)} is not a CAN FD data length")
            if not self.fd and len(self.data) > 8:
                raise ValueError(f"{len(self.data)} data bytes in a classic frame")

    @property
    def length(self) -> int:
        return self.dlc if self.remote and self.dlc is not None else len(self.data)

    @property
    def id_text(self) -> str:
        """The ID in hex, 8 digits for 29-bit IDs and 3 for 11-bit ones."""
        return f"{self.id:08X}" if self.extended else f"{self.id:03X}"

    @property
    def flags_text(self) -> str:
        """'FD BRS ESI', 'R' or 'ERR', as applicable; '' for a plain classic frame."""
        if self.error:
            return "ERR"
        parts = []
        if self.fd:
            parts.append("FD")
        if self.brs:
            parts.append("BRS")
        if self.esi:
            parts.append("ESI")
        if self.remote:
            parts.append("R")
        return " ".join(parts)

    @property
    def data_text(self) -> str:
        return " ".join(f"{b:02X}" for b in self.data)

    @property
    def time_text(self) -> str:
        """Local time of day, hh:mm:ss.mmm."""
        t = dt.datetime.fromtimestamp(self.t)
        return f"{t:%H:%M:%S}.{t.microsecond // 1000:03d}"

    @classmethod
    def from_message(cls, msg: can.Message, channel: str = "") -> Frame:
        """From a python-can Message. A Message without a timestamp gets 0."""
        return cls(
            t=msg.timestamp or 0.0,
            id=msg.arbitration_id,
            data=b"" if msg.is_remote_frame else bytes(msg.data),
            extended=msg.is_extended_id,
            fd=msg.is_fd,
            brs=msg.bitrate_switch,
            esi=msg.error_state_indicator,
            remote=msg.is_remote_frame,
            error=msg.is_error_frame,
            rx=msg.is_rx,
            dlc=msg.dlc if msg.is_remote_frame else None,
            channel=channel or ("" if msg.channel is None else str(msg.channel)),
        )

    def to_message(self) -> can.Message:
        return can.Message(
            timestamp=self.t,
            arbitration_id=self.id,
            is_extended_id=self.extended,
            is_fd=self.fd,
            bitrate_switch=self.brs,
            error_state_indicator=self.esi,
            is_remote_frame=self.remote,
            is_error_frame=self.error,
            is_rx=self.rx,
            dlc=self.length,
            data=self.data,
            channel=self.channel or None,
        )
