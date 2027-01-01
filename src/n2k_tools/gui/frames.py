"""The frames list: every frame in order, the newest at the bottom.

``FramesModel`` keeps the last ``MAX_FRAMES`` events and a filtered view of
them. Both are in arrival order, each event numbered, so when the oldest
events drop out the filtered view drops them from its front as well: no
search through 100,000 rows.

``FramesPanel`` is the list with its own bar:

- **Filter**: text matched, case ignored, against the ID, the flags, the
  name and the signals; **Errors only** shows only error frames.
- **Pause** freezes the list; frames still arrive, are counted and kept
  (up to MAX_FRAMES), and appear on resume.
- **Follow** keeps the newest frame in view. Scrolling up turns it off.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QTimer
from PySide6.QtGui import QFontDatabase, QFontMetrics
from PySide6.QtWidgets import (
    QCheckBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QTableView, QVBoxLayout, QWidget,
)

from n2k_tools.gui.style import Theme
from n2k_tools.sniff.engine import Event

MAX_FRAMES = 100_000
FILTER_DELAY_MS = 250       # filter once typing pauses, not at every key

COLUMNS = ("Time", "ID", "Flags", "Len", "Name", "Signals", "Data")
COL_TIME, COL_ID, COL_FLAGS, COL_LEN, COL_NAME, COL_SIGNALS, COL_DATA = range(len(COLUMNS))


@dataclass(slots=True)
class Entry:
    seq: int
    event: Event
    _search: str | None = None      # what the filter looks in, made once when first needed

    @property
    def name(self) -> str:
        d = self.event.decoded
        if d is None:
            return ""
        return d.name if d.complete else f"{d.name} (part)"

    @property
    def signals(self) -> str:
        d = self.event.decoded
        if d is None:
            return ""
        return d.problem or d.summary()

    def matches(self, text: str, errors_only: bool) -> bool:
        f = self.event.frame
        if errors_only and not f.error:
            return False
        if not text:
            return True
        if self._search is None:
            self._search = " ".join((f.id_text, f.flags_text, self.name, self.signals)).lower()
        return text in self._search


class FramesModel(QAbstractTableModel):
    def __init__(self, theme: Theme, max_frames: int = MAX_FRAMES, parent=None):
        super().__init__(parent)
        self.theme = theme
        self.max_frames = max_frames
        self.all: deque[Entry] = deque()
        self.shown: deque[Entry] = deque()
        self.text = ""
        self.errors_only = False
        self._seq = 0

    # Qt model interface
    def rowCount(self, parent=QModelIndex()) -> int:            # noqa: N802
        return 0 if parent.isValid() else len(self.shown)

    def columnCount(self, parent=QModelIndex()) -> int:         # noqa: N802
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        return None

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        e, col = self.shown[index.row()], index.column()
        f, d = e.event.frame, e.event.decoded
        if role == Qt.ItemDataRole.DisplayRole:
            if col == COL_TIME:
                return f.time_text
            if col == COL_ID:
                return f.id_text
            if col == COL_FLAGS:
                return f.flags_text
            if col == COL_LEN:
                return str(f.length)
            if col == COL_NAME:
                return e.name
            if col == COL_SIGNALS:
                return e.signals
            return f.data_text
        if role == Qt.ItemDataRole.ForegroundRole:
            if f.error:
                return self.theme.error_text
            if col == COL_FLAGS and f.fd:
                return self.theme.fd_tag
            if col == COL_SIGNALS and d is not None and d.problem:
                return self.theme.problem_text
            if col in (COL_ID, COL_NAME) and (d is None or not d.complete):
                return self.theme.undecoded_text
        if role == Qt.ItemDataRole.BackgroundRole and f.error:
            return self.theme.error_row
        if role == Qt.ItemDataRole.ToolTipRole and col in (COL_SIGNALS, COL_DATA):
            return e.signals if col == COL_SIGNALS else f.data_text
        if role == Qt.ItemDataRole.TextAlignmentRole and col == COL_LEN:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.FontRole and col in (COL_TIME, COL_ID, COL_DATA):
            return QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        return None

    # updates
    def add(self, events: Iterable[Event]) -> None:
        """Add events at the end; the oldest drop out past max_frames."""
        new = []
        for ev in events:
            self._seq += 1
            new.append(Entry(self._seq, ev))
        if not new:
            return
        new = new[-self.max_frames:]
        self.all.extend(new)
        drop = len(self.all) - self.max_frames
        for _ in range(max(drop, 0)):
            self.all.popleft()
        oldest = self.all[0].seq
        gone = 0
        while gone < len(self.shown) and self.shown[gone].seq < oldest:
            gone += 1
        if gone:
            self.beginRemoveRows(QModelIndex(), 0, gone - 1)
            for _ in range(gone):
                self.shown.popleft()
            self.endRemoveRows()
        text = self.text
        matching = [e for e in new if e.matches(text, self.errors_only)]
        if matching:
            first = len(self.shown)
            self.beginInsertRows(QModelIndex(), first, first + len(matching) - 1)
            self.shown.extend(matching)
            self.endInsertRows()

    def set_filter(self, text: str, errors_only: bool) -> None:
        self.text, self.errors_only = text.strip().lower(), errors_only
        self.beginResetModel()
        self.shown = deque(e for e in self.all if e.matches(self.text, self.errors_only))
        self.endResetModel()

    def clear(self) -> None:
        self.beginResetModel()
        self.all.clear()
        self.shown.clear()
        self.endResetModel()


class FramesPanel(QWidget):
    def __init__(self, theme: Theme, max_frames: int = MAX_FRAMES, parent=None):
        super().__init__(parent)
        self.model = FramesModel(theme, max_frames, self)
        self.pending: deque[Event] = deque(maxlen=max_frames)   # arrived while paused
        self.pending_total = 0
        self._following = False         # True while this panel scrolls the list itself

        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter: ID, name or signal text")
        self.filter_edit.setClearButtonEnabled(True)
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(FILTER_DELAY_MS)
        self._filter_timer.timeout.connect(self._filter_changed)
        self.filter_edit.textChanged.connect(lambda _t: self._filter_timer.start())
        self.errors_check = QCheckBox("Errors only")
        self.errors_check.toggled.connect(self._filter_changed)
        self.pause_check = QCheckBox("Pause")
        self.pause_check.setToolTip("Freeze the list; frames are still counted and kept")
        self.pause_check.toggled.connect(self._pause_toggled)
        self.follow_check = QCheckBox("Follow")
        self.follow_check.setChecked(True)
        self.follow_check.setToolTip("Keep the newest frame in view; scrolling up turns it off")
        self.follow_check.toggled.connect(lambda on: on and self._scroll_to_end())
        self.count_label = QLabel("")

        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.addWidget(QLabel("Frames"))
        bar.addWidget(self.filter_edit, 1)
        for w in (self.errors_check, self.pause_check, self.follow_check, self.count_label):
            bar.addWidget(w)

        self.table = QTableView()
        self.table.setModel(self.model)
        rows = self.table.verticalHeader()
        rows.setVisible(False)
        # compact rows of one fixed height: cheap to scroll through 100,000
        rows.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        rows.setDefaultSectionSize(self.table.fontMetrics().height() + 6)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setWordWrap(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        fixed = QFontMetrics(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        text = self.table.fontMetrics()
        for col, width in ((COL_TIME, fixed.horizontalAdvance("00:00:00.000")),
                           (COL_ID, fixed.horizontalAdvance("00000000")),
                           (COL_FLAGS, text.horizontalAdvance("FD BRS ESI")),
                           (COL_LEN, text.horizontalAdvance("Len")),
                           (COL_NAME, text.horizontalAdvance("0" * 30)),
                           (COL_SIGNALS, text.horizontalAdvance("0" * 40))):
            header.resizeSection(col, width + 20)
        header.setStretchLastSection(True)
        self.table.verticalScrollBar().valueChanged.connect(self._scrolled)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(bar)
        layout.addWidget(self.table, 1)
        self._update_count()

    @property
    def paused(self) -> bool:
        return self.pause_check.isChecked()

    def add(self, events: list[Event]) -> None:
        """The events since the last refresh."""
        if not events:
            return
        if self.paused:
            self.pending.extend(events)
            self.pending_total += len(events)
        else:
            self._add_to_list(events)
        self._update_count()

    def _add_to_list(self, events) -> None:
        # Rows dropping out at the top move the scroll bar too: that's not
        # the user scrolling, so it mustn't turn Follow off.
        self._following = True
        try:
            self.model.add(events)
            if self.follow_check.isChecked():
                self.table.scrollToBottom()
        finally:
            self._following = False

    def clear(self) -> None:
        self.pending.clear()
        self.pending_total = 0
        self.model.clear()
        self._update_count()

    def _pause_toggled(self, paused: bool) -> None:
        if not paused and self.pending:
            self._add_to_list(self.pending)
            self.pending.clear()
        self.pending_total = 0
        self._update_count()

    def _filter_changed(self, *_args) -> None:
        self._filter_timer.stop()
        self.model.set_filter(self.filter_edit.text(), self.errors_check.isChecked())
        if self.follow_check.isChecked():
            self._scroll_to_end()
        self._update_count()

    def _scroll_to_end(self) -> None:
        self._following = True
        self.table.scrollToBottom()
        self._following = False

    def _scrolled(self, value: int) -> None:
        bar = self.table.verticalScrollBar()
        if not self._following and value < bar.maximum() and self.follow_check.isChecked():
            self.follow_check.setChecked(False)

    def _update_count(self) -> None:
        m = self.model
        filtered = m.text or m.errors_only
        text = f"{len(m.shown):,} of {len(m.all):,} shown" if filtered else f"{len(m.all):,} kept"
        if self.paused:
            text += f"; paused, {self.pending_total:,} new"
        self.count_label.setText(text)
