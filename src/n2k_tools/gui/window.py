"""The sniffer window: connection bar; tabs with the per-ID table and the
messages tree; the frames list below them, in a splitter; status bar.

The engine reads the bus (or a log being replayed) in its own thread. The
window doesn't get a signal per frame: a timer, ten times a second, drains
the engine's events into the frames list and refreshes the tables and the
status bar from a snapshot. That keeps the window responsive at thousands
of frames a second.

Safety: listen-only is on by default, and turning it off asks first. No
control here sends a frame.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from pathlib import Path

import can
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFontDatabase, QFontMetrics
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
    QMainWindow, QMessageBox, QPushButton, QRadioButton, QSplitter, QTableView, QTabWidget,
    QTreeView, QVBoxLayout, QWidget,
)

from n2k_tools.adapters import AdapterUnavailable, find_gs_usb, find_pcan, problem
from n2k_tools.bench import ADAPTERS
from n2k_tools.gui import messages as M
from n2k_tools.gui.frames import FramesPanel
from n2k_tools.gui.models import (
    COL_COUNT, COL_DATA, COL_FLAGS, COL_ID, COL_LEN, COL_NAME, COL_RATE, ByteDelegate, PerIdModel,
)
from n2k_tools.gui.style import theme_for
from n2k_tools.pcan import status_summary
from n2k_tools.sniff.bus import (
    CLASSIC_BITRATE, FD_BITRATE, FD_DATA_BITRATE, BusConfig, adapter_names, open_bus,
)
from n2k_tools.sniff.decode import DbcDecoder, DecoderChain, N2kDecoder
from n2k_tools.sniff.engine import Engine
from n2k_tools.sniff.logs import read_log

REFRESH_MS = 100
BITRATES = (125_000, 250_000, 500_000, 1_000_000)
DATA_BITRATES = (1_000_000, 2_000_000, 4_000_000, 5_000_000)
SPEEDS = (("as fast as possible", 0.0), ("1×", 1.0), ("2×", 2.0), ("10×", 10.0))

LISTEN_ONLY_OFF_TEXT = (
    "With listen-only off, this adapter acknowledges every frame on the bus "
    "(it still never sends one of its own).\n\n"
    "Bench only: never on a bus with real equipment. The transceivers are not isolated.\n\n"
    "Turn listen-only off?")


@dataclass(frozen=True)
class AdapterChoice:
    name: str           # the --adapter name
    text: str           # what the list shows
    usable: bool


def detect_adapters() -> list[AdapterChoice]:
    """Every adapter name, with what is plugged in (PEAK and candleLight only,
    the quick part of the detection)."""
    pcan, gs_usb = find_pcan(), find_gs_usb()
    found = {f.adapter: f for f in pcan + gs_usb if f.adapter}
    out = []
    for name in adapter_names():
        if name in ADAPTERS:
            why = problem(name, pcan=pcan, gs_usb=gs_usb)
            if why is None:
                f = found[name]
                out.append(AdapterChoice(name, f"{name}: {f.name}, {f.detail}", True))
            else:
                out.append(AdapterChoice(name, f"{name}: {why.split('. ', 1)[0]}", False))
        else:
            out.append(AdapterChoice(name, name, True))
    return out


class MainWindow(QMainWindow):
    def __init__(self, adapters: list[AdapterChoice] | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("n2k sniffer")
        self.resize(1200, 800)
        self.theme = theme_for(self.palette())
        self.engine = Engine()
        self.bus: can.BusABC | None = None
        self.config: BusConfig | None = None
        self.dbc_paths: list[Path] = []
        self.replay_thread: threading.Thread | None = None
        self.replay_stop = threading.Event()
        self.replay_error: BaseException | None = None
        self.replay_name = ""
        self._last_frames = 0
        self._last_tick = time.monotonic()
        self._fps = 0.0
        self._log_clock = False     # True after a replay: frame times are the log's

        self._build_connection_bar()
        self._build_table()
        self._build_messages()
        self.frames = FramesPanel(self.theme)
        self._build_status_bar()

        self.tabs = QTabWidget()
        self.tabs.addTab(self.table, "Per ID")
        self.tabs.addTab(self.tree, "Messages")
        # The frames list below the tabs; drag the handle to resize it, or
        # all the way down to close it.
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.addWidget(self.tabs)
        self.splitter.addWidget(self.frames)
        self.splitter.setCollapsible(0, False)
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 2)
        central = QWidget()
        layout = QVBoxLayout(central)
        layout.addWidget(self.bar1)
        layout.addWidget(self.bar2)
        layout.addWidget(self.splitter, 1)
        self.setCentralWidget(central)

        self.set_adapters(adapters if adapters is not None else detect_adapters())
        self._update_decoders()
        self._update_controls()

        self.timer = QTimer(self)
        self.timer.setInterval(REFRESH_MS)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()

    # ------------------------------------------------------------ building

    def _build_connection_bar(self) -> None:
        self.bar1, self.bar2 = QWidget(), QWidget()
        row1, row2 = QHBoxLayout(self.bar1), QHBoxLayout(self.bar2)
        for row in (row1, row2):
            row.setContentsMargins(0, 0, 0, 0)

        self.adapter_combo = QComboBox()
        self.adapter_combo.setMinimumWidth(320)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.setToolTip("Look again for plugged-in adapters")
        self.refresh_button.clicked.connect(self.refresh_adapters)

        self.classic_radio, self.fd_radio = QRadioButton("Classic"), QRadioButton("FD")
        self.classic_radio.setChecked(True)
        self.mode_group = QButtonGroup(self)
        self.mode_group.addButton(self.classic_radio)
        self.mode_group.addButton(self.fd_radio)
        self.fd_radio.toggled.connect(self._mode_changed)

        self.bitrate_combo = QComboBox()
        for b in BITRATES:
            self.bitrate_combo.addItem(f"{b // 1000} kbit/s", b)
        self.data_bitrate_combo = QComboBox()
        for b in DATA_BITRATES:
            self.data_bitrate_combo.addItem(f"{b // 1_000_000} Mbit/s", b)
        self._select(self.bitrate_combo, CLASSIC_BITRATE)
        self._select(self.data_bitrate_combo, FD_DATA_BITRATE)

        self.listen_only_check = QCheckBox("Listen-only")
        self.listen_only_check.setChecked(True)
        self.listen_only_check.setToolTip("The adapter never drives the bus: no acknowledgements")
        self.listen_only_check.toggled.connect(self._listen_only_toggled)
        self.n2k_check = QCheckBox("NMEA 2000")
        self.n2k_check.setChecked(True)
        self.n2k_check.toggled.connect(lambda _on: self._update_decoders())
        self.dbc_button = QPushButton("DBC…")
        self.dbc_button.setToolTip("Decode with DBC (or KCD, SYM, ARXML) files")
        self.dbc_button.clicked.connect(self._choose_dbc)
        self.dbc_label = QLabel("no DBC")

        for w in (QLabel("Adapter"), self.adapter_combo, self.refresh_button, self.classic_radio,
                  self.fd_radio, QLabel("Bit rate"), self.bitrate_combo, QLabel("Data"),
                  self.data_bitrate_combo, self.listen_only_check, self.n2k_check,
                  self.dbc_button, self.dbc_label):
            row1.addWidget(w)
        row1.addStretch(1)

        self.start_button = QPushButton("▶ Start")
        self.start_button.clicked.connect(self.start)
        self.stop_button = QPushButton("■ Stop")
        self.stop_button.clicked.connect(self.stop)
        self.open_button = QPushButton("Open log…")
        self.open_button.setToolTip("Replay a candump .log or YD RAW file")
        self.open_button.clicked.connect(self._choose_log)
        self.speed_combo = QComboBox()
        for text, speed in SPEEDS:
            self.speed_combo.addItem(text, speed)
        self.speed_combo.setCurrentIndex(1)
        self.clear_button = QPushButton("Clear")
        self.clear_button.clicked.connect(self.clear)
        for w in (self.start_button, self.stop_button, self.open_button, QLabel("speed"),
                  self.speed_combo):
            row2.addWidget(w)
        row2.addStretch(1)
        row2.addWidget(self.clear_button)

    def _build_table(self) -> None:
        self.model = PerIdModel(self.theme, parent=self)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setItemDelegateForColumn(COL_DATA, ByteDelegate(self.model, self.table))
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        # Widths from the widest text each column can hold, so they don't jump
        # as rows arrive; the user can still drag them. Data takes the rest.
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        fixed = QFontMetrics(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        text = self.table.fontMetrics()
        for col, width in ((COL_ID, fixed.horizontalAdvance("00000000")),
                           (COL_FLAGS, text.horizontalAdvance("FD BRS ESI")),
                           (COL_LEN, text.horizontalAdvance("Len")),
                           (COL_COUNT, text.horizontalAdvance("0,000,000")),
                           (COL_RATE, text.horizontalAdvance("00000/s")),
                           (COL_NAME, text.horizontalAdvance("0" * 36))):
            header.resizeSection(col, width + 20)
        header.setStretchLastSection(True)

    def _build_messages(self) -> None:
        self.messages = M.MessagesModel(self.theme, parent=self)
        self.tree = QTreeView()
        self.tree.setModel(self.messages)
        self.tree.setUniformRowHeights(True)
        self.tree.setAlternatingRowColors(True)
        header = self.tree.header()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        fixed = QFontMetrics(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        text = self.tree.fontMetrics()
        for col, width in ((M.COL_MESSAGE, text.horizontalAdvance("0" * 36)),
                           (M.COL_SOURCE, text.horizontalAdvance("000 -> all P0")),
                           (M.COL_ID, fixed.horizontalAdvance("00000000")),
                           (M.COL_COUNT, text.horizontalAdvance("0,000,000")),
                           (M.COL_RATE, text.horizontalAdvance("00000/s")),
                           (M.COL_VALUE, text.horizontalAdvance("0" * 24))):
            header.resizeSection(col, width + 20)
        header.setStretchLastSection(True)

    def _build_status_bar(self) -> None:
        bar = self.statusBar()
        self.setup_label = QLabel("stopped")
        self.ack_label = QLabel("")
        self.rate_label = QLabel("0 fr/s")
        self.total_label = QLabel("total 0")
        self.errors_label = QLabel("errors 0")
        self.load_label = QLabel("load -")
        self.load_label.setToolTip("Estimated: frame lengths without stuff bits, so a lower bound")
        self.dropped_label = QLabel("")
        bar.addWidget(self.setup_label, 1)
        for w in (self.ack_label, self.rate_label, self.total_label, self.errors_label,
                  self.load_label, self.dropped_label):
            bar.addPermanentWidget(w)

    # ------------------------------------------------------------- helpers

    @staticmethod
    def _select(combo: QComboBox, value) -> None:
        i = combo.findData(value)
        if i >= 0:
            combo.setCurrentIndex(i)

    def set_adapters(self, choices: list[AdapterChoice]) -> None:
        """Fill the adapter list; adapters that aren't usable are greyed out."""
        current = self.adapter_combo.currentData()
        self.adapter_combo.clear()
        model = self.adapter_combo.model()
        first_usable = -1
        for i, c in enumerate(choices):
            self.adapter_combo.addItem(c.text, c.name)
            if not c.usable:
                model.item(i).setEnabled(False)
            elif first_usable < 0:
                first_usable = i
        # Keep the adapter the user picked, even if it's now greyed out: its
        # text says why ("in use", "not found"), and Start explains again.
        i = self.adapter_combo.findData(current)
        if i >= 0:
            self.adapter_combo.setCurrentIndex(i)
        elif first_usable >= 0:
            self.adapter_combo.setCurrentIndex(first_usable)

    def refresh_adapters(self) -> None:
        """Look again for plugged-in adapters and whether they're free."""
        self.set_adapters(detect_adapters())

    @property
    def busy(self) -> bool:
        return self.engine.running or self.replaying

    @property
    def replaying(self) -> bool:
        return self.replay_thread is not None and self.replay_thread.is_alive()

    def _update_controls(self) -> None:
        busy = self.busy
        for w in (self.adapter_combo, self.refresh_button, self.classic_radio, self.fd_radio,
                  self.bitrate_combo, self.listen_only_check, self.open_button, self.speed_combo):
            w.setEnabled(not busy)
        self.data_bitrate_combo.setEnabled(not busy and self.fd_radio.isChecked())
        self.start_button.setEnabled(not busy and self.adapter_combo.currentData() is not None)
        self.stop_button.setEnabled(busy)
        if self.listen_only_check.isChecked():
            self.ack_label.setText("")
            self.ack_label.setStyleSheet("")
        else:
            t = self.theme
            self.ack_label.setText(" ACK ON, bench only ")
            self.ack_label.setStyleSheet(
                f"background: {t.ack_on_bg.name()}; color: {t.ack_on_text.name()};")

    def _mode_changed(self, fd: bool) -> None:
        self._select(self.bitrate_combo, FD_BITRATE if fd else CLASSIC_BITRATE)
        self._update_controls()

    def _listen_only_toggled(self, on: bool) -> None:
        if not on:
            answer = QMessageBox.warning(
                self, "Listen-only off", LISTEN_ONLY_OFF_TEXT,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                self.listen_only_check.blockSignals(True)
                self.listen_only_check.setChecked(True)
                self.listen_only_check.blockSignals(False)
        self._update_controls()

    def _update_decoders(self) -> None:
        dbc = DbcDecoder()
        for p in self.dbc_paths:
            dbc.add_file(p)
        self.engine.set_decoders(
            DecoderChain(dbc=dbc, n2k=N2kDecoder() if self.n2k_check.isChecked() else None))

    def set_dbc_files(self, paths: list[Path]) -> None:
        """Decode with these DBC files from now on (also while running)."""
        dbc = DbcDecoder()
        counts = [dbc.add_file(p) for p in paths]     # raises if a file can't be read
        self.dbc_paths = list(paths)
        self._update_decoders()
        if paths:
            names = ", ".join(p.name for p in paths)
            self.dbc_label.setText(f"{names} ({sum(counts)} messages)")
        else:
            self.dbc_label.setText("no DBC")

    def _choose_dbc(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self, "DBC files", "", "CAN databases (*.dbc *.kcd *.sym *.arxml);;All files (*)")
        if not files:
            return
        try:
            self.set_dbc_files([Path(f) for f in files])
        except Exception as e:      # noqa: BLE001 - show any parse error
            QMessageBox.critical(self, "DBC", f"Couldn't read the file:\n{e}")

    def _bitrates(self) -> tuple[int, int | None]:
        return (self.bitrate_combo.currentData(),
                self.data_bitrate_combo.currentData() if self.fd_radio.isChecked() else None)

    # -------------------------------------------------------- start / stop

    def current_config(self) -> BusConfig:
        bitrate, data_bitrate = self._bitrates()
        return BusConfig(self.adapter_combo.currentData(), fd=self.fd_radio.isChecked(),
                         bitrate=bitrate, data_bitrate=data_bitrate,
                         listen_only=self.listen_only_check.isChecked())

    def start(self) -> bool:
        """Open the adapter and start reading. Returns False (after telling
        the user) if it couldn't be opened."""
        if self.busy:
            return False
        config = self.current_config()
        try:
            bus = open_bus(config)
        except AdapterUnavailable as e:
            QMessageBox.warning(self, "Adapter", str(e))
            self.refresh_adapters()     # so the list shows it as in use or missing
            return False
        except Exception as e:      # noqa: BLE001 - driver errors come in many types
            QMessageBox.critical(self, "Adapter", f"Couldn't open {config.adapter}:\n{e}")
            return False
        self.bus, self.config = bus, config
        c = config.resolved()
        self.engine.set_bitrates(c.bitrate, c.data_bitrate)
        self._log_clock = False
        self.engine.start(bus, channel=config.adapter)
        self.setup_label.setText(c.describe())
        self._update_controls()
        return True

    def replay(self, path: Path, speed: float | None = None) -> None:
        """Replay a log file in the background."""
        if self.busy:
            return
        speed = self.speed_combo.currentData() if speed is None else speed
        frames = read_log(path)
        self.engine.set_bitrates(*self._bitrates())
        self.replay_stop.clear()
        self.replay_error = None
        self.replay_name = path.name
        self._log_clock = True

        def run() -> None:
            try:
                self.engine.replay(frames, speed=speed, stop=self.replay_stop.is_set)
            except BaseException as e:      # shown by refresh()
                self.replay_error = e

        self.replay_thread = threading.Thread(target=run, name="sniffer-replay", daemon=True)
        self.replay_thread.start()
        speed_text = "as fast as possible" if not speed else f"at {speed:g}×"
        self.setup_label.setText(f"replaying {path.name} {speed_text}")
        self._update_controls()

    def _choose_log(self) -> None:
        file, _ = QFileDialog.getOpenFileName(
            self, "Replay a log", "", "Logs (*.log *.txt);;All files (*)")
        if file:
            self.replay(Path(file))

    def stop(self) -> None:
        if self.replaying:
            self.replay_stop.set()
            self.replay_thread.join(timeout=2.0)
            self.replay_thread = None
            self.setup_label.setText(f"stopped replaying {self.replay_name}")
        if self.engine.running or self.bus is not None:
            self.engine.stop()
            text = "stopped"
            if self.bus is not None:
                self.bus.shutdown()
                if line := status_summary(self.bus):
                    text += f"; {line}"
                self.bus = None
            if self.engine.error is not None:
                text += f"; reader stopped: {self.engine.error!r}"
            self.setup_label.setText(text)
        self._update_controls()

    def clear(self) -> None:
        self.engine.clear()
        self.model.clear()
        self.messages.clear()
        self.frames.clear()
        self._last_frames = 0

    # ------------------------------------------------------------ refresh

    def refresh(self) -> None:
        """Ten times a second: drain the engine, update the views and status bar."""
        self.frames.add(self.engine.drain())
        snap = self.engine.snapshot()
        # Rates go to "-" when a sender is quiet: by the PC clock live and
        # after Stop, by the log's clock in a replay (so the end of a log
        # keeps its rates).
        bus_now = snap.last_t if self._log_clock else time.time()
        self.model.update(snap.ids, bus_now=bus_now)
        self.messages.update(snap.messages, bus_now=bus_now)

        now = time.monotonic()
        dt = now - self._last_tick
        if dt > 0:
            instant = (snap.counters.frames - self._last_frames) / dt
            self._fps += 0.3 * (instant - self._fps)
        self._last_frames, self._last_tick = snap.counters.frames, now

        c = snap.counters
        self.rate_label.setText(f"{self._fps:,.0f} fr/s")
        self.total_label.setText(f"total {c.frames:,}")
        self.errors_label.setText(f"errors {c.error_frames:,}")
        self.errors_label.setStyleSheet(
            f"color: {self.theme.error_text.name()};" if c.error_frames else "")
        load = self.engine.bus_load(now=None if self.engine.running else snap.last_t)
        self.load_label.setText("load -" if load is None else
                                f"load {load:.1%}" if load < 0.1 else f"load {load:.0%}")
        dropped = self.engine.dropped_events
        self.dropped_label.setText(f"dropped {dropped:,}" if dropped else "")

        if self.engine.error is not None and self.bus is not None:
            self.stop()
        if self.replay_thread is not None and not self.replay_thread.is_alive():
            self.replay_thread = None
            if self.replay_error is not None:
                self.setup_label.setText(f"replay of {self.replay_name} failed: {self.replay_error}")
            else:
                self.setup_label.setText(f"replayed {self.replay_name}: {c.frames:,} frames")
            self._update_controls()

    def closeEvent(self, event) -> None:        # noqa: N802
        self.timer.stop()
        self.stop()
        super().closeEvent(event)
