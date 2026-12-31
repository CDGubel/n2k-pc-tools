"""Which CAN adapters are plugged in. Nothing here opens a bus.

Three sources:

- PEAK: PCAN-Basic's list of attached channels (via python-can). It gives
  each device's name, device ID, whether it does CAN FD, and whether another
  program already has it open;
- candleLight (gs_usb), such as the WeAct USB to CAN V2: the USB devices
  that answer like gs_usb, found through libusb;
- other CAN adapters these tools can't use, so they can be named rather
  than ignored: on Windows from the Plug and Play list (which also shows a
  driver that failed to load), elsewhere from libusb. They're recognised by
  their USB vendor and product IDs in ``KNOWN_OTHER``.

``find_all()`` lists everything; ``require(adapter)`` checks one of
``bench.ADAPTERS`` before a script opens it, so a missing or busy adapter
gives a plain sentence instead of python-can's "Cannot find a channel with
ID 000000ff".
"""

from __future__ import annotations

import json
import logging
import platform
import re
import subprocess
from dataclasses import dataclass

from n2k_tools.bench import ADAPTERS

log = logging.getLogger(__name__)

# PCAN-Basic channel conditions (PCAN_CHANNEL_*).
PCAN_UNAVAILABLE, PCAN_AVAILABLE, PCAN_OCCUPIED, PCAN_PCANVIEW = 0, 1, 2, 3

PEAK_VID = 0x0C72
CANDLELIGHT_IDS = {(0x1D50, 0x606F)}

# CAN adapters these tools can't use, by USB (vendor, product); product None
# matches any product of that vendor.
KNOWN_OTHER: dict[tuple[int, int | None], str] = {
    (0x0471, 0x1200): "ZLG USBCAN-I/II or a copy",
    (0x04D8, 0x0053): "CANalyst-II or a copy",
    (0x0BFD, None): "Kvaser adapter",
    (0x1248, None): "Vector adapter",
}


class AdapterUnavailable(RuntimeError):
    """The adapter asked for isn't plugged in, or another program has it."""


@dataclass(frozen=True)
class Found:
    kind: str               # "pcan", "gs_usb" or "other"
    name: str               # what the device calls itself, or what it's known as
    detail: str = ""        # device ID, CAN FD, free or in use, driver state
    adapter: str = ""       # the bench.ADAPTERS name that uses it, if any
    usable: bool = True     # these tools can open it now

    def line(self) -> str:
        parts = [self.name]
        if self.detail:
            parts.append(self.detail)
        text = ", ".join(parts)
        if self.adapter:
            text += f"  (--adapter {self.adapter})"
        return text


# ---------------------------------------------------------------- PEAK

def _pcan_configs() -> list[dict]:
    """PCAN-Basic's attached channels; empty if PCAN-Basic isn't installed."""
    try:
        import can
        return list(can.detect_available_configs("pcan"))
    except Exception as e:      # noqa: BLE001 - a missing DLL must not stop the listing
        log.debug("PCAN detection failed: %r", e)
        return []


def _pcan_adapter_name(device_id: int) -> str:
    for name, a in ADAPTERS.items():
        if a["interface"] == "pcan_n2k" and a["options"].get("device_id") == device_id:
            return name
    return ""


def pcan_condition_text(condition: int) -> str:
    return {PCAN_AVAILABLE: "free",
            PCAN_OCCUPIED: "in use by another program",
            PCAN_PCANVIEW: "open in PCAN-View (can be shared)"}.get(condition, "not available")


def find_pcan(configs: list[dict] | None = None) -> list[Found]:
    configs = _pcan_configs() if configs is None else configs
    found = []
    for c in configs:
        cond = c.get("channel_condition", PCAN_UNAVAILABLE)
        fd = "CAN FD" if c.get("supports_fd") else "classic CAN only"
        found.append(Found(
            kind="pcan",
            name=c.get("device_name", "PEAK device"),
            detail=f"device ID {c.get('device_id')}, {fd}, {pcan_condition_text(cond)}",
            adapter=_pcan_adapter_name(c.get("device_id")),
            usable=cond in (PCAN_AVAILABLE, PCAN_PCANVIEW)))
    return found


# ----------------------------------------------------------- candleLight

def _gs_usb_devices() -> list:
    try:
        import n2k_tools.candlelight  # noqa: F401 - loads the libusb DLL on Windows
        from gs_usb.gs_usb import GsUsb
        return list(GsUsb.scan())
    except Exception as e:      # noqa: BLE001
        log.debug("candleLight detection failed: %r", e)
        return []


def _release(device) -> None:
    """Close the USB handle reading the serial opened, so the adapter can
    still be opened afterwards in this program (Windows allows one handle)."""
    try:
        from n2k_tools.candlelight import release
        release(device)
    except Exception:           # noqa: BLE001 - a fake device in tests, or no libusb
        pass


def _gs_usb_adapter_name(index: int) -> str:
    for name, a in ADAPTERS.items():
        if a["interface"] == "gs_usb_n2k" and a["channel"] == index:
            return name
    return ""


def find_gs_usb(devices: list | None = None) -> list[Found]:
    devices = _gs_usb_devices() if devices is None else devices
    found = []
    for i, d in enumerate(devices):
        try:
            serial = d.serial_number
        except Exception:       # noqa: BLE001 - reading the serial needs the device; skip it
            serial = ""
        _release(d)
        detail = f"gs_usb index {i}" + (f", serial {serial}" if serial else "")
        found.append(Found(kind="gs_usb", name="candleLight adapter", detail=detail,
                           adapter=_gs_usb_adapter_name(i)))
    return found


# ------------------------------------------------------------ the others

@dataclass(frozen=True)
class UsbDevice:
    vid: int
    pid: int
    name: str = ""
    problem: int = 0        # Windows device problem code; 0 = working


def known_other(vid: int, pid: int) -> str:
    return KNOWN_OTHER.get((vid, pid)) or KNOWN_OTHER.get((vid, None), "")


_PNP_ID = re.compile(r"^USB\\VID_([0-9A-F]{4})&PID_([0-9A-F]{4})\\", re.IGNORECASE)


def parse_pnp(text: str) -> list[UsbDevice]:
    """USB devices from Get-PnpDevice ... | ConvertTo-Json (one object or a list).
    Interfaces of a composite device (…&MI_xx) are left out."""
    if not text.strip():
        return []
    data = json.loads(text)
    if isinstance(data, dict):
        data = [data]
    out = []
    for d in data:
        m = _PNP_ID.match(d.get("InstanceId") or "")
        if m:
            out.append(UsbDevice(int(m[1], 16), int(m[2], 16), d.get("FriendlyName") or "",
                                 int(d.get("Problem") or 0)))
    return out


def _usb_devices() -> list[UsbDevice]:
    """The USB devices of the vendors in KNOWN_OTHER."""
    vids = sorted({vid for vid, _ in KNOWN_OTHER})
    if platform.system() == "Windows":
        pattern = "|".join(f"{v:04X}" for v in vids)
        cmd = ("Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -match "
               f"'^USB\\\\VID_({pattern})' }} | Select-Object InstanceId,FriendlyName,Problem "
               "| ConvertTo-Json")
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                               capture_output=True, text=True, timeout=20)
            return parse_pnp(r.stdout)
        except Exception as e:  # noqa: BLE001
            log.debug("Plug and Play query failed: %r", e)
            return []
    try:
        import usb.core
        return [UsbDevice(d.idVendor, d.idProduct)
                for d in usb.core.find(find_all=True) if d.idVendor in vids]
    except Exception as e:      # noqa: BLE001
        log.debug("libusb query failed: %r", e)
        return []


def find_other(devices: list[UsbDevice] | None = None) -> list[Found]:
    devices = _usb_devices() if devices is None else devices
    found = []
    for d in devices:
        known = known_other(d.vid, d.pid)
        if not known:
            continue
        driver = (f"driver not working (Windows code {d.problem})" if d.problem
                  else "driver loaded")
        name = known + (f" (\"{d.name}\")" if d.name else "")
        found.append(Found(kind="other", name=name,
                           detail=f"USB {d.vid:04X}:{d.pid:04X}, {driver}, not supported here",
                           usable=False))
    return found


# --------------------------------------------------------------- overall

def find_all(others: bool = True) -> list[Found]:
    """Every adapter found. ``others=False`` skips the slower search for
    adapters these tools can't use (about 2 s on Windows)."""
    return find_pcan() + find_gs_usb() + (find_other() if others else [])


def problem(adapter: str, pcan: list[Found] | None = None,
            gs_usb: list[Found] | None = None) -> str | None:
    """Why ``adapter`` (a bench.ADAPTERS name) can't be opened now, or None.

    Adapters this can't check (socketcan:..., virtual:..., names it doesn't
    know) are left to the code that opens them."""
    a = ADAPTERS.get(adapter)
    if a is None:
        return None
    label = a["label"].replace(", classic CAN", "")
    if a["interface"] == "pcan_n2k":
        pcan = find_pcan() if pcan is None else pcan
        mine = [f for f in pcan if f.adapter == adapter]
        if mine and mine[0].usable:
            return None
        why = (f"{label} is {mine[0].detail.rsplit(', ', 1)[-1]}" if mine
               else f"{label} not found")
        return f"{why}. {_what_is_there(pcan, gs_usb)}"
    if a["interface"] == "gs_usb_n2k":
        gs_usb = find_gs_usb() if gs_usb is None else gs_usb
        if any(f.adapter == adapter for f in gs_usb):
            return None
        return f"{label} not found. {_what_is_there(pcan, gs_usb)}"
    return None


def _what_is_there(pcan: list[Found] | None, gs_usb: list[Found] | None) -> str:
    pcan = find_pcan() if pcan is None else pcan
    gs_usb = find_gs_usb() if gs_usb is None else gs_usb
    found = pcan + gs_usb
    if not found:
        return "No PEAK or candleLight adapter found (python scripts\\n2k_adapters.py lists them)."
    return "Found: " + "; ".join(f.line() for f in found) + "."


def require(adapter: str) -> None:
    """Raise AdapterUnavailable if ``adapter`` can't be opened now."""
    why = problem(adapter)
    if why:
        raise AdapterUnavailable(why)
