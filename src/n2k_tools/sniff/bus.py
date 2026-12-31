"""Opening a bus for the sniffer: any adapter, classic or CAN FD, listen-only
by default.

Adapters (the names the CLI and the GUI show):

- ``pcan``, ``pcan-fd``, ``weact``: the bench adapters in ``bench.ADAPTERS``;
- ``socketcan:<interface>``, for example ``socketcan:can0``: Linux. The bit
  rates and listen-only are set outside Python, with ``ip link`` (see
  ``config_notes``). Not yet tried;
- ``virtual:<name>``: python-can's in-process bus, for tests.

Listen-only means the adapter never drives the bus: it doesn't acknowledge
frames, and it can't send. On a bus where only one other node is talking,
that node then gets no acknowledgement and goes error passive. Another node
must acknowledge, or the sniffer must run with ``listen_only=False``.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import can

from n2k_tools.adapters import require
from n2k_tools.bench import ADAPTERS, PCAN_FD_TIMING

CLASSIC_BITRATE = 250_000           # NMEA 2000
FD_BITRATE = 500_000                # the board's CAN FD test build
FD_DATA_BITRATE = 2_000_000

PCAN_FD_CLOCK = 80_000_000          # the PCAN-USB FD's CAN clock
NOMINAL_SAMPLE_POINT = 87.5
DATA_SAMPLE_POINT = 75.0


def adapter_names() -> list[str]:
    """The adapter names to offer, in display order (all of them, plugged in
    or not; adapters.find_all() says which are there)."""
    return [*ADAPTERS, "socketcan:can0"]


@dataclass(frozen=True)
class BusConfig:
    adapter: str
    fd: bool = False
    bitrate: int | None = None          # None: 250 kbit/s classic, 500 kbit/s FD
    data_bitrate: int | None = None     # FD only; None: 2 Mbit/s
    listen_only: bool = True

    def resolved(self) -> BusConfig:
        """The same configuration with the default bit rates filled in."""
        if self.fd:
            return replace(self, bitrate=self.bitrate or FD_BITRATE,
                           data_bitrate=self.data_bitrate or FD_DATA_BITRATE)
        return replace(self, bitrate=self.bitrate or CLASSIC_BITRATE, data_bitrate=None)

    @property
    def kind(self) -> str:
        """'pcan', 'gs_usb', 'socketcan' or 'virtual'."""
        if self.adapter.startswith("socketcan:"):
            return "socketcan"
        if self.adapter.startswith("virtual:"):
            return "virtual"
        if self.adapter not in ADAPTERS:
            raise ValueError(f"unknown adapter {self.adapter!r}; "
                             f"known: {', '.join(adapter_names())}, virtual:<name>")
        return "gs_usb" if ADAPTERS[self.adapter]["interface"] == "gs_usb_n2k" else "pcan"

    def label(self) -> str:
        if self.adapter in ADAPTERS:
            return ADAPTERS[self.adapter]["label"].replace(", classic CAN", "")
        return self.adapter

    def describe(self) -> str:
        """One line: adapter, bit rates, mode."""
        c = self.resolved()
        rates = (f"CAN FD {c.bitrate} / {c.data_bitrate} bit/s" if c.fd
                 else f"classic CAN {c.bitrate} bit/s")
        mode = "listen-only" if c.listen_only else "normal mode (acknowledging)"
        return f"{c.label()}, {rates}, {mode}"


def config_notes(config: BusConfig) -> list[str]:
    """Things the user should know about this configuration, as sentences."""
    c = config.resolved()
    notes = []
    if c.kind == "socketcan":
        iface = c.adapter.split(":", 1)[1]
        rates = (f"bitrate {c.bitrate} dbitrate {c.data_bitrate} fd on" if c.fd
                 else f"bitrate {c.bitrate}")
        lo = "on" if c.listen_only else "off"
        notes.append(f"SocketCAN: the bit rate and listen-only are set outside this program, for "
                     f"example: sudo ip link set {iface} up type can {rates} listen-only {lo}")
    if c.listen_only and c.kind != "virtual":
        notes.append("Listen-only: this adapter will not acknowledge frames. If no other node "
                     "acknowledges, the sender goes error passive.")
    return notes


def _pcan_fd_timing(bitrate: int, data_bitrate: int) -> dict:
    """PCAN-USB FD timing. 500 k / 2 M uses the board's own settings, proven on
    the bench; other rates are worked out by python-can."""
    if (bitrate, data_bitrate) == (FD_BITRATE, FD_DATA_BITRATE):
        return dict(PCAN_FD_TIMING)
    return {"timing": can.BitTimingFd.from_sample_point(
        f_clock=PCAN_FD_CLOCK,
        nom_bitrate=bitrate, nom_sample_point=NOMINAL_SAMPLE_POINT,
        data_bitrate=data_bitrate, data_sample_point=DATA_SAMPLE_POINT)}


def open_bus(config: BusConfig) -> can.BusABC:
    """Open the bus the configuration describes."""
    c = config.resolved()
    kind = c.kind

    if kind == "virtual":
        return can.Bus(interface="virtual", channel=c.adapter.split(":", 1)[1],
                       receive_own_messages=False)

    if kind == "socketcan":
        return can.Bus(interface="socketcan", channel=c.adapter.split(":", 1)[1], fd=c.fd)

    a = ADAPTERS[c.adapter]
    if kind == "pcan" and c.fd and c.adapter != "pcan-fd":
        raise ValueError(f"{a['label']} cannot do CAN FD")
    require(c.adapter)          # AdapterUnavailable: missing or in use
    if kind == "gs_usb":
        return can.Bus(interface=a["interface"], channel=a["channel"], fd=c.fd,
                       bitrate=c.bitrate, data_bitrate=c.data_bitrate,
                       listen_only=c.listen_only)

    # PEAK
    state = can.BusState.PASSIVE if c.listen_only else can.BusState.ACTIVE
    device_id = a["options"]["device_id"]
    if c.fd:
        return can.Bus(interface=a["interface"], channel=a["channel"], device_id=device_id,
                       fd=True, state=state, **_pcan_fd_timing(c.bitrate, c.data_bitrate))
    return can.Bus(interface=a["interface"], channel=a["channel"], device_id=device_id,
                   fd=False, bitrate=c.bitrate, state=state)
