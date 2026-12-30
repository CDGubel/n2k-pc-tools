"""Decoding frames into named messages and signals.

Two decoders, tried in this order by ``DecoderChain``:

- ``DbcDecoder``: messages described in DBC files (or KCD, SYM, ARXML), with
  ``cantools``. For any CAN or CAN FD bus. A frame matches a message when
  its ID and its 11/29-bit kind are the same.
- ``N2kDecoder``: NMEA 2000, with ``nmea2000`` (the canboat database). Only
  29-bit classic frames. Fast Packet messages are put together from their
  frames; the frames before the last give a ``Decoded`` with
  ``complete=False``.

A frame neither decoder knows is shown raw.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

import cantools

from n2k_tools.raw import split_id
from n2k_tools.sniff.frame import Frame

# nmea2000 logs a warning for every PGN it doesn't know. With no logging set
# up, Python prints those on the console; a sniffer sees many of them.
logging.getLogger("nmea2000").addHandler(logging.NullHandler())
logging.getLogger("nmea2000").propagate = False


@dataclass(frozen=True, slots=True)
class Signal:
    name: str
    value: object               # a number, text or bytes; None when not available
    unit: str = ""
    text: str = ""              # the value table's name for the value, if any

    def __str__(self) -> str:
        if self.value is None:
            return f"{self.name}=n/a"
        if self.text:
            return f"{self.name}={self.text}"
        val = f"{self.value:.6g}" if isinstance(self.value, float) else str(self.value)
        return f"{self.name}={val}{' ' + self.unit if self.unit else ''}"


@dataclass(frozen=True, slots=True)
class Decoded:
    """What a decoder made of a frame.

    key identifies the message for the per-message table: the same message
    from the same sender gets the same key every time.
    """
    source: str                 # "dbc" or "n2k"
    key: str
    name: str
    signals: tuple[Signal, ...] = ()
    detail: str = ""            # for example "22 -> all P2" for NMEA 2000
    complete: bool = True       # False: a Fast Packet frame, the message isn't complete yet
    problem: str = ""           # something odd about the frame, for example too short
    failed: bool = False        # the frame matched a message but could not be decoded

    def summary(self, limit: int = 4) -> str:
        shown = [s for s in self.signals if s.value is not None][:limit]
        return ", ".join(str(s) for s in shown)


class DbcDecoder:
    """Messages from one or more DBC (or KCD, SYM, ARXML) files."""

    def __init__(self, paths: list[str | Path] | None = None) -> None:
        self.files: list[Path] = []
        self._messages: dict[tuple[int, bool], object] = {}
        for p in paths or []:
            self.add_file(p)

    def add_file(self, path: str | Path) -> int:
        """Load a file; returns how many messages it added. A message whose ID
        is already known from an earlier file replaces it."""
        path = Path(path)
        db = cantools.database.load_file(str(path), strict=False)
        for m in db.messages:
            self._messages[(m.frame_id, m.is_extended_frame)] = m
        self.files.append(path)
        return len(db.messages)

    @property
    def message_count(self) -> int:
        return len(self._messages)

    def decode(self, frame: Frame) -> Decoded | None:
        if frame.error or frame.remote:
            return None
        m = self._messages.get((frame.id, frame.extended))
        if m is None:
            return None
        key = f"dbc {frame.id_text} {m.name}"
        try:
            values = m.decode(frame.data, decode_choices=True, scaling=True,
                              allow_truncated=True, allow_excess=True)
        except Exception as e:      # cantools raises several kinds; the frame is shown anyway
            return Decoded("dbc", key, m.name, problem=f"cannot decode: {e}", failed=True)
        signals = []
        for name, v in values.items():
            sig = m.get_signal_by_name(name)
            unit = sig.unit or ""
            if hasattr(v, "name") and hasattr(v, "value"):      # NamedSignalValue
                signals.append(Signal(name, v.value, unit, str(v.name)))
            else:
                signals.append(Signal(name, v, unit))
        problem = ""
        if len(frame.data) < m.length:
            problem = f"{len(frame.data)} bytes, the DBC says {m.length}"
        return Decoded("dbc", key, m.name, tuple(signals), problem=problem)


def _plain(value: object) -> object:
    """nmea2000 gives repeated fields as a list of {name: field} dicts. Turn
    them into plain values: a list of numbers or text when each entry has one
    field, else a list of {name: value} dicts."""
    if isinstance(value, list):
        rows = []
        for entry in value:
            if isinstance(entry, dict):
                row = {k: _plain(getattr(v, "value", v)) for k, v in entry.items()}
                rows.append(next(iter(row.values())) if len(row) == 1 else row)
            else:
                rows.append(_plain(getattr(entry, "value", entry)))
        return rows
    return value


class N2kDecoder:
    """NMEA 2000 messages. Keeps the Fast Packet state between frames."""

    def __init__(self) -> None:
        from nmea2000 import NMEA2000Decoder
        self._decoder = NMEA2000Decoder()

    def decode(self, frame: Frame) -> Decoded | None:
        if frame.error or frame.remote or frame.fd or not frame.extended:
            return None
        priority, pgn, src, dst = split_id(frame.id)
        detail = f"{src} -> {'all' if dst == 255 else dst} P{priority}"
        try:
            msg = self._decoder.decode(frame.to_message())
        except Exception as e:
            return Decoded("n2k", f"n2k {pgn} from {src}", f"PGN {pgn}", detail=detail,
                           problem=f"cannot decode: {e}", failed=True)
        if msg is None:
            if self._decoder.is_fast_pgn(pgn):
                return Decoded("n2k", f"n2k {pgn} from {src}", f"PGN {pgn}",
                               detail=detail, complete=False)
            return None             # a PGN the canboat database doesn't have
        signals = tuple(
            Signal("list" if f.id == "##list##" else f.id, _plain(f.value), f.unit_of_measurement or "")
            for f in msg.fields if not f.id.startswith("reserved"))
        return Decoded("n2k", f"n2k {msg.PGN} from {msg.source}",
                       f"PGN {msg.PGN} {msg.description}", signals, detail)


@dataclass
class DecoderChain:
    """Tries the DBC decoder first, then NMEA 2000 when it is on."""
    dbc: DbcDecoder = field(default_factory=DbcDecoder)
    n2k: N2kDecoder | None = None

    def decode(self, frame: Frame) -> Decoded | None:
        d = self.dbc.decode(frame)
        if d is not None:
            return d
        if self.n2k is not None:
            return self.n2k.decode(frame)
        return None
