"""NMEA 2000 at the frame level: IDs, ISO NAMEs, Fast Packet reassembly.

Used by scripts that must control every frame they send (for example the node
checker, which sends ISO Requests from its own claimed address instead of
going through N2KDevice).
"""

from __future__ import annotations

from dataclasses import dataclass

# PGNs this module reassembles as Fast Packet. Every other PGN is taken as a
# single frame. Enough for network management; not a full list.
FAST_PACKET_PGNS = frozenset({126208, 126464, 126720, 126996, 126998})

NULL_ADDRESS = 254
BROADCAST = 255


def make_id(priority: int, pgn: int, source: int, dest: int = BROADCAST) -> int:
    """29-bit ID from its fields, with the PDU1/PDU2 rule."""
    dp_pf_ps = pgn & 0x3FFFF
    if ((pgn >> 8) & 0xFF) < 240:                  # PDU1: PS is the destination
        dp_pf_ps = (pgn & 0x3FF00) | (dest & 0xFF)
    return ((priority & 7) << 26) | (dp_pf_ps << 8) | (source & 0xFF)


# ---------------------------------------------------------------- ISO NAME

@dataclass(frozen=True)
class Name:
    unique_number: int
    manufacturer_code: int
    device_instance: int = 0
    device_function: int = 130
    device_class: int = 25
    system_instance: int = 0
    industry_group: int = 4
    arbitrary_address_capable: bool = True
    reserved_bit: int = 0      # bit 48; nmea2000 (Python) sets it, the C++ library does not

    def to_int(self) -> int:
        return ((self.unique_number & 0x1FFFFF)
                | (self.manufacturer_code & 0x7FF) << 21
                | (self.device_instance & 0xFF) << 32
                | (self.device_function & 0xFF) << 40
                | (self.reserved_bit & 1) << 48
                | (self.device_class & 0x7F) << 49
                | (self.system_instance & 0xF) << 56
                | (self.industry_group & 0x7) << 60
                | int(self.arbitrary_address_capable) << 63)

    def to_bytes(self) -> bytes:
        return self.to_int().to_bytes(8, "little")

    @classmethod
    def from_int(cls, n: int) -> Name:
        return cls(unique_number=n & 0x1FFFFF,
                   manufacturer_code=(n >> 21) & 0x7FF,
                   device_instance=(n >> 32) & 0xFF,
                   device_function=(n >> 40) & 0xFF,
                   reserved_bit=(n >> 48) & 1,
                   device_class=(n >> 49) & 0x7F,
                   system_instance=(n >> 56) & 0xF,
                   industry_group=(n >> 60) & 0x7,
                   arbitrary_address_capable=bool(n >> 63))

    @classmethod
    def from_bytes(cls, data: bytes) -> Name:
        return cls.from_int(int.from_bytes(data[:8], "little"))

    def describe(self) -> str:
        return (f"0x{self.to_int():016X} (unique {self.unique_number}, "
                f"manufacturer {self.manufacturer_code}, function {self.device_function}, "
                f"class {self.device_class}, instance {self.device_instance})")


# ------------------------------------------------------------- Messages

@dataclass
class Message:
    """One complete NMEA 2000 message (a single frame, or a reassembled Fast Packet)."""
    t: float
    priority: int
    pgn: int
    source: int
    dest: int
    data: bytes


def split_id(can_id: int) -> tuple[int, int, int, int]:
    """(priority, PGN, source, destination), with the PDU1/PDU2 rule."""
    priority = (can_id >> 26) & 0x7
    source = can_id & 0xFF
    dp_pf_ps = (can_id >> 8) & 0x3FFFF
    if ((dp_pf_ps >> 8) & 0xFF) < 240:
        return priority, dp_pf_ps & 0x3FF00, source, dp_pf_ps & 0xFF
    return priority, dp_pf_ps, source, BROADCAST


class Assembler:
    """Turns frames into messages. Fast Packet frames are collected per
    (PGN, source, destination) until the declared length is reached."""

    def __init__(self) -> None:
        self._open: dict[tuple[int, int, int], tuple[int, int, int, bytearray]] = {}

    def add(self, t: float, can_id: int, data: bytes) -> Message | None:
        priority, pgn, source, dest = split_id(can_id)
        if pgn not in FAST_PACKET_PGNS:
            return Message(t, priority, pgn, source, dest, bytes(data))

        key = (pgn, source, dest)
        seq, frame_no = data[0] >> 5, data[0] & 0x1F
        if frame_no == 0:
            if len(data) < 2:
                return None
            self._open[key] = (seq, 1, data[1], bytearray(data[2:]))
        else:
            entry = self._open.get(key)
            if entry is None or entry[0] != seq or entry[1] != frame_no:
                self._open.pop(key, None)          # lost a frame: drop the message
                return None
            self._open[key] = (seq, frame_no + 1, entry[2], entry[3] + data[1:])
        seq, _next, length, buf = self._open[key]
        if len(buf) >= length:
            del self._open[key]
            return Message(t, priority, pgn, source, dest, bytes(buf[:length]))
        return None


# --------------------------------------------------------------- decoders

def iso_request_data(pgn: int) -> bytes:
    return pgn.to_bytes(3, "little")


def product_info(data: bytes) -> dict[str, object]:
    """PGN 126996 fields (134 bytes)."""
    def text(a: int, b: int) -> str:
        return data[a:b].split(b"\xff")[0].rstrip(b"\x00 ").decode("ascii", "replace")
    return {
        "length": len(data),
        "n2k_version": int.from_bytes(data[0:2], "little"),
        "product_code": int.from_bytes(data[2:4], "little"),
        "model_id": text(4, 36),
        "software_version": text(36, 68),
        "model_version": text(68, 100),
        "serial_code": text(100, 132),
        "certification_level": data[132] if len(data) > 132 else None,
        "load_equivalency": data[133] if len(data) > 133 else None,
    }


def pgn_list(data: bytes) -> tuple[int, list[int]]:
    """PGN 126464: (function code: 0 = transmit, 1 = receive, PGNs)."""
    pgns = [int.from_bytes(data[i:i + 3], "little") for i in range(1, len(data) - 2, 3)]
    return data[0], [p for p in pgns if p != 0xFFFFFF]


def iso_ack(data: bytes) -> tuple[int, int]:
    """PGN 59392: (control: 0 = ACK, 1 = NAK, 2 = access denied, 3 = busy; PGN)."""
    return data[0], int.from_bytes(data[5:8], "little")
