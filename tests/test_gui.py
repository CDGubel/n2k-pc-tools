"""The sniffer window, without a screen (pytest-qt, offscreen platform).

Frames come from python-can's virtual bus and from a replayed log; no
adapter is needed."""

import time
from pathlib import Path

import can
import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QMessageBox  # noqa: E402

from n2k_tools.adapters import AdapterUnavailable  # noqa: E402
from n2k_tools.gui import window as W  # noqa: E402
from n2k_tools.gui.models import (  # noqa: E402
    BYTES_ROLE, COL_DATA, COL_FLAGS, COL_ID, COL_NAME, COL_RATE, NEVER, PerIdModel, Row,
    rate_text,
)
from n2k_tools.gui.style import DARK, LIGHT, faded  # noqa: E402
from n2k_tools.sniff.engine import Engine  # noqa: E402
from n2k_tools.sniff.frame import Frame  # noqa: E402
from n2k_tools.sniff.logs import LogWriter  # noqa: E402

DBC = Path(__file__).parent.parent / "dbc" / "h723zg_fd_test.dbc"
HEADING = 0x09F11216


def fd_pattern(counter: int) -> bytes:
    return bytes((counter + i) & 0xFF if i >= 4 else (counter >> (8 * i)) & 0xFF for i in range(64))


# ------------------------------------------------------------------ model

class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def test_model_marks_changed_bytes():
    clock = Clock()
    model = PerIdModel(LIGHT, clock=clock)
    engine = Engine()
    engine.process(Frame(0.0, HEADING, bytes([1, 2, 3, 4, 5, 6, 7, 8])))
    model.update(engine.snapshot().ids)
    data, changed = model.index(0, COL_DATA).data(BYTES_ROLE)
    assert changed == [NEVER] * 8                 # the first frame marks nothing

    clock.t = 101.0
    engine.process(Frame(1.0, HEADING, bytes([1, 2, 9, 4, 5, 6, 7, 0])))
    model.update(engine.snapshot().ids)
    data, changed = model.index(0, COL_DATA).data(BYTES_ROLE)
    assert [i for i, t in enumerate(changed) if t == 101.0] == [2, 7]

    clock.t = 102.0
    engine.process(Frame(2.0, HEADING, bytes([1, 2, 9, 4, 5, 6, 7, 1])))
    model.update(engine.snapshot().ids)
    _, changed = model.index(0, COL_DATA).data(BYTES_ROLE)
    assert changed[2] == 101.0 and changed[7] == 102.0


def test_model_rows_sorted_and_coloured():
    model = PerIdModel(LIGHT)
    engine = Engine()
    engine.process(Frame(0.0, 0x00FD0016, bytes(64), fd=True, brs=True))
    engine.process(Frame(0.0, 0x123, bytes(2), extended=False))
    engine.process(Frame(0.0, HEADING, bytes(8)))
    model.update(engine.snapshot().ids)
    assert [model.index(r, COL_ID).data() for r in range(3)] == ["123", "00FD0016", "09F11216"]
    assert model.index(1, COL_FLAGS).data() == "FD BRS"
    from PySide6.QtCore import Qt
    assert model.index(1, COL_FLAGS).data(Qt.ItemDataRole.ForegroundRole) == LIGHT.fd_tag
    # undecoded rows: grey ID, empty name, a tooltip saying so
    assert model.index(0, COL_ID).data(Qt.ItemDataRole.ForegroundRole) == LIGHT.undecoded_text
    assert model.index(0, COL_NAME).data(Qt.ItemDataRole.ToolTipRole) == "not decoded"


def test_rate_text_and_fade():
    assert rate_text(None) == "-" and rate_text(1.0) == "1.0/s" and rate_text(1570.4) == "1570/s"
    assert rate_text(1 / 60) == "1.0/min" and rate_text(0.1) == "0.1/s"
    assert faded(DARK.changed_bg, 0.0).alphaF() == pytest.approx(1.0)
    assert faded(DARK.changed_bg, 0.5).alphaF() == pytest.approx(0.5, abs=0.01)
    assert faded(DARK.changed_bg, 1.0) is None


def test_rate_goes_quiet():
    row = Row((HEADING, False), rate=1.0, interval=1.0, last_t=100.0)
    assert row.rate_at(None) == 1.0                 # no clock: no check
    assert row.rate_at(102.9) == 1.0                # within 3 intervals
    assert row.rate_at(103.1) is None
    fast = Row((HEADING, False), rate=100.0, interval=0.01, last_t=100.0)
    assert fast.rate_at(101.9) == 100.0             # at least 2 s, even for fast rows
    assert fast.rate_at(102.1) is None
    # a live row while an older log replays: its frames are "after" the log's clock
    assert row.rate_at(50.0) is None
    assert row.rate_at(99.0) == 1.0         # a little out of order is fine


# ----------------------------------------------------------------- window

VIRTUAL = [W.AdapterChoice("pcan", "pcan: PCAN-USB (device ID 255) not found", False),
           W.AdapterChoice("virtual:gui", "virtual:gui", True)]


@pytest.fixture
def win(qtbot):
    w = W.MainWindow(adapters=VIRTUAL)
    qtbot.addWidget(w)
    yield w
    w.stop()


def test_unusable_adapters_are_greyed_out(win):
    assert win.adapter_combo.currentData() == "virtual:gui"
    assert not win.adapter_combo.model().item(0).isEnabled()
    assert win.listen_only_check.isChecked()      # listen-only is the default
    assert win.start_button.isEnabled() and not win.stop_button.isEnabled()


def test_live_frames_show_up(win, qtbot):
    assert win.start()
    assert win.stop_button.isEnabled() and not win.adapter_combo.isEnabled()
    sender = can.Bus(interface="virtual", channel="gui")
    try:
        for i in range(3):
            sender.send(can.Message(arbitration_id=HEADING, is_extended_id=True,
                                    data=[i, 0xAF, 0, 0xFF, 0x7F, 0xFF, 0x7F, 0xFC]))
        qtbot.waitUntil(lambda: win.model.rowCount() == 1 and win.model.rows[0].count == 3,
                        timeout=3000)
    finally:
        sender.shutdown()
    row = win.model.rows[0]
    assert row.name == "PGN 127250 Vessel Heading"     # NMEA 2000 decoding is on by default
    assert win.total_label.text() == "total 3"
    win.stop()
    assert win.start_button.isEnabled()
    assert win.setup_label.text().startswith("stopped")


def test_nmea2000_off_clears_the_names(win, qtbot):
    assert win.start()
    sender = can.Bus(interface="virtual", channel="gui")
    try:
        heading = can.Message(arbitration_id=HEADING, is_extended_id=True,
                              data=[1, 0xAF, 0, 0xFF, 0x7F, 0xFF, 0x7F, 0xFC])
        sender.send(heading)
        qtbot.waitUntil(lambda: win.model.rowCount() == 1, timeout=3000)
        assert win.model.rows[0].name == "PGN 127250 Vessel Heading"
        win.n2k_check.setChecked(False)
        win.refresh()
        assert win.model.rows[0].name == ""             # at once, before the next frame
        sender.send(heading)
        qtbot.waitUntil(lambda: win.model.rows[0].count == 2, timeout=3000)
        assert win.model.rows[0].name == ""             # and it stays off
        win.n2k_check.setChecked(True)
        sender.send(heading)
        qtbot.waitUntil(lambda: win.model.rows[0].count == 3, timeout=3000)
        assert win.model.rows[0].name == "PGN 127250 Vessel Heading"
    finally:
        sender.shutdown()


def rate_shown(win, row: int) -> str:
    return win.model.data(win.model.index(row, COL_RATE))


def test_rates_clear_after_stop(win, qtbot, monkeypatch):
    assert win.start()
    sender = can.Bus(interface="virtual", channel="gui")
    try:
        for i in range(3):
            sender.send(can.Message(arbitration_id=HEADING, is_extended_id=True, data=[i] * 8))
            time.sleep(0.05)
        qtbot.waitUntil(lambda: bool(win.model.rows) and win.model.rows[0].count == 3, timeout=3000)
    finally:
        sender.shutdown()
    win.stop()
    win.refresh()
    assert rate_shown(win, 0).endswith("/s")         # just stopped: still the last rate
    later = time.time() + 3.0
    monkeypatch.setattr(W.time, "time", lambda: later)
    win.refresh()
    assert rate_shown(win, 0) == "-"


def test_dbc_swapped_while_running(win, qtbot):
    assert win.start()
    sender = can.Bus(interface="virtual", channel="gui")
    try:
        msg = can.Message(arbitration_id=0x00FD0016, is_extended_id=True, is_fd=True,
                          bitrate_switch=True, data=fd_pattern(1))
        sender.send(msg)
        qtbot.waitUntil(lambda: win.model.rowCount() == 1, timeout=3000)
        assert win.model.rows[0].name == ""                       # no DBC yet
        win.set_dbc_files([DBC])
        assert "h723zg_fd_test.dbc (3 messages)" in win.dbc_label.text()
        sender.send(can.Message(arbitration_id=0x00FD0016, is_extended_id=True, is_fd=True,
                                bitrate_switch=True, data=fd_pattern(2)))
        qtbot.waitUntil(lambda: win.model.rows[0].name == "FdTestBoard", timeout=3000)
    finally:
        sender.shutdown()


def test_replay_a_log(win, qtbot, tmp_path):
    path = tmp_path / "fd.log"
    with LogWriter(path) as log:
        for c in range(5):
            log.write(Frame(1000.0 + c * 0.2, 0x00FD0016, fd_pattern(c), fd=True, brs=True))
        log.write(Frame(1001.0, HEADING, bytes(8)))
    win.set_dbc_files([DBC])
    win.replay(path, speed=0)
    qtbot.waitUntil(lambda: not win.busy and win.model.rowCount() == 2, timeout=3000)
    assert win.setup_label.text() == "replayed fd.log: 6 frames"
    assert {r.id_text: r.count for r in win.model.rows} == {"00FD0016": 5, "09F11216": 1}
    # the log's clock, not the PC's: the rates at the end of the log stay
    assert [rate_shown(win, i) for i in range(2)] == ["5.0/s", "-"]
    # the other views: the messages tree and the frames list
    assert [m.name for m in win.messages.rows] == ["FdTestBoard", "PGN 127250 Vessel Heading"]
    assert win.frames.model.rowCount() == 6
    assert win.tabs.tabText(0) == "Per ID" and win.tabs.tabText(1) == "Messages"
    win.clear()
    assert win.model.rowCount() == 0 and win.total_label.text() == "total 6"   # until the next refresh
    assert win.messages.rowCount() == 0 and win.frames.model.rowCount() == 0
    win.refresh()
    assert win.total_label.text() == "total 0"


def test_replay_of_a_missing_file_reports_it(win, qtbot, tmp_path):
    win.replay(tmp_path / "missing.log", speed=0)
    qtbot.waitUntil(lambda: not win.busy and "failed" in win.setup_label.text(), timeout=3000)
    assert win.setup_label.text().startswith("replay of missing.log failed:")
    assert win.start_button.isEnabled()


@pytest.mark.parametrize("answer, listen_only", [
    (QMessageBox.StandardButton.No, True),
    (QMessageBox.StandardButton.Yes, False),
])
def test_listen_only_off_asks_first(win, monkeypatch, answer, listen_only):
    asked = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: asked.append(a[2]) or answer)
    win.listen_only_check.setChecked(False)
    assert asked and "Bench only" in asked[0]
    assert win.listen_only_check.isChecked() is listen_only
    assert ("ACK ON" in win.ack_label.text()) is (not listen_only)
    assert win.current_config().listen_only is listen_only


def test_missing_adapter_is_reported(win, monkeypatch):
    def unavailable(config):
        raise AdapterUnavailable("PCAN-USB FD (device ID 0) is in use by another program.")
    shown = []
    monkeypatch.setattr(W, "open_bus", unavailable)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: shown.append(a[2]))
    in_use = [VIRTUAL[0], W.AdapterChoice("virtual:gui", "virtual:gui, in use", False)]
    monkeypatch.setattr(W, "detect_adapters", lambda: in_use)
    assert not win.start()
    assert shown == ["PCAN-USB FD (device ID 0) is in use by another program."]
    assert not win.busy
    # the list was looked at again: the adapter stays picked, greyed out, saying why
    assert win.adapter_combo.currentText() == "virtual:gui, in use"
    assert not win.adapter_combo.model().item(1).isEnabled()


def test_fd_mode_sets_the_bit_rates(win):
    win.fd_radio.setChecked(True)
    c = win.current_config()
    assert (c.fd, c.bitrate, c.data_bitrate) == (True, 500_000, 2_000_000)
    assert win.data_bitrate_combo.isEnabled()
    win.classic_radio.setChecked(True)
    c = win.current_config()
    assert (c.fd, c.bitrate, c.data_bitrate) == (False, 250_000, None)
