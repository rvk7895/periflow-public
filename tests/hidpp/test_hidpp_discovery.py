"""Discovery tests against a fake /sys/class/hidraw tree and fake hidapi.

The sysfs walker takes its root as a parameter, so the tests build the tree
under tmp_path: each hidrawN/device/uevent carries the HID_NAME and HID_ID
lines the real kernel writes. No root, no hardware.
"""
from __future__ import annotations

import sys

import pytest

from pathlib import Path

from periflow.hidpp import DeviceHandle, HidppError
from periflow.hidpp import discovery
from periflow.hidpp.discovery import (
    _hidapi_handles,
    _linux_handles,
    _parse_hid_id,
    _parse_uevent,
    open_device,
)


def make_hidraw(root: Path, node: str, name: str, hid_id: str) -> str:
    """Create one fake /sys/class/hidraw/<node>/device/uevent entry."""
    device_dir = root / node / "device"
    device_dir.mkdir(parents=True)
    (device_dir / "uevent").write_text(
        f"DRIVER=hid-generic\n"
        f"HID_ID={hid_id}\n"
        f'HID_NAME="{name}"\n'
        f"HID_PHYS=usb-0000:00:14.0-2/input0\n"
        f"MODALIAS=hid:b0003g0001v0000046Dp0000C52B\n"
    )
    return f"/dev/{node}"


def test_parse_uevent_handles_quotes_and_junk():
    info = _parse_uevent('DRIVER=hid-generic\nHID_NAME="MX Master 3"\nBROKEN\nHID_ID=0003:0000046D:0000C52B\n')
    assert info["HID_NAME"] == "MX Master 3"
    assert info["HID_ID"] == "0003:0000046D:0000C52B"
    assert "BROKEN" not in info


def test_parse_hid_id():
    assert _parse_hid_id("0003:0000046D:0000C52B") == (0x0003, 0x046D, 0xC52B)
    assert _parse_hid_id("garbage") is None
    assert _parse_hid_id("0003:0000046D:zzzz") is None


def test_direct_bluetooth_mouse_is_matched_case_insensitively(tmp_path):
    path = make_hidraw(tmp_path, "hidraw0", "MX Master 3", "0005:0000046D:0000B010")
    handles = _linux_handles("mx master", tmp_path)
    assert handles == [DeviceHandle(path, 0xFF, "MX Master 3")]


def test_direct_usb_mouse_matches_by_substring(tmp_path):
    make_hidraw(tmp_path, "hidraw1", "Logitech MX Master 3", "0003:0000046D:00001000")
    handles = _linux_handles("MX Master 3", tmp_path)
    assert [h.device_index for h in handles] == [0xFF]
    assert handles[0].transport_hint == "/dev/hidraw1"


def test_a_list_of_names_matches_any_needle(tmp_path):
    # A device renamed across transports (USB vs Bluetooth names) stays
    # findable with one config line listing both names.
    make_hidraw(tmp_path, "hidraw0", "MX Master 3S", "0005:0000046D:0000B010")
    assert _linux_handles(["MX Master 3", "MX Anywhere"], tmp_path)
    assert _linux_handles(["anything else", "mx master 3"], tmp_path)
    assert _linux_handles(["nope", "also nope"], tmp_path) == []


def test_unifying_receiver_yields_one_handle_per_slot(tmp_path):
    path = make_hidraw(
        tmp_path, "hidraw2", "Logitech USB Unifying Receiver", "0003:0000046D:0000C52B"
    )
    handles = _linux_handles("MX Master 3", tmp_path)
    assert handles == [
        DeviceHandle(path, slot, "Logitech USB Unifying Receiver")
        for slot in range(1, 7)
    ]
    # The receiver branch does not depend on the query: sysfs cannot name
    # the paired devices at all.
    assert _linux_handles("anything else", tmp_path) == handles


def test_bolt_receiver_is_detected_by_product_id(tmp_path):
    path = make_hidraw(tmp_path, "hidraw0", "Some Odd Firmware Name", "0003:0000046D:0000C548")
    handles = _linux_handles("MX Master 3", tmp_path)
    assert [h.device_index for h in handles] == [1, 2, 3, 4, 5, 6]
    assert handles[0].transport_hint == path


def test_receiver_is_detected_by_name_marker(tmp_path):
    make_hidraw(tmp_path, "hidraw0", "Lightspeed Receiver", "0003:0000046D:0000ABCD")
    handles = _linux_handles("MX Master 3", tmp_path)
    assert [h.device_index for h in handles] == [1, 2, 3, 4, 5, 6]


def test_non_logitech_receiver_is_skipped(tmp_path):
    # Name matching for direct devices is vendor-agnostic by design; but a
    # receiver must be Logitech, or its slots would be dead weight.
    make_hidraw(tmp_path, "hidraw0", "ACME Unifying Receiver Dongle", "0003:00001234:0000ABCD")
    assert _linux_handles("MX Master 3", tmp_path) == []


def test_unrelated_logitech_device_is_skipped(tmp_path):
    make_hidraw(tmp_path, "hidraw0", "Logitech G915 Keyboard", "0003:0000046D:0000C341")
    assert _linux_handles("MX Master 3", tmp_path) == []


def test_missing_sysfs_root_returns_no_handles(tmp_path):
    assert _linux_handles("MX Master 3", tmp_path / "nope") == []


def test_nodes_are_walked_in_numeric_order(tmp_path):
    make_hidraw(tmp_path, "hidraw10", "MX Master 3", "0005:0000046D:0000B010")
    make_hidraw(tmp_path, "hidraw2", "MX Master 3", "0005:0000046D:0000B010")
    handles = _linux_handles("MX Master 3", tmp_path)
    assert [h.transport_hint for h in handles] == ["/dev/hidraw2", "/dev/hidraw10"]


def test_node_without_a_readable_uevent_is_skipped(tmp_path):
    (tmp_path / "hidraw7").mkdir()
    make_hidraw(tmp_path, "hidraw8", "MX Master 3", "0005:0000046D:0000B010")
    handles = _linux_handles("MX Master 3", tmp_path)
    assert [h.transport_hint for h in handles] == ["/dev/hidraw8"]


def test_find_change_host_devices_uses_the_real_sysfs_root(monkeypatch, tmp_path):
    make_hidraw(tmp_path, "hidraw0", "MX Master 3", "0005:0000046D:0000B010")
    monkeypatch.setattr(discovery, "SYS_CLASS_HIDRAW", tmp_path)
    monkeypatch.setattr(discovery.sys, "platform", "linux")
    handles = discovery.find_change_host_devices("MX Master 3")
    assert handles == [DeviceHandle("/dev/hidraw0", 0xFF, "MX Master 3")]


# -- hidapi enumeration ---------------------------------------------------------


def fake_enumerator(entries):
    def enumerate_entries():
        yield from entries

    return enumerate_entries


def test_hidapi_handles_direct_match_and_receiver_slots():
    entries = [
        {
            "path": b"bt0",
            "product_string": "MX Master 3",
            "usage_page": 0xFF00,
            "usage": 1,
            "vendor_id": 0x046D,
            "product_id": 0xB010,
        },
        {
            "path": b"usb0",
            "product_string": "Logitech USB Unifying Receiver",
            "usage_page": 0xFF00,
            "usage": 1,
            "vendor_id": 0x046D,
            "product_id": 0xC52B,
        },
    ]
    handles = _hidapi_handles("MX Master 3", fake_enumerator(entries))
    direct = [h for h in handles if h.device_index == 0xFF]
    slots = [h for h in handles if h.device_index != 0xFF]
    assert direct == [DeviceHandle("bt0", 0xFF, "MX Master 3")]
    assert [h.device_index for h in slots] == [1, 2, 3, 4, 5, 6]
    assert slots[0].product_name == "Logitech USB Unifying Receiver"


def test_hidapi_receiver_slots_need_the_vendor_collection():
    # A receiver interface outside the vendor usage page cannot speak HID++.
    entries = [
        {
            "path": b"usb0",
            "product_string": "Logitech USB Unifying Receiver",
            "usage_page": 0x0001,
            "usage": 0x0006,
            "vendor_id": 0x046D,
            "product_id": 0xC52B,
        }
    ]
    assert _hidapi_handles("anything", fake_enumerator(entries)) == []


def test_hidapi_direct_matches_ignore_usage_page_and_dedupe_paths():
    entries = [
        {"path": b"bt0", "product_string": "MX Master 3", "usage_page": 0x0001, "vendor_id": 0x046D, "product_id": 0xB010},
        {"path": b"bt0", "product_string": "MX Master 3", "usage_page": 0xFF00, "vendor_id": 0x046D, "product_id": 0xB010},
    ]
    handles = _hidapi_handles("mx master 3", fake_enumerator(entries))
    assert handles == [DeviceHandle("bt0", 0xFF, "MX Master 3")]


def test_hidapi_missing_package_raises_hidpp_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "hid", None)  # makes `import hid` fail

    def explode():
        import hid  # noqa: F401

    with pytest.raises(HidppError, match="pip install"):
        _hidapi_handles("MX Master 3", explode)


# -- open_device dispatch ---------------------------------------------------------


class RecordingTransport:
    """Stands in for a real transport class in the dispatch tests."""

    instances: list["RecordingTransport"] = []

    def __init__(self, path):
        self.path = path
        self.closed = False
        RecordingTransport.instances.append(self)

    def write_report(self, report: bytes) -> None: ...  # pragma: no cover

    def read_report(self, timeout: float):  # pragma: no cover
        return None

    def close(self) -> None:
        self.closed = True


def test_open_device_uses_hidraw_on_linux(monkeypatch):
    RecordingTransport.instances = []
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(discovery, "HidrawTransport", RecordingTransport)
    handle = DeviceHandle("/dev/hidraw3", 0xFF, "MX Master 3")

    device = open_device(handle)

    assert RecordingTransport.instances == [RecordingTransport.instances[0]]
    assert device.transport is RecordingTransport.instances[0]
    assert device.transport.path == "/dev/hidraw3"
    assert device.device_index == 0xFF


def test_open_device_uses_hidapi_elsewhere(monkeypatch):
    RecordingTransport.instances = []
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(discovery, "HidApiTransport", RecordingTransport)
    handle = DeviceHandle("3:4:5", 2, "MX Master 3")

    device = open_device(handle)

    assert device.transport is RecordingTransport.instances[0]
    assert device.transport.path == "3:4:5"
    assert device.device_index == 2

