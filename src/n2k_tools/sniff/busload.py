"""How long a frame keeps the bus busy, for a bus-load estimate.

Counts the bits of each field from start of frame to the end of the
interframe space, without stuff bits. Bit stuffing adds up to about 20 %, so
the load shown is a lower estimate.

Classic CAN (ISO 11898-1), bits outside the data field:

- 11-bit ID: SOF 1, ID 11, RTR 1, IDE 1, r0 1, DLC 4, CRC 15, CRC delimiter
  1, ACK 2, EOF 7, IFS 3 = 47;
- 29-bit ID: adds SRR 1, ID 18 and r1 1 = 67.

CAN FD, arbitration phase at the nominal bit rate:

- SOF 1, ID 11, RRS 1, IDE 1, FDF 1, res 1, BRS 1 = 17 (29-bit ID: SOF,
  ID 11, SRR, IDE, ID 18, RRS, FDF, res, BRS = 36);
- after the data phase: CRC delimiter 1, ACK 2, EOF 7, IFS 3 = 13.

Data phase, at the data bit rate when BRS is set: ESI 1, DLC 4, the data,
stuff count 4, CRC 17 (up to 16 data bytes) or 21.
"""

from __future__ import annotations

from n2k_tools.sniff.frame import Frame

CLASSIC_STD_BITS = 47
CLASSIC_EXT_BITS = 67
FD_ARB_STD_BITS = 17
FD_ARB_EXT_BITS = 36
FD_TAIL_BITS = 13


def frame_seconds(frame: Frame, bitrate: int, data_bitrate: int | None = None) -> float:
    """Seconds the frame occupies the bus. Error frames count as 0 (their
    length depends on where the error happened)."""
    if frame.error:
        return 0.0
    if not frame.fd:
        data_bits = 0 if frame.remote else 8 * frame.length
        bits = (CLASSIC_EXT_BITS if frame.extended else CLASSIC_STD_BITS) + data_bits
        return bits / bitrate
    nominal_bits = (FD_ARB_EXT_BITS if frame.extended else FD_ARB_STD_BITS) + FD_TAIL_BITS
    crc = 17 if frame.length <= 16 else 21
    data_phase_bits = 1 + 4 + 8 * frame.length + 4 + crc
    fast = data_bitrate if (frame.brs and data_bitrate) else bitrate
    return nominal_bits / bitrate + data_phase_bits / fast


class LoadMeter:
    """Bus load over windows of ``window`` seconds of frame time.

    ``add`` each frame; ``load`` is the busy fraction of the last full
    window (0.0 to 1.0), or None before the first window has ended."""

    def __init__(self, bitrate: int, data_bitrate: int | None = None, window: float = 1.0):
        self.bitrate = bitrate
        self.data_bitrate = data_bitrate
        self.window = window
        self._start: float | None = None
        self._busy = 0.0
        self.load: float | None = None
        self.last_t: float | None = None

    def add(self, frame: Frame) -> None:
        if self._start is None:
            self._start = frame.t
        elif frame.t - self._start >= self.window:
            self.load = min(self._busy / (frame.t - self._start), 1.0)
            self._start, self._busy = frame.t, 0.0
        self._busy += frame_seconds(frame, self.bitrate, self.data_bitrate)
        self.last_t = frame.t

    def load_at(self, now: float) -> float | None:
        """The load, or 0.0 if no frame came for longer than a window."""
        if self.last_t is not None and now - self.last_t > 2 * self.window:
            return 0.0
        return self.load
