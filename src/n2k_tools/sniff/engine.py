"""The sniffer's engine: reads frames, decodes them, keeps the tables.

No screen code here. The CLI prints from it, the GUI will show its tables,
and the tests feed it frames directly. The engine never sends a frame.

Frames come from a bus (``start``, a background thread) or from a list or
log file (``replay``, or ``process`` one at a time). For each frame the
engine:

- decodes it (``DecoderChain``);
- updates the per-ID table (``ids``) and, for a complete decoded message,
  the per-message table (``messages``);
- writes it to the log, if one is open;
- queues it as an ``Event`` for whoever displays it (``drain``).

All of this happens under one lock, so a display thread can read
``snapshot()`` while the reader thread runs.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

import can

from n2k_tools.sniff.busload import LoadMeter
from n2k_tools.sniff.decode import Decoded, DecoderChain
from n2k_tools.sniff.frame import Frame
from n2k_tools.sniff.logs import LogWriter

# How strongly the rate follows the latest interval between frames (0..1).
RATE_SMOOTHING = 0.2


@dataclass
class Stats:
    """One row of a table: how often something was seen, and its latest content."""
    count: int = 0
    first_t: float = 0.0
    last_t: float = 0.0
    interval: float | None = None       # smoothed seconds between two frames
    last_frame: Frame | None = None
    last_decoded: Decoded | None = None

    def update(self, frame: Frame, decoded: Decoded | None) -> None:
        if self.count == 0:
            self.first_t = frame.t
        else:
            gap = max(frame.t - self.last_t, 0.0)
            self.interval = gap if self.interval is None else (
                self.interval + RATE_SMOOTHING * (gap - self.interval))
        self.count += 1
        self.last_t = frame.t
        self.last_frame = frame
        if decoded is not None:
            self.last_decoded = decoded

    @property
    def rate(self) -> float | None:
        """Frames per second, from the smoothed interval; None until two frames."""
        if self.interval is None:
            return None
        return 1.0 / self.interval if self.interval > 0 else float("inf")


@dataclass(frozen=True, slots=True)
class Event:
    frame: Frame
    decoded: Decoded | None


@dataclass
class Counters:
    frames: int = 0
    error_frames: int = 0
    fd_frames: int = 0
    messages: int = 0                   # complete decoded messages
    undecoded: int = 0                  # frames no decoder knew
    problems: int = 0                   # frames a decoder matched but couldn't decode


@dataclass
class Snapshot:
    counters: Counters
    ids: dict[tuple[int, bool], Stats]
    messages: dict[str, Stats]
    first_t: float | None
    last_t: float | None


def _id_key(frame: Frame) -> tuple[int, bool]:
    return (frame.id, frame.extended)


@dataclass
class Engine:
    decoders: DecoderChain = field(default_factory=DecoderChain)
    log: LogWriter | None = None
    max_events: int = 10_000            # oldest events are dropped if nobody drains them

    def __post_init__(self) -> None:
        self._lock = threading.Lock()
        self._events: deque[Event] = deque(maxlen=self.max_events)
        self.counters = Counters()
        self.ids: dict[tuple[int, bool], Stats] = {}
        self.messages: dict[str, Stats] = {}
        self.first_t: float | None = None
        self.last_t: float | None = None
        self.dropped_events = 0
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._bus: can.BusABC | None = None
        self.error: BaseException | None = None    # what stopped the reader thread, if anything
        self.load_meter: LoadMeter | None = None

    # ------------------------------------------------------------ settings

    def set_decoders(self, decoders: DecoderChain) -> None:
        """Use other decoders from the next frame on (for example after
        loading a DBC file, or turning NMEA 2000 off). The per-ID rows forget
        what the old decoders made of them, so a name doesn't stay after its
        decoder is gone. The per-message table keeps its history."""
        with self._lock:
            self.decoders = decoders
            for st in self.ids.values():
                st.last_decoded = None

    def set_bitrates(self, bitrate: int | None, data_bitrate: int | None = None) -> None:
        """Turn the bus-load estimate on (bit rates given) or off (None)."""
        with self._lock:
            self.load_meter = LoadMeter(bitrate, data_bitrate) if bitrate else None

    def bus_load(self, now: float | None = None) -> float | None:
        """Estimated bus load, 0.0 to 1.0, or None if off or not known yet.
        It counts the time frames keep the bus busy, without stuff bits (see
        busload.py). ``now`` is a time on the frames' clock (default: the
        wall clock, which live frames use)."""
        with self._lock:
            m = self.load_meter
            if m is None:
                return None
            return m.load_at(time.time() if now is None else now)

    # ------------------------------------------------------------ frames in

    def process(self, frame: Frame) -> Event:
        """Decode one frame and update everything. Returns its event."""
        chain = self.decoders
        decoded = None if frame.error else chain.decode(frame)
        with self._lock:
            if chain is not self.decoders:      # swapped while decoding: drop the old answer
                decoded = None
            c = self.counters
            c.frames += 1
            if self.first_t is None:
                self.first_t = frame.t
            self.last_t = frame.t
            if frame.error:
                c.error_frames += 1
            else:
                if frame.fd:
                    c.fd_frames += 1
                self.ids.setdefault(_id_key(frame), Stats()).update(frame, decoded)
                if decoded is None:
                    c.undecoded += 1
                elif decoded.problem:
                    c.problems += 1
                if decoded is not None and decoded.complete and not decoded.failed:
                    c.messages += 1
                    self.messages.setdefault(decoded.key, Stats()).update(frame, decoded)
            if self.load_meter is not None:
                self.load_meter.add(frame)
            if self.log is not None:
                self.log.write(frame)
            if len(self._events) == self._events.maxlen:
                self.dropped_events += 1
            event = Event(frame, decoded)
            self._events.append(event)
        return event

    def replay(self, frames: Iterable[Frame], speed: float = 0.0,
               stop: Callable[[], bool] | None = None) -> int:
        """Process frames from a list or a log file. speed 0: as fast as
        possible; 1.0: as they were recorded; 2.0: twice as fast. Returns the
        number of frames processed."""
        n = 0
        t0_frame = t0_wall = None
        for frame in frames:
            if stop is not None and stop():
                break
            if speed > 0:
                if t0_frame is None:
                    t0_frame, t0_wall = frame.t, time.monotonic()
                due = t0_wall + (frame.t - t0_frame) / speed
                # wait in short steps, so a long gap in the log doesn't delay a stop
                while (wait := due - time.monotonic()) > 0:
                    time.sleep(min(wait, 0.05))
                    if stop is not None and stop():
                        return n
            self.process(frame)
            n += 1
        return n

    # ------------------------------------------------------------- the bus

    def start(self, bus: can.BusABC, channel: str = "") -> None:
        """Read the bus in a background thread until stop()."""
        if self._thread is not None:
            raise RuntimeError("the engine is already reading a bus")
        self._bus = bus
        self._stop.clear()
        self.error = None
        self._thread = threading.Thread(target=self._run, args=(bus, channel),
                                        name="sniffer-reader", daemon=True)
        self._thread.start()

    def _run(self, bus: can.BusABC, channel: str) -> None:
        try:
            while not self._stop.is_set():
                msg = bus.recv(timeout=0.2)
                if msg is not None:
                    self.process(Frame.from_message(msg, channel))
        except BaseException as e:          # shown by whoever stops or polls the engine
            self.error = e

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def stop(self) -> None:
        """Stop the reader thread. The bus stays open: the caller shuts it down."""
        if self._thread is None:
            return
        self._stop.set()
        self._thread.join(timeout=2.0)
        self._thread = None
        self._bus = None
        if self.log is not None:
            self.log.flush()

    # ----------------------------------------------------------- frames out

    def drain(self, limit: int | None = None) -> list[Event]:
        """The events since the last drain, oldest first."""
        with self._lock:
            if limit is None or limit >= len(self._events):
                out = list(self._events)
                self._events.clear()
            else:
                out = [self._events.popleft() for _ in range(limit)]
        return out

    def snapshot(self) -> Snapshot:
        """Copies of the counters and tables, safe to read while frames arrive."""
        with self._lock:
            return Snapshot(
                counters=Counters(**vars(self.counters)),
                ids={k: Stats(**vars(v)) for k, v in self.ids.items()},
                messages={k: Stats(**vars(v)) for k, v in self.messages.items()},
                first_t=self.first_t,
                last_t=self.last_t,
            )

    def clear(self) -> None:
        """Forget the tables and counters (the log, if open, keeps going)."""
        with self._lock:
            self._events.clear()
            self.counters = Counters()
            self.ids.clear()
            self.messages.clear()
            self.first_t = self.last_t = None
            self.dropped_events = 0
            if self.load_meter is not None:
                m = self.load_meter
                self.load_meter = LoadMeter(m.bitrate, m.data_bitrate, m.window)
