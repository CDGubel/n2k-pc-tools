"""candleLight (gs_usb) adapters, such as the WeAct USB to CAN V2, for python-can.

python-can's own ``gs_usb`` interface works with these adapters, with four
gaps this class fills:

- On Windows pyusb does not find the libusb DLL by itself ("No backend
  available"). The ``libusb`` package ships one; it is loaded here.
- Received frames carry the adapter's own clock (microseconds since it
  started). They get the PC's wall-clock time instead, as the PCAN frames do,
  so YD RAW logs show the time of day.
- The adapter hands back every frame it sent (an "echo"). Those are dropped:
  a node must not see its own Address Claim come back as if from another
  device.
- python-can works out the bit timing only within the limits of older CAN
  chips (8 to 25 time quanta, prescaler up to 64). The WeAct's CAN clock is
  160 MHz, which no setting within those limits divides to 250 kbit/s ("No
  suitable bit timings found"). The timing is worked out here from the limits
  the adapter itself reports.

It also adds CAN FD, which the gs_usb package and python-can's gs_usb
interface do not have: ``fd=True, data_bitrate=...``. The protocol is the one
the Linux gs_usb driver and the candleLight firmware use:

- the data-phase timing is set with control request 10 (DATA_BITTIMING),
  the nominal one with request 1, then the channel is started with the mode
  flag FD (bit 8);
- the data-phase limits come from request 11 (BT_CONST_EXT);
- a frame on USB is a 12-byte header (echo_id, can_id, DLC code, channel,
  flags, reserved) and 8 data bytes for a classic frame or 64 for an FD
  frame (flag FD, bit 1; BRS bit 2; ESI bit 3). Received frames have
  echo_id 0xFFFFFFFF; anything else is the echo of a frame sent here.

In FD mode the adapter runs without hardware timestamps (wall-clock time is
used anyway), so frames carry no timestamp field.

``listen_only=True`` starts the channel with the gs_usb mode flag
LISTEN_ONLY (bit 0): the adapter receives but never drives the bus, so it
does not acknowledge frames either. Sending is then refused here as well.

Registered as the python-can interface ``gs_usb_n2k`` (entry point in
pyproject.toml), so N2KDevice.for_python_can("gs_usb_n2k", 0, ...) works.
The channel is the adapter's index among the candleLight adapters found, 0
for the first.
"""

from __future__ import annotations

import struct
import time
from dataclasses import dataclass

import can
import usb.core
import usb.backend.libusb1
import usb.util
from can.exceptions import CanInitializationError
from can.interfaces.gs_usb import GsUsbBus
from gs_usb.gs_usb import GsUsb

try:
    import libusb

    # The first call caches the library; gs_usb's later get_backend() calls
    # without arguments then find it.
    usb.backend.libusb1.get_backend(find_library=lambda _name: libusb.dll._name)
except ImportError:  # libusb not installed: rely on a system-wide libusb-1.0
    pass


SAMPLE_POINT = 0.875        # the firmware's FDCAN1 samples at 87.5 %
DATA_SAMPLE_POINT = 0.75    # ... and at 75 % in the CAN FD data phase

# gs_usb protocol (Linux drivers/net/can/usb/gs_usb.c)
BREQ_BITTIMING = 1
BREQ_MODE = 2
BREQ_DATA_BITTIMING = 10
BREQ_BT_CONST_EXT = 11
MODE_RESET, MODE_START = 0, 1
FEATURE_FD = 1 << 8
FEATURE_BT_CONST_EXT = 1 << 10
MODE_FLAG_LISTEN_ONLY = 1 << 0
MODE_FLAG_HW_TIMESTAMP = 1 << 4
MODE_FLAG_FD = 1 << 8
FEATURE_LISTEN_ONLY = 1 << 0
FLAG_FD, FLAG_BRS, FLAG_ESI = 1 << 1, 1 << 2, 1 << 3
ECHO_ID_RX = 0xFFFFFFFF
CAN_EFF_FLAG, CAN_RTR_FLAG, CAN_ERR_FLAG = 0x80000000, 0x40000000, 0x20000000
HEADER = struct.Struct("<IIBBBB")      # echo_id, can_id, dlc, channel, flags, reserved
EP_OUT, EP_IN = 0x02, 0x81
DLC_BYTES = (0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64)


@dataclass
class Limits:
    """Bit timing limits of one phase, as the adapter reports them."""
    fclk_can: int
    tseg1_min: int
    tseg1_max: int
    tseg2_min: int
    tseg2_max: int
    sjw_max: int
    brp_min: int
    brp_max: int


def bit_timing(cap, bitrate: int, sample_point: float = SAMPLE_POINT,
               sjw: int | None = 4) -> tuple[int, int, int, int]:
    """(brp, tseg1, tseg2, sjw) for ``bitrate`` within the adapter's limits.

    tseg1 is prop + phase 1. Prefers the most time quanta per bit (up to 40)
    that give the bit rate exactly, with the sample point near
    ``sample_point``. sjw None means sjw = tseg2.
    """
    for nbt in range(40, 7, -1):
        brp, rest = divmod(cap.fclk_can, bitrate * nbt)
        if rest or not cap.brp_min <= brp <= cap.brp_max:
            continue
        tseg2 = max(round(nbt * (1 - sample_point)), cap.tseg2_min)
        tseg1 = nbt - 1 - tseg2
        if not cap.tseg1_min <= tseg1 <= cap.tseg1_max or tseg2 > cap.tseg2_max:
            continue
        return brp, tseg1, tseg2, min(tseg2 if sjw is None else sjw, tseg2, cap.sjw_max)
    raise CanInitializationError(
        f"no bit timing for {bitrate} bit/s with a {cap.fclk_can} Hz CAN clock")


def parse_bt_const_ext(data: bytes) -> tuple[int, Limits, Limits]:
    """(feature, nominal limits, data limits) from a BT_CONST_EXT reply (18 x u32)."""
    v = struct.unpack("<18I", bytes(data[:72]))
    feature, fclk = v[0], v[1]
    nominal = Limits(fclk, v[2], v[3], v[4], v[5], v[6], v[7], v[8])
    data_phase = Limits(fclk, v[10], v[11], v[12], v[13], v[14], v[15], v[16])
    return feature, nominal, data_phase


def len_to_dlc(length: int) -> int:
    """DLC code for a data length; the length must be a valid CAN FD length."""
    try:
        return DLC_BYTES.index(length)
    except ValueError:
        raise ValueError(f"{length} is not a CAN FD data length") from None


def pack_frame(msg: can.Message, echo_id: int = 0) -> bytes:
    """A python-can Message as a gs_usb host frame (no timestamp field)."""
    can_id = msg.arbitration_id | (CAN_EFF_FLAG if msg.is_extended_id else 0)
    if msg.is_remote_frame:
        can_id |= CAN_RTR_FLAG
    flags = 0
    if msg.is_fd:
        flags |= FLAG_FD | (FLAG_BRS if msg.bitrate_switch else 0)
        size = 64
    else:
        size = 8
    data = bytes(msg.data)
    if len(data) > size:
        raise ValueError(f"{len(data)} data bytes in a {'FD' if msg.is_fd else 'classic'} frame")
    dlc = len_to_dlc(len(data)) if msg.is_fd else (msg.dlc if msg.is_remote_frame else len(data))
    return HEADER.pack(echo_id, can_id, dlc, 0, flags, 0) + data.ljust(size, b"\0")


def unpack_frame(raw: bytes) -> tuple[int, can.Message]:
    """(echo_id, Message) from a gs_usb device frame. Timestamp: now, wall clock."""
    echo_id, can_id, dlc, channel, flags, _ = HEADER.unpack_from(raw)
    is_fd = bool(flags & FLAG_FD)
    length = DLC_BYTES[dlc & 0x0F] if is_fd else min(dlc, 8)
    rtr = bool(can_id & CAN_RTR_FLAG)
    return echo_id, can.Message(
        timestamp=time.time(),
        arbitration_id=can_id & 0x1FFFFFFF,
        is_extended_id=bool(can_id & CAN_EFF_FLAG),
        is_remote_frame=rtr,
        is_error_frame=bool(can_id & CAN_ERR_FLAG),
        is_fd=is_fd,
        bitrate_switch=bool(flags & FLAG_BRS),
        error_state_indicator=bool(flags & FLAG_ESI),
        dlc=dlc if rtr else length,
        data=b"" if rtr else bytes(raw[HEADER.size:HEADER.size + length]),
        channel=channel,
        is_rx=echo_id == ECHO_ID_RX,
    )


def start_flags(feature: int, fd: bool, listen_only: bool) -> int:
    """gs_usb mode flags to start the channel with. Classic mode keeps the
    hardware timestamps the gs_usb package asks for by default; FD mode runs
    without them. Raises if the adapter cannot do what is asked."""
    flags = MODE_FLAG_FD if fd else MODE_FLAG_HW_TIMESTAMP
    if listen_only:
        if not feature & FEATURE_LISTEN_ONLY:
            raise CanInitializationError(
                f"this candleLight adapter does not report listen-only (feature 0x{feature:08X})")
        flags |= MODE_FLAG_LISTEN_ONLY
    return flags


def release(dev: GsUsb) -> None:
    """Close the libusb handle a GsUsb device holds. On Windows only one handle
    to a device can be open; pyusb otherwise keeps it until garbage collection."""
    try:
        usb.util.dispose_resources(dev.gs_usb)
    except Exception:       # noqa: BLE001 - nothing more to give back
        pass


def probe(index: int = 0, bitrate: int = 500_000, data_bitrate: int = 2_000_000) -> str:
    """The adapter's FD limits and the timing it would get, as text.
    Only control reads: the CAN channel is not started."""
    devs = GsUsb.scan()
    if len(devs) <= index:
        raise SystemExit(f"candleLight adapter {index} not found ({len(devs)} found)")
    dev = devs[index]
    feature = dev.device_capability.feature
    lines = [f"{dev}", f"  feature 0x{feature:08X}: CAN FD {'yes' if feature & FEATURE_FD else 'no'}, "
             f"BT_CONST_EXT {'yes' if feature & FEATURE_BT_CONST_EXT else 'no'}"]
    if feature & FEATURE_FD and feature & FEATURE_BT_CONST_EXT:
        _, nominal, data_phase = parse_bt_const_ext(
            dev.gs_usb.ctrl_transfer(0xC1, BREQ_BT_CONST_EXT, 0, 0, 72))
        for name, lim, rate, sp, sjw in (("arbitration", nominal, bitrate, SAMPLE_POINT, 4),
                                         ("data", data_phase, data_bitrate, DATA_SAMPLE_POINT, None)):
            brp, tseg1, tseg2, s = bit_timing(lim, rate, sp, sjw)
            lines.append(f"  {name} limits: clock {lim.fclk_can} Hz, brp {lim.brp_min}..{lim.brp_max}, "
                         f"tseg1 {lim.tseg1_min}..{lim.tseg1_max}, tseg2 {lim.tseg2_min}..{lim.tseg2_max}, "
                         f"sjw <= {lim.sjw_max}")
            lines.append(f"  {name} {rate} bit/s: prescaler {brp} | 1 + {tseg1} + {tseg2} = "
                         f"{1 + tseg1 + tseg2} tq | sample point "
                         f"{100 * (1 + tseg1) / (1 + tseg1 + tseg2):.1f} % | SJW {s}")
    return "\n".join(lines)


class WallClockGsUsbBus(GsUsbBus):
    """GsUsbBus without echoes, with wall-clock timestamps, with its own bit
    timing, with CAN FD (``fd=True, data_bitrate=...``) and with
    ``listen_only=True``."""

    # Same steps as GsUsbBus.__init__ (python-can 4.6), except the timing.
    def __init__(self, channel, bitrate: int = 250_000, index=None, can_filters=None,
                 fd: bool = False, data_bitrate: int | None = None,
                 listen_only: bool = False, **kwargs):
        self._is_shutdown = False
        index = channel if index is None else index
        devs = GsUsb.scan()
        if len(devs) <= index:
            raise CanInitializationError(
                f"Cannot find candleLight adapter {index}. Adapters found: {len(devs)}")
        self.gs_usb = devs[index]
        for other in devs:
            if other is not self.gs_usb:
                release(other)
        self._index = index
        self.channel_info = channel
        self._can_protocol = can.CanProtocol.CAN_FD if fd else can.CanProtocol.CAN_20
        self._fd = fd
        self._bitrate = bitrate
        self._data_bitrate = data_bitrate
        self.listen_only = listen_only
        self.timing = None          # (nominal, data) as (brp, tseg1, tseg2, sjw), for printing

        try:
            if fd:
                self._start_fd(bitrate, data_bitrate)
            else:
                flags = start_flags(self.gs_usb.device_capability.feature, False, listen_only)
                nominal = bit_timing(self.gs_usb.device_capability, bitrate)
                self._set_timing(BREQ_BITTIMING, nominal)
                self.gs_usb.start(flags)
                self.timing = (nominal, None)
        except BaseException:
            release(self.gs_usb)    # so the next try isn't refused
            self._is_shutdown = True
            raise
        can.BusABC.__init__(self, channel=channel, can_filters=can_filters, **kwargs)

    def _set_timing(self, request: int, timing: tuple[int, int, int, int]) -> None:
        brp, tseg1, tseg2, sjw = timing
        prop_seg = 1
        payload = struct.pack("<5I", prop_seg, tseg1 - prop_seg, tseg2, sjw, brp)
        self.gs_usb.gs_usb.ctrl_transfer(0x41, request, 0, 0, payload)

    def _start_fd(self, bitrate: int, data_bitrate: int | None) -> None:
        """Set both timings and start the channel in FD mode (the gs_usb
        package's start() strips the FD flag, so this does it itself)."""
        if not data_bitrate:
            raise CanInitializationError("fd=True needs data_bitrate")
        dev = self.gs_usb.gs_usb
        feature = self.gs_usb.device_capability.feature
        if not feature & FEATURE_FD or not feature & FEATURE_BT_CONST_EXT:
            raise CanInitializationError(
                f"this candleLight adapter does not report CAN FD (feature 0x{feature:08X})")
        _, nominal_limits, data_limits = parse_bt_const_ext(
            dev.ctrl_transfer(0xC1, BREQ_BT_CONST_EXT, 0, 0, 72))
        nominal = bit_timing(nominal_limits, bitrate)
        data_phase = bit_timing(data_limits, data_bitrate, DATA_SAMPLE_POINT, sjw=None)
        flags = start_flags(feature, True, self.listen_only)

        dev.reset()                 # as GsUsb.start() does, so it can be restarted
        self._set_timing(BREQ_BITTIMING, nominal)
        self._set_timing(BREQ_DATA_BITTIMING, data_phase)
        dev.ctrl_transfer(0x41, BREQ_MODE, 0, 0, struct.pack("<II", MODE_START, flags))
        self.gs_usb.device_flags = flags
        self.timing = (nominal, data_phase)

    def shutdown(self) -> None:
        """Stop the channel and give the USB device back.

        GsUsbBus.shutdown leaves the libusb handle open. On Windows only one
        handle to the device can be open, so a second open in the same
        program (the GUI's Stop, then Start) failed with "Access denied".
        """
        if self._is_shutdown:
            return
        can.BusABC.shutdown(self)
        self.gs_usb.stop()
        release(self.gs_usb)
        self._is_shutdown = True

    def send(self, msg: can.Message, timeout=None) -> None:
        if self.listen_only:
            raise can.CanOperationError("this adapter was opened listen-only: it cannot send")
        if not self._fd:
            if msg.is_fd:
                raise can.CanOperationError("FD frame on a bus opened without fd=True")
            super().send(msg, timeout)
            return
        try:
            self.gs_usb.gs_usb.write(EP_OUT, pack_frame(msg),
                                     int(timeout * 1000) if timeout else 1000)
        except usb.core.USBError as e:
            raise can.CanOperationError(f"send failed: {e}") from e

    def _recv_internal(self, timeout):
        if self._fd:
            return self._recv_fd(timeout)
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            remaining = None if deadline is None else max(deadline - time.monotonic(), 0.001)
            msg, filtered = super()._recv_internal(remaining)
            if msg is None:
                return None, filtered
            if not msg.is_rx:          # echo of a frame this adapter sent
                if deadline is not None and time.monotonic() >= deadline:
                    return None, filtered
                continue
            msg.timestamp = time.time()
            return msg, filtered

    def _recv_fd(self, timeout):
        """Read device frames until a received one (not an echo) or the timeout."""
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            if deadline is None:
                wait_ms = 1000
            else:
                wait_ms = int((deadline - time.monotonic()) * 1000)
                if wait_ms <= 0:
                    return None, False
            try:
                raw = self.gs_usb.gs_usb.read(EP_IN, HEADER.size + 64 + 4, max(wait_ms, 1))
            except usb.core.USBTimeoutError:
                if deadline is None:
                    continue
                return None, False
            except usb.core.USBError as e:
                raise can.CanOperationError(f"receive failed: {e}") from e
            echo_id, msg = unpack_frame(bytes(raw))
            if echo_id != ECHO_ID_RX:   # echo of a frame this adapter sent
                continue
            return msg, False
