"""The messages tree and the frames list (GUI step 2b-1), with no screen."""

from pathlib import Path

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QModelIndex, Qt  # noqa: E402

from n2k_tools.gui import messages as M  # noqa: E402
from n2k_tools.gui.frames import FramesModel, FramesPanel  # noqa: E402
from n2k_tools.gui.style import LIGHT  # noqa: E402
from n2k_tools.sniff.decode import DbcDecoder, DecoderChain, N2kDecoder  # noqa: E402
from n2k_tools.sniff.engine import Engine  # noqa: E402
from n2k_tools.sniff.frame import Frame  # noqa: E402

DBC = Path(__file__).parent.parent / "dbc" / "h723zg_fd_test.dbc"
HEADING = 0x09F11216
ADDRESS_CLAIM = 0x18EEFF16
CLAIM_DATA = bytes.fromhex("0200C0FF008232C0")
BOARD = 0x00FD0016


def heading(sid: int) -> bytes:
    return bytes([sid & 0xFF, 0xAF, 0x00, 0xFF, 0x7F, 0xFF, 0x7F, 0xFC])


def fd_pattern(counter: int) -> bytes:
    return bytes((counter + i) & 0xFF if i >= 4 else (counter >> (8 * i)) & 0xFF for i in range(64))


def engine() -> Engine:
    dbc = DbcDecoder()
    dbc.add_file(DBC)
    return Engine(decoders=DecoderChain(dbc=dbc, n2k=N2kDecoder()))


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def show(model, row, col, parent=QModelIndex()):
    return model.index(row, col, parent).data()


# ---------------------------------------------------------- messages tree

def test_messages_tree_rows_and_signals(qtmodeltester):
    e = engine()
    model = M.MessagesModel(LIGHT, clock=Clock())
    e.process(Frame(1.0, HEADING, heading(1)))
    e.process(Frame(1.1, ADDRESS_CLAIM, CLAIM_DATA))
    e.process(Frame(1.2, BOARD, fd_pattern(7), fd=True, brs=True))
    model.update(e.snapshot().messages)
    # DBC first, then NMEA 2000 by PGN as a number: 60928 before 127250
    assert [show(model, r, M.COL_MESSAGE) for r in range(3)] == [
        "FdTestBoard", "PGN 60928 ISO Address Claim", "PGN 127250 Vessel Heading"]
    board = model.index(0, 0)
    assert model.rowCount(board) == 4
    assert [show(model, r, M.COL_MESSAGE, board) for r in range(4)] == [
        "Counter", "Byte4", "Byte5", "Byte63"]
    assert show(model, 0, M.COL_VALUE, board) == "7"
    assert show(model, 2, M.COL_SOURCE) == "22 -> all P2"
    assert show(model, 2, M.COL_ID) == "09F11216"
    assert model.parent(model.index(0, 0, board)) == board
    qtmodeltester.check(model)


def test_messages_tree_marks_changed_values():
    e, clock = engine(), Clock()
    model = M.MessagesModel(LIGHT, clock=clock)
    e.process(Frame(1.0, BOARD, fd_pattern(1), fd=True, brs=True))
    model.update(e.snapshot().messages)
    board = model.index(0, 0)
    counter = model.index(0, M.COL_VALUE, board)
    assert counter.data(Qt.ItemDataRole.BackgroundRole) is None     # first value: not a change

    clock.t = 101.0
    e.process(Frame(2.0, BOARD, fd_pattern(2), fd=True, brs=True))
    model.update(e.snapshot().messages)
    assert counter.data() == "2"
    assert counter.data(Qt.ItemDataRole.BackgroundRole) is not None
    assert counter.data(Qt.ItemDataRole.FontRole).bold()
    clock.t = 102.5                                                 # faded
    assert counter.data(Qt.ItemDataRole.BackgroundRole) is None


def test_messages_tree_keeps_expanded_rows_when_new_ones_sort_above(qtmodeltester):
    e = engine()
    model = M.MessagesModel(LIGHT, clock=Clock())
    e.process(Frame(1.0, HEADING, heading(1)))
    model.update(e.snapshot().messages)
    signal = model.index(0, 0, model.index(0, 0))
    uid = signal.internalId()
    e.process(Frame(1.1, BOARD, fd_pattern(1), fd=True, brs=True))   # sorts above
    model.update(e.snapshot().messages)
    assert show(model, 1, M.COL_MESSAGE) == "PGN 127250 Vessel Heading"
    assert model.parent(model.createIndex(0, 0, uid)).row() == 1    # follows its message
    qtmodeltester.check(model)


def test_messages_tree_quiet_rate_and_clear():
    e = engine()
    model = M.MessagesModel(LIGHT, clock=Clock())
    for i in range(3):
        e.process(Frame(10.0 + i, HEADING, heading(i)))
    model.update(e.snapshot().messages, bus_now=12.5)
    assert show(model, 0, M.COL_RATE) == "1.0/s"
    model.update(e.snapshot().messages, bus_now=20.0)
    assert show(model, 0, M.COL_RATE) == "-"
    model.clear()
    assert model.rowCount() == 0


# ------------------------------------------------------------ frames list

def events(e: Engine, frames):
    for f in frames:
        e.process(f)
    return e.drain()


def test_frames_list_shows_and_colours(qtmodeltester):
    e = engine()
    model = FramesModel(LIGHT)
    model.add(events(e, [Frame(1.0, HEADING, heading(1)),
                         Frame(1.1, 0x1, bytes(4), error=True),
                         Frame(1.2, BOARD, fd_pattern(3), fd=True, brs=True)]))
    assert model.rowCount() == 3
    assert show(model, 0, 4) == "PGN 127250 Vessel Heading"
    assert "heading" in show(model, 0, 5)                   # the signal summary
    assert show(model, 1, 2) == "ERR"
    assert model.index(1, 0).data(Qt.ItemDataRole.ForegroundRole) == LIGHT.error_text
    assert model.index(1, 0).data(Qt.ItemDataRole.BackgroundRole) == LIGHT.error_row
    assert show(model, 2, 2) == "FD BRS" and show(model, 2, 3) == "64"
    qtmodeltester.check(model)


def test_frames_filter_and_errors_only():
    e = engine()
    model = FramesModel(LIGHT)
    model.add(events(e, [Frame(1.0, HEADING, heading(1)),
                         Frame(1.1, ADDRESS_CLAIM, CLAIM_DATA),
                         Frame(1.2, 0x1, bytes(4), error=True)]))
    model.set_filter("vessel", False)
    assert model.rowCount() == 1
    model.set_filter("18EEFF", False)                       # by ID, case ignored
    assert model.rowCount() == 1 and show(model, 0, 1) == "18EEFF16"
    model.set_filter("", True)
    assert model.rowCount() == 1 and show(model, 0, 2) == "ERR"
    model.add(events(e, [Frame(1.3, HEADING, heading(2)), Frame(1.4, 0x1, bytes(4), error=True)]))
    assert model.rowCount() == 2                            # new frames are filtered too
    model.set_filter("", False)
    assert model.rowCount() == 5


def test_frames_keeps_only_the_newest():
    e = engine()
    model = FramesModel(LIGHT, max_frames=5)
    model.add(events(e, [Frame(float(i), HEADING, heading(i)) for i in range(4)]))
    model.set_filter("", True)                              # nothing matches
    model.add(events(e, [Frame(9.0, 0x1, bytes(4), error=True)]))
    assert model.rowCount() == 1
    model.add(events(e, [Frame(10.0 + i, HEADING, heading(i)) for i in range(5)]))
    assert len(model.all) == 5 and model.rowCount() == 0    # the error frame dropped out
    model.set_filter("", False)
    assert [show(model, r, 0) for r in range(5)] == [
        Frame(10.0 + i, HEADING).time_text for i in range(5)]


def test_frames_pause_keeps_and_resumes(qtbot):
    e = engine()
    panel = FramesPanel(LIGHT)
    qtbot.addWidget(panel)
    panel.add(events(e, [Frame(1.0, HEADING, heading(1))]))
    panel.pause_check.setChecked(True)
    panel.add(events(e, [Frame(2.0 + i, HEADING, heading(i)) for i in range(3)]))
    assert panel.model.rowCount() == 1
    assert panel.count_label.text() == "1 kept; paused, 3 new"
    panel.pause_check.setChecked(False)
    assert panel.model.rowCount() == 4
    assert panel.count_label.text() == "4 kept"


def test_frames_follow_turns_off_when_scrolled_up(qtbot):
    e = engine()
    panel = FramesPanel(LIGHT)
    qtbot.addWidget(panel)
    panel.resize(800, 300)
    panel.show()
    panel.add(events(e, [Frame(float(i), HEADING, heading(i)) for i in range(500)]))
    bar = panel.table.verticalScrollBar()
    qtbot.waitUntil(lambda: bar.maximum() > 0 and bar.value() == bar.maximum(), timeout=2000)
    panel.add(events(e, [Frame(600.0 + i, HEADING, heading(i)) for i in range(50)]))
    assert panel.follow_check.isChecked()                   # adding rows doesn't turn it off
    bar.setValue(0)                                         # the user scrolls up
    assert not panel.follow_check.isChecked()
    panel.follow_check.setChecked(True)
    qtbot.waitUntil(lambda: bar.value() == bar.maximum(), timeout=2000)


def test_frames_filter_waits_for_typing_to_pause(qtbot):
    e = engine()
    panel = FramesPanel(LIGHT)
    qtbot.addWidget(panel)
    panel.add(events(e, [Frame(1.0, HEADING, heading(1)), Frame(1.1, ADDRESS_CLAIM, CLAIM_DATA)]))
    panel.filter_edit.setText("claim")
    assert panel.model.rowCount() == 2                      # not yet
    qtbot.waitUntil(lambda: panel.model.rowCount() == 1, timeout=2000)
    assert panel.count_label.text() == "1 of 2 shown"
