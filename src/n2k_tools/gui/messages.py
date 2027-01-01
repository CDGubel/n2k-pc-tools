"""The messages tree: one row per decoded message, its signals below it.

A message is what a decoder recognised: a DBC message, or an NMEA 2000 PGN
from one sender (``Decoded.key``). Only complete messages count, so a Fast
Packet message shows once all its frames are in. Expanding a message shows
its signals with their latest values; a value that changed gets the same
fading highlight as a changed byte in the per-ID table.

``MessagesModel.update`` takes the engine's ``Snapshot.messages`` about ten
times a second.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import count

from PySide6.QtCore import QAbstractItemModel, QModelIndex, Qt
from PySide6.QtGui import QFont, QFontDatabase

from n2k_tools.gui.models import NEVER, quiet_rate, rate_text
from n2k_tools.gui.style import Theme, faded
from n2k_tools.sniff.decode import Signal
from n2k_tools.sniff.engine import Stats

COLUMNS = ("Message", "Source", "ID", "Count", "Rate", "Value", "Unit")
COL_MESSAGE, COL_SOURCE, COL_ID, COL_COUNT, COL_RATE, COL_VALUE, COL_UNIT = range(len(COLUMNS))

TOP = 0     # internalId of a message row; a signal row has its message's uid


def value_text(s: Signal) -> str:
    """A signal's value as shown: the value table's name, a number, or n/a."""
    if s.value is None:
        return "n/a"
    if s.text:
        return s.text
    if isinstance(s.value, float):
        return f"{s.value:.6g}"
    if isinstance(s.value, (bytes, bytearray)):
        return s.value.hex(" ").upper()
    return str(s.value)


def natural_key(text: str) -> tuple:
    """Sort 'n2k 60928 ...' before 'n2k 127250 ...': numbers by value."""
    return tuple(int(p) if p.isdigit() else p for p in re.split(r"(\d+)", text))


@dataclass
class SignalRow:
    name: str
    value: str = ""
    unit: str = ""
    changed_at: float = NEVER


@dataclass
class MessageRow:
    key: str
    uid: int                    # stable: signal rows find their message by it
    name: str = ""
    source: str = ""
    id_text: str = ""
    count: int = 0
    rate: float | None = None
    interval: float | None = None
    last_t: float = 0.0
    summary: str = ""
    problem: str = ""
    signals: list[SignalRow] = field(default_factory=list)

    def take(self, st: Stats, now: float) -> list[SignalRow] | None:
        """Copy the latest from the engine. If the signal list changed shape
        (other names, another number of signals), return the new list for
        the caller to put in place; else update the values and return None."""
        d, f = st.last_decoded, st.last_frame
        self.name = d.name
        self.source = d.detail or d.source
        self.id_text = f.id_text
        self.count, self.rate, self.interval, self.last_t = (
            st.count, st.rate, st.interval, st.last_t)
        self.summary, self.problem = d.summary(), d.problem
        new = [SignalRow(s.name, value_text(s), s.unit) for s in d.signals]
        if [s.name for s in new] != [s.name for s in self.signals]:
            return new                  # the first time, or the message changed shape
        for old, s in zip(self.signals, new):
            if s.value != old.value:
                old.value, old.changed_at = s.value, now
            old.unit = s.unit
        return None


class MessagesModel(QAbstractItemModel):
    def __init__(self, theme: Theme, clock: Callable[[], float] = time.monotonic, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.clock = clock
        self.rows: list[MessageRow] = []
        self.bus_now: float | None = None
        self._row_of_key: dict[str, int] = {}
        self._row_of_uid: dict[int, int] = {}
        self._uids = count(1)

    # Qt model interface
    def index(self, row: int, column: int, parent=QModelIndex()) -> QModelIndex:
        if not self.hasIndex(row, column, parent):
            return QModelIndex()
        if not parent.isValid():
            return self.createIndex(row, column, TOP)
        return self.createIndex(row, column, self.rows[parent.row()].uid)

    def parent(self, index: QModelIndex) -> QModelIndex:     # noqa: D102 - Qt's
        if not index.isValid() or index.internalId() == TOP:
            return QModelIndex()
        row = self._row_of_uid.get(index.internalId())
        return QModelIndex() if row is None else self.createIndex(row, 0, TOP)

    def rowCount(self, parent=QModelIndex()) -> int:            # noqa: N802
        if not parent.isValid():
            return len(self.rows)
        if parent.internalId() == TOP and parent.column() == 0:
            return len(self.rows[parent.row()].signals)
        return 0

    def columnCount(self, parent=QModelIndex()) -> int:         # noqa: N802
        return len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        return None

    def _signal(self, index: QModelIndex) -> SignalRow | None:
        row = self._row_of_uid.get(index.internalId())
        if row is None:
            return None
        signals = self.rows[row].signals
        return signals[index.row()] if index.row() < len(signals) else None

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        col = index.column()
        if index.internalId() == TOP:
            return self._message_data(self.rows[index.row()], col, role)
        s = self._signal(index)
        return None if s is None else self._signal_data(s, col, role)

    def _message_data(self, m: MessageRow, col: int, role):
        if role == Qt.ItemDataRole.DisplayRole:
            return (m.name, m.source, m.id_text, f"{m.count:,}",
                    rate_text(quiet_rate(m.rate, m.interval, m.last_t, self.bus_now)),
                    m.summary, "")[col]
        if role == Qt.ItemDataRole.ForegroundRole and col == COL_MESSAGE and m.problem:
            return self.theme.problem_text
        if role == Qt.ItemDataRole.ToolTipRole:
            if col == COL_MESSAGE and m.problem:
                return m.problem
            if col == COL_VALUE and m.summary:
                return m.summary
        if role == Qt.ItemDataRole.TextAlignmentRole and col in (COL_COUNT, COL_RATE):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.FontRole and col == COL_ID:
            return QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        return None

    def _signal_data(self, s: SignalRow, col: int, role):
        if role == Qt.ItemDataRole.DisplayRole:
            return {COL_MESSAGE: s.name, COL_VALUE: s.value, COL_UNIT: s.unit}.get(col, "")
        if col == COL_VALUE:
            bg = faded(self.theme.changed_bg, self.clock() - s.changed_at)
            if role == Qt.ItemDataRole.BackgroundRole:
                return bg
            if role == Qt.ItemDataRole.FontRole and bg is not None:
                font = QFont()
                font.setBold(True)
                return font
            if role == Qt.ItemDataRole.TextAlignmentRole:
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ForegroundRole and col == COL_VALUE and s.value == "n/a":
            return self.theme.undecoded_text
        return None

    # updates
    def update(self, messages: dict[str, Stats], bus_now: float | None = None) -> None:
        """Bring the tree up to date with the engine's per-message table."""
        now = self.clock()
        self.bus_now = bus_now
        for key in sorted(messages.keys() - self._row_of_key.keys(), key=natural_key):
            pos = self._insert_position(key)
            self.beginInsertRows(QModelIndex(), pos, pos)
            self.rows.insert(pos, MessageRow(key, next(self._uids)))
            self.endInsertRows()
            self._reindex()
        for key, st in messages.items():
            row = self._row_of_key[key]
            m = self.rows[row]
            if st.count == m.count or st.last_decoded is None:
                continue
            new = m.take(st, now)
            if new is not None:
                # the old signal rows go, the new ones come: in two steps, so
                # the view keeps the message expanded
                parent = self.index(row, 0)
                if m.signals:
                    self.beginRemoveRows(parent, 0, len(m.signals) - 1)
                    m.signals = []
                    self.endRemoveRows()
                if new:
                    self.beginInsertRows(parent, 0, len(new) - 1)
                    m.signals = new
                    self.endInsertRows()
        if self.rows:
            last = len(COLUMNS) - 1
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows) - 1, last))
            for row, m in enumerate(self.rows):
                if m.signals:       # values change, and highlights fade
                    parent = self.index(row, 0)
                    self.dataChanged.emit(self.index(0, 0, parent),
                                          self.index(len(m.signals) - 1, last, parent))

    def _insert_position(self, key: str) -> int:
        k = natural_key(key)
        for i, r in enumerate(self.rows):
            if natural_key(r.key) > k:
                return i
        return len(self.rows)

    def _reindex(self) -> None:
        self._row_of_key = {r.key: i for i, r in enumerate(self.rows)}
        self._row_of_uid = {r.uid: i for i, r in enumerate(self.rows)}

    def clear(self) -> None:
        self.beginResetModel()
        self.rows.clear()
        self._reindex()
        self.endResetModel()
