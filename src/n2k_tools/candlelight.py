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

Registered as the python-can interface ``gs_usb_n2k`` (entry point in
pyproject.toml), so N2KDevice.for_python_can("gs_usb_n2k", 0, ...) works.
The channel is the adapter's index among the candleLight adapters found, 0
for the first.
"""

from __future__ import annotations

import time

import can
import usb.backend.libusb1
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


SAMPLE_POINT = 0.875   # the firmware's FDCAN1 samples at 88 %


def bit_timing(cap, bitrate: int) -> tuple[int, int, int, int]:
    """(brp, tseg1, tseg2, sjw) for ``bitrate`` within the adapter's limits.

    tseg1 is prop + phase 1. Prefers the most time quanta per bit (up to 40)
    that give the bit rate exactly, with the sample point near SAMPLE_POINT.
    """
    for nbt in range(40, 7, -1):
        brp, rest = divmod(cap.fclk_can, bitrate * nbt)
        if rest or not cap.brp_min <= brp <= cap.brp_max:
            continue
        tseg2 = max(round(nbt * (1 - SAMPLE_POINT)), cap.tseg2_min)
        tseg1 = nbt - 1 - tseg2
        if tseg1 > cap.tseg1_max or tseg2 > cap.tseg2_max:
            continue
        return brp, tseg1, tseg2, min(4, tseg2, cap.sjw_max)
    raise CanInitializationError(
        f"no bit timing for {bitrate} bit/s with a {cap.fclk_can} Hz CAN clock")


class WallClockGsUsbBus(GsUsbBus):
    """GsUsbBus without echoes, with wall-clock timestamps, with its own bit timing."""

    # Same steps as GsUsbBus.__init__ (python-can 4.6), except the timing.
    def __init__(self, channel, bitrate: int = 250_000, index=None, can_filters=None, **kwargs):
        self._is_shutdown = False
        index = channel if index is None else index
        devs = GsUsb.scan()
        if len(devs) <= index:
            raise CanInitializationError(
                f"Cannot find candleLight adapter {index}. Adapters found: {len(devs)}")
        self.gs_usb = devs[index]
        self._index = index
        self.channel_info = channel
        self._can_protocol = can.CanProtocol.CAN_20

        brp, tseg1, tseg2, sjw = bit_timing(self.gs_usb.device_capability, bitrate)
        prop_seg = 1
        self.gs_usb.set_timing(prop_seg=prop_seg, phase_seg1=tseg1 - prop_seg,
                               phase_seg2=tseg2, sjw=sjw, brp=brp)
        self.gs_usb.start()
        self._bitrate = bitrate
        can.BusABC.__init__(self, channel=channel, can_filters=can_filters, **kwargs)

    def _recv_internal(self, timeout):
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
