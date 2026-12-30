"""Log files: candump .log (CAN and CAN FD) and Yacht Devices RAW (NMEA 2000).

candump .log, the format Linux's ``candump -l`` writes, one frame a line:

    (1766923875.123456) can0 09F11216#01AF00FF7FFF7FFC     classic, 29-bit ID
    (1766923875.123456) can0 123#DEADBEEF                  classic, 11-bit ID
    (1766923875.123456) can0 00FD0016##3<64 bytes in hex>  CAN FD; the digit is
                                                           the flags: 1 BRS, 2 ESI
    (1766923875.123456) can0 123#R4                        remote frame, length 4
    (1766923875.123456) can0 20000004#0000...              error frame (CAN_ERR_FLAG)

The time is seconds since the epoch, so the date is kept. python-can,
SavvyCAN and can-utils' canplayer read it.

Yacht Devices RAW, the format canboat's analyzer and ``nmea2000-cli`` read:

    12:11:15.660 R 09F11216 01 AF 00 FF 7F FF 7F FC

It has only the time of day and holds only 29-bit classic frames; other
frames are skipped when writing. When reading, the date comes from the
caller (default: today).
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterator
from pathlib import Path
from typing import TextIO

from n2k_tools.sniff.frame import Frame

CAN_ERR_FLAG = 0x20000000
CANFD_BRS, CANFD_ESI = 0x01, 0x02

_CANDUMP = re.compile(r"^\((\d+\.\d+)\)\s+(\S+)\s+([0-9A-Fa-f]+)#(.*)$")
_YD = re.compile(r"^(\d\d):(\d\d):(\d\d)\.(\d{3})\s+([RT])\s+([0-9A-Fa-f]{1,8})((?:\s+[0-9A-Fa-f]{2})*)\s*$")


# ----------------------------------------------------------------- candump

def candump_line(frame: Frame, interface: str = "") -> str:
    iface = interface or frame.channel or "can0"
    if frame.error:
        can_id = f"{(frame.id | CAN_ERR_FLAG) & 0x3FFFFFFF:08X}"
        return f"({frame.t:.6f}) {iface} {can_id}#{frame.data.hex().upper()}"
    if frame.remote:
        return f"({frame.t:.6f}) {iface} {frame.id_text}#R{frame.length if frame.length else ''}"
    if frame.fd:
        flags = (CANFD_BRS if frame.brs else 0) | (CANFD_ESI if frame.esi else 0)
        return f"({frame.t:.6f}) {iface} {frame.id_text}##{flags:X}{frame.data.hex().upper()}"
    return f"({frame.t:.6f}) {iface} {frame.id_text}#{frame.data.hex().upper()}"


def parse_candump_line(line: str) -> Frame | None:
    """A Frame from one candump .log line; None for a blank or comment line.
    Raises ValueError for a line that isn't candump .log."""
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    m = _CANDUMP.match(line)
    if not m:
        raise ValueError(f"not a candump .log line: {line!r}")
    t, iface, id_hex, rest = float(m.group(1)), m.group(2), m.group(3), m.group(4)
    raw_id = int(id_hex, 16)
    extended = len(id_hex) > 3
    if extended and raw_id & CAN_ERR_FLAG:
        return Frame(t, raw_id & ~CAN_ERR_FLAG & 0x1FFFFFFF, bytes.fromhex(rest),
                     extended=True, error=True, channel=iface)
    if rest.startswith("#"):                            # CAN FD
        flags = int(rest[1], 16)
        return Frame(t, raw_id, bytes.fromhex(rest[2:]), extended=extended, fd=True,
                     brs=bool(flags & CANFD_BRS), esi=bool(flags & CANFD_ESI), channel=iface)
    if rest[:1] in ("R", "r"):
        dlc = int(rest[1:], 16) if rest[1:] else 0
        return Frame(t, raw_id, b"", extended=extended, remote=True, dlc=dlc, channel=iface)
    return Frame(t, raw_id, bytes.fromhex(rest), extended=extended, channel=iface)


# ------------------------------------------------------------------ YD RAW

def yd_line(frame: Frame) -> str | None:
    """The frame as a YD RAW line, or None if YD RAW can't hold it."""
    if frame.error or frame.remote or frame.fd or not frame.extended:
        return None
    return f"{frame.time_text} {'R' if frame.rx else 'T'} {frame.id:08X} {frame.data_text}".rstrip()


def parse_yd_line(line: str, date: dt.date | None = None) -> Frame | None:
    """A Frame from one YD RAW line; None for a blank line. Raises ValueError
    for a line that isn't YD RAW."""
    line = line.strip()
    if not line:
        return None
    m = _YD.match(line)
    if not m:
        raise ValueError(f"not a YD RAW line: {line!r}")
    h, mi, s, ms = (int(m.group(i)) for i in range(1, 5))
    day = date or dt.date.today()
    t = dt.datetime(day.year, day.month, day.day, h, mi, s, ms * 1000).timestamp()
    data = bytes.fromhex(m.group(7).replace(" ", "").replace("\t", ""))
    return Frame(t, int(m.group(6), 16), data, extended=True, rx=m.group(5) == "R")


# ------------------------------------------------------------------- files

def log_format(path: str | Path) -> str:
    """'candump' for .log, 'yd' for anything else (.txt, .raw, ...)."""
    return "candump" if Path(path).suffix.lower() == ".log" else "yd"


class LogWriter:
    """Writes frames to a file in the format its name says (see log_format)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.format = log_format(self.path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._file: TextIO | None = self.path.open("w", encoding="ascii", newline="\n")
        self.written = 0
        self.skipped = 0            # frames the format can't hold (YD RAW: 11-bit, FD, ...)

    def write(self, frame: Frame) -> None:
        if self._file is None:
            return
        line = candump_line(frame) if self.format == "candump" else yd_line(frame)
        if line is None:
            self.skipped += 1
            return
        self._file.write(line + "\n")
        self.written += 1

    def flush(self) -> None:
        if self._file:
            self._file.flush()

    def close(self) -> None:
        if self._file:
            self._file.close()
            self._file = None

    def __enter__(self) -> LogWriter:
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def read_log(path: str | Path, date: dt.date | None = None) -> Iterator[Frame]:
    """The frames in a candump .log or YD RAW file. The format is taken from
    the first line that isn't blank. date: for YD RAW only (default: the
    file's modification date)."""
    path = Path(path)
    if date is None:
        date = dt.date.fromtimestamp(path.stat().st_mtime)
    fmt = None
    with path.open(encoding="ascii", errors="replace") as f:
        for n, line in enumerate(f, 1):
            stripped = line.strip()
            if not stripped:
                continue
            if fmt is None:
                fmt = "candump" if stripped.startswith("(") else "yd"
            try:
                frame = (parse_candump_line(stripped) if fmt == "candump"
                         else parse_yd_line(stripped, date))
            except ValueError as e:
                raise ValueError(f"{path}, line {n}: {e}") from None
            if frame is not None:
                yield frame
