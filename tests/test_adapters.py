"""adapters.py with made-up device lists: no hardware, same result on any PC."""

import json

import pytest

from n2k_tools import adapters as A
from n2k_tools.bench import NODE_ADAPTER, SNIFFER_ADAPTER


def pcan_config(device_id, name="PCAN-USB FD", fd=True, condition=A.PCAN_AVAILABLE):
    # The fields python-can's detect_available_configs("pcan") gives.
    return {"interface": "pcan", "channel": "PCAN_USBBUS1", "supports_fd": fd,
            "device_id": device_id, "device_name": name, "channel_condition": condition}


class FakeGsUsb:
    def __init__(self, serial):
        self.serial_number = serial


class NoSerial:
    @property
    def serial_number(self):
        raise OSError("access denied")


# The bench on 2026-12-31: PCAN-USB FD and WeAct; no classic PCAN-USB.
BENCH_PCAN = A.find_pcan([pcan_config(0)])
BENCH_GS = A.find_gs_usb([FakeGsUsb("207333914C45500B2")])


def test_pcan_found_and_named():
    (f,) = BENCH_PCAN
    assert (f.kind, f.name, f.adapter, f.usable) == ("pcan", "PCAN-USB FD", "pcan-fd", True)
    assert f.line() == "PCAN-USB FD, device ID 0, CAN FD, free  (--adapter pcan-fd)"


@pytest.mark.parametrize("condition, text, usable", [
    (A.PCAN_AVAILABLE, "free", True),
    (A.PCAN_OCCUPIED, "in use by another program", False),
    (A.PCAN_PCANVIEW, "open in PCAN-View (can be shared)", True),
    (A.PCAN_UNAVAILABLE, "not available", False),
])
def test_pcan_conditions(condition, text, usable):
    (f,) = A.find_pcan([pcan_config(0, condition=condition)])
    assert f.detail.endswith(text) and f.usable is usable


def test_pcan_unknown_device_id_has_no_adapter_name():
    (f,) = A.find_pcan([pcan_config(7, name="PCAN-USB", fd=False)])
    assert f.adapter == "" and "classic CAN only" in f.detail


def test_gs_usb_found():
    (f,) = BENCH_GS
    assert f.adapter == "weact"
    assert f.detail == "gs_usb index 0, serial 207333914C45500B2"
    (g,) = A.find_gs_usb([NoSerial()])
    assert g.detail == "gs_usb index 0"


def test_ready_adapters_have_no_problem():
    assert A.problem("pcan-fd", BENCH_PCAN, BENCH_GS) is None
    assert A.problem("weact", BENCH_PCAN, BENCH_GS) is None


def test_missing_pcan_says_what_is_there():
    why = A.problem("pcan", BENCH_PCAN, BENCH_GS)
    assert why.startswith("PCAN-USB (device ID 255) not found. Found: PCAN-USB FD, device ID 0")
    assert "(--adapter weact)" in why


def test_busy_pcan():
    busy = A.find_pcan([pcan_config(0, condition=A.PCAN_OCCUPIED)])
    assert A.problem("pcan-fd", busy, BENCH_GS).startswith(
        "PCAN-USB FD (device ID 0) is in use by another program.")


def test_nothing_plugged_in():
    why = A.problem("weact", [], [])
    assert why.startswith("WeAct USB to CAN V2")
    assert "No PEAK or candleLight adapter found" in why


def test_names_it_cannot_check_are_left_alone():
    assert A.problem("socketcan:can0", [], []) is None
    assert A.problem("virtual:test", [], []) is None


def test_require_raises(monkeypatch):
    monkeypatch.setattr(A, "find_pcan", lambda configs=None: [])
    monkeypatch.setattr(A, "find_gs_usb", lambda devices=None: [])
    with pytest.raises(A.AdapterUnavailable, match="not found"):
        A.require("pcan-fd")


# What Get-PnpDevice ... | ConvertTo-Json gave on 2026-12-31 (shortened).
PNP = json.dumps([
    {"InstanceId": "USB\\VID_0471&PID_1200\\00020080418", "FriendlyName": "ZLG USBCAN", "Problem": 39},
    {"InstanceId": "USB\\VID_1D50&PID_606F&MI_00\\B&2976865&0&0000", "FriendlyName": "CAN FD Interface",
     "Problem": 0},
    {"InstanceId": "USB\\VID_0BFD&PID_0117\\12345", "FriendlyName": "Kvaser Leaf Light v2", "Problem": 0},
    {"InstanceId": "USB\\VID_1234&PID_5678\\1", "FriendlyName": "Something else", "Problem": 0},
])


def test_parse_pnp_skips_interfaces():
    devices = A.parse_pnp(PNP)
    assert [(d.vid, d.pid) for d in devices] == [(0x0471, 0x1200), (0x0BFD, 0x0117), (0x1234, 0x5678)]
    assert devices[0].problem == 39


def test_parse_pnp_one_object_and_empty():
    one = json.dumps({"InstanceId": "USB\\VID_0471&PID_1200\\1", "FriendlyName": "ZLG USBCAN",
                      "Problem": 0})
    assert len(A.parse_pnp(one)) == 1
    assert A.parse_pnp("") == []


def test_other_adapters_named_not_usable():
    found = A.find_other(A.parse_pnp(PNP))
    assert [f.line() for f in found] == [
        'ZLG USBCAN-I/II or a copy ("ZLG USBCAN"), USB 0471:1200, '
        "driver not working (Windows code 39), not supported here",
        'Kvaser adapter ("Kvaser Leaf Light v2"), USB 0BFD:0117, driver loaded, not supported here',
    ]
    assert not any(f.usable for f in found)


def test_defaults_fit_the_bench():
    # A node or checker and a sniffer at the same time, each on its own adapter.
    assert (NODE_ADAPTER, SNIFFER_ADAPTER) == ("pcan-fd", "weact")
