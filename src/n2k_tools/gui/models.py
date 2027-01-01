"""The per-ID table: one row per CAN ID, with the bytes that changed marked.

``PerIdModel.update`` takes the engine's ``Snapshot.ids`` about ten times a
second. For each row it compares the new data with what it showed before
and notes when each byte last changed; ``ByteDelegate`` draws those bytes
bold, on a background that fades out over ``style.CHANGE_FADE_S``.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRect, QSize, Qt
from PySide6.QtGui import QFont, QFontDatabase, QFontMetrics, QPainter
from PySide6.QtWidgets import QApplication, QStyle, QStyledItemDelegate, QStyleOptionViewItem

from n2k_tools.gui.style import Theme, faded
from n2k_tools.sniff.engine import Stats

COLUMNS = ("ID", "Flags", "Len", "Count", "Rate", "Name", "Data")
COL_ID, COL_FLAGS, COL_LEN, COL_COUNT, COL_RATE, COL_NAME, COL_DATA = range(len(COLUMNS))

BYTES_ROLE = Qt.ItemDataRole.UserRole + 1     # (data, changed_at) for the Data column

NEVER = float("-inf")

# A row's rate shows "-" once no frame came for this many of its intervals,
# and at least QUIET_MIN_S: after Stop, or when the sender goes quiet.
QUIET_INTERVALS = 3
QUIET_MIN_S = 2.0


def quiet_rate(rate: float | None, interval: float | None, last_t: float,
               bus_now: float | None) -> float | None:
    """The rate, or None once the sender has gone quiet: no frame for
    QUIET_INTERVALS of its intervals, and at least QUIET_MIN_S. With no
    clock (bus_now None) the rate as it is."""
    if rate is None or bus_now is None:
        return rate
    age = bus_now - last_t
    if age < -QUIET_MIN_S:
        # the row's last frame is later than the clock: it came from another
        # source (live frames, then an older log replayed), so it's quiet here
        return None
    quiet_after = max(QUIET_INTERVALS * (interval or 0.0), QUIET_MIN_S)
    return None if age > quiet_after else rate


@dataclass
class Row:
    key: tuple[int, bool]
    id_text: str = ""
    flags: str = ""
    length: int = 0
    count: int = 0
    rate: float | None = None
    last_t: float = 0.0             # bus time of the latest frame
    interval: float | None = None   # smoothed seconds between frames
    name: str = ""
    problem: str = ""
    data: bytes = b""
    changed_at: list[float] = field(default_factory=list)

    def rate_at(self, bus_now: float | None) -> float | None:
        return quiet_rate(self.rate, self.interval, self.last_t, bus_now)

    def take(self, st: Stats, now: float) -> None:
        f = st.last_frame
        if self.count:      # the first frame of a row marks nothing as changed
            old = self.data
            self.changed_at = [
                now if i >= len(old) or b != old[i] else
                (self.changed_at[i] if i < len(self.changed_at) else NEVER)
                for i, b in enumerate(f.data)]
        else:
            self.changed_at = [NEVER] * len(f.data)
        self.id_text, self.flags, self.length = f.id_text, f.flags_text, f.length
        self.count, self.rate, self.data = st.count, st.rate, f.data
        self.last_t, self.interval = st.last_t, st.interval
        self.take_decoded(st.last_decoded)

    def take_decoded(self, d) -> bool:
        """Name and problem from a decoded message (None: not decoded).
        True if they changed."""
        name = d.name if d is not None else ""
        problem = d.problem if d is not None else ""
        changed = (name, problem) != (self.name, self.problem)
        self.name, self.problem = name, problem
        return changed


def rate_text(rate: float | None) -> str:
    if rate is None:
        return "-"
    if rate == float("inf"):
        return "burst"
    if rate < 0.1:      # slow senders, such as the once-a-minute Heartbeat
        return f"{rate * 60:.1f}/min"
    return f"{rate:.1f}/s" if rate < 100 else f"{rate:.0f}/s"


class PerIdModel(QAbstractTableModel):
    def __init__(self, theme: Theme, clock: Callable[[], float] = time.monotonic, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.clock = clock
        self.rows: list[Row] = []
        self.bus_now: float | None = None     # bus time for the rates; None: no check
        self._index: dict[tuple[int, bool], int] = {}

    # Qt model interface
    def rowCount(self, parent=QModelIndex()) -> int:            # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:         # noqa: N802
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        return None

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        r, col = self.rows[index.row()], index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return (r.id_text, r.flags, str(r.length), f"{r.count:,}", rate_text(r.rate_at(self.bus_now)),
                    r.name, r.data.hex(" ").upper())[col]
        if role == BYTES_ROLE and col == COL_DATA:
            return r.data, r.changed_at
        if role == Qt.ItemDataRole.ForegroundRole:
            if col == COL_FLAGS and "FD" in r.flags:
                return self.theme.fd_tag
            if col == COL_NAME and r.problem:
                return self.theme.problem_text
            if col in (COL_ID, COL_NAME) and not r.name:
                return self.theme.undecoded_text
        if role == Qt.ItemDataRole.ToolTipRole and col == COL_NAME:
            return r.problem or (None if r.name else "not decoded")
        if role == Qt.ItemDataRole.TextAlignmentRole and col in (COL_LEN, COL_COUNT, COL_RATE):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.FontRole and col in (COL_ID, COL_DATA):
            return QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        return None

    # updates
    def update(self, ids: dict[tuple[int, bool], Stats], bus_now: float | None = None) -> None:
        """Bring the rows up to date with the engine's per-ID table.

        ``bus_now`` is the time on the frames' clock (the PC clock live, the
        log's clock in a replay); rows quiet for too long show no rate."""
        now = self.clock()
        self.bus_now = bus_now
        for key in sorted(ids.keys() - self._index.keys()):
            pos = self._insert_position(key)
            self.beginInsertRows(QModelIndex(), pos, pos)
            self.rows.insert(pos, Row(key))
            self.endInsertRows()
            self._index = {r.key: i for i, r in enumerate(self.rows)}
        for key, st in ids.items():
            row = self.rows[self._index[key]]
            if st.count != row.count:
                row.take(st, now)
            else:       # no new frame, but the decoders may have changed (NMEA 2000 off, a DBC)
                row.take_decoded(st.last_decoded)
        if self.rows:
            # every row: counts change, and highlights fade
            self.dataChanged.emit(self.index(0, 0),
                                  self.index(len(self.rows) - 1, len(COLUMNS) - 1))

    def _insert_position(self, key: tuple[int, bool]) -> int:
        for i, r in enumerate(self.rows):
            if r.key > key:
                return i
        return len(self.rows)

    def clear(self) -> None:
        self.beginResetModel()
        self.rows.clear()
        self._index.clear()
        self.endResetModel()


class ByteDelegate(QStyledItemDelegate):
    """Draws the Data column byte by byte: changed bytes bold, on a fading
    background."""

    def __init__(self, model: PerIdModel, parent=None):
        super().__init__(parent)
        self.model = model

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        value = index.data(BYTES_ROLE)
        if value is None:
            super().paint(painter, option, index)
            return
        data, changed_at = value
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)

        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        bold = QFont(font)
        bold.setBold(True)
        step = QFontMetrics(bold).horizontalAdvance("00 ")
        cell = QFontMetrics(bold).horizontalAdvance("00")
        now = self.model.clock()
        rect = opt.rect.adjusted(4, 0, 0, 0)
        painter.save()
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        text_color = opt.palette.highlightedText().color() if selected else opt.palette.text().color()
        for i, b in enumerate(data):
            x = rect.left() + i * step
            if x > opt.rect.right():
                break
            age = now - (changed_at[i] if i < len(changed_at) else NEVER)
            box = QRect(x - 1, rect.top() + 1, cell + 2, rect.height() - 2)
            bg = faded(self.model.theme.changed_bg, age)
            if bg is not None:
                painter.fillRect(box, bg)
            painter.setFont(bold if bg is not None else font)
            painter.setPen(text_color)
            painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), f"{b:02X}")
        painter.restore()

    def sizeHint(self, option: QStyleOptionViewItem, index: QModelIndex) -> QSize:  # noqa: N802
        value = index.data(BYTES_ROLE)
        n = len(value[0]) if value else 8
        font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        font.setBold(True)
        return QSize(8 + QFontMetrics(font).horizontalAdvance("00 ") * max(n, 8),
                     super().sizeHint(option, index).height())
