"""Finding HID++ devices, and opening a handle.

Linux walks /sys/class/hidraw with the standard library only: each node's
``device/uevent`` carries HID_NAME and HID_ID. A node whose HID_NAME matches
the query is a directly connected device (Bluetooth or USB cable) and is
addressed at device index 0xFF. A Logitech receiver node cannot show the
names of the devices paired to it, so it yields one handle per slot 1..6 and
the daemon confirms changeHost by probing each handle.

macOS and Windows enumerate with hidapi; the import stays inside the
function so the package loads on Linux without the ``hid`` package.

Receiver product ids come from openlogi.org/hidpp/receivers: Bolt 046D:C548,
Unifying C52B/C532, Nano C534/C537, Lightspeed C539/C53A/C53F/C541/C547/C54D.
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path

from periflow.config import name_needles
from periflow.hidpp.device import Device
from periflow.hidpp.framing import (
    DIRECT_DEVICE_INDEX,
    HidppError,
    RECEIVER_SLOT_COUNT,
)
from periflow.hidpp.transport import HidApiTransport, HidrawTransport, Transport

SYS_CLASS_HIDRAW = Path("/sys/class/hidraw")
LOGITECH_VENDOR_ID = 0x046D

# Known Logitech receiver product ids (see module docstring).
RECEIVER_PRODUCT_IDS = frozenset(
    {0xC52B, 0xC532, 0xC534, 0xC537, 0xC539, 0xC53A, 0xC53F, 0xC541, 0xC547, 0xC54D, 0xC548}
)

# HID_NAME is the only other signal sysfs gives; receivers say one of these.
RECEIVER_NAME_MARKERS = ("receiver", "unifying", "bolt", "nano", "lightspeed", "dongle")

# Only vendor-defined collections speak HID++ (usage page 0xFF00 on Unifying,
# 0xFF43 on Bolt); hidapi exposes usage_page, sysfs does not.
VENDOR_USAGE_PAGE = 0xFF00


@dataclass(frozen=True)
class DeviceHandle:
    """A discovered device: where to open its transport and its device index."""

    transport_hint: str  # e.g. "/dev/hidraw3" or hidapi path
    device_index: int  # 0xFF for direct connections, 1..6 behind a receiver
    product_name: str


# -- uevent parsing ----------------------------------------------------------


def _parse_uevent(text: str) -> dict[str, str]:
    """Parse a /sys uevent file: KEY=VALUE lines, values sometimes quoted."""
    info: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if not sep:
            continue
        value = value.strip()
        if len(value) >= 2 and value.startswith('"') and value.endswith('"'):
            value = value[1:-1]
        info[key.strip()] = value
    return info


def _parse_hid_id(value: str) -> tuple[int, int, int] | None:
    """Parse HID_ID like '0003:0000046D:0000C52B' -> (bustype, vendor, product)."""
    parts = value.split(":")
    if len(parts) != 3:
        return None
    try:
        return int(parts[0], 16), int(parts[1], 16), int(parts[2], 16)
    except ValueError:
        return None


def _is_receiver(name: str, vendor_id: int, product_id: int) -> bool:
    """A Logitech node is a receiver if its product id or name says so."""
    if vendor_id != LOGITECH_VENDOR_ID:
        return False
    lowered = name.lower()
    return product_id in RECEIVER_PRODUCT_IDS or any(
        marker in lowered for marker in RECEIVER_NAME_MARKERS
    )


def _name_matches(product_name: str, name_contains: str | list[str]) -> bool:
    """Case-insensitive substring match, the config's [mouse] name_contains.

    Any needle wins (the config accepts a list for devices that rename
    themselves across transports); the rule is shared with evdev node
    matching via config.name_needles.
    """
    return any(needle in product_name.lower() for needle in name_needles(name_contains))


def _hidraw_sort_key(name: str) -> tuple[int, int, str]:
    """Order hidraw0, hidraw1, ..., hidraw10 numerically, others last."""
    match = re.fullmatch(r"hidraw(\d+)", name)
    if match is None:
        return (1, 0, name)
    return (0, int(match.group(1)), "")


def _linux_handles(name_contains: str | list[str], sysfs_root: Path) -> list[DeviceHandle]:
    """Walk one /sys/class/hidraw tree.

    The root is a parameter so tests can point it at a fake tree; the public
    entry point passes the real one.
    """
    handles: list[DeviceHandle] = []
    if not sysfs_root.is_dir():
        return handles
    for entry in sorted(sysfs_root.iterdir(), key=lambda path: _hidraw_sort_key(path.name)):
        if not entry.name.startswith("hidraw"):
            continue
        try:
            text = (entry / "device" / "uevent").read_text()
        except OSError:
            continue
        info = _parse_uevent(text)
        product_name = info.get("HID_NAME", "")
        hid_id = _parse_hid_id(info.get("HID_ID", ""))
        _, vendor_id, product_id = hid_id if hid_id is not None else (0, 0, 0)
        transport_hint = f"/dev/{entry.name}"
        if _is_receiver(product_name, vendor_id, product_id):
            # sysfs cannot see the paired devices behind the receiver, so
            # emit every slot and let the daemon probe for changeHost.
            handles.extend(
                DeviceHandle(transport_hint, slot, product_name)
                for slot in range(1, RECEIVER_SLOT_COUNT + 1)
            )
        elif _name_matches(product_name, name_contains):
            handles.append(DeviceHandle(transport_hint, DIRECT_DEVICE_INDEX, product_name))
    return handles


# -- hidapi enumeration --------------------------------------------------------


def _hidapi_enumerate() -> list[dict]:
    """Enumerate Logitech HID interfaces via hidapi, importing it lazily."""
    import hid

    return list(hid.enumerate(LOGITECH_VENDOR_ID, 0))


def _hidapi_handles(name_contains: str | list[str], enumerate_entries) -> list[DeviceHandle]:
    """Turn hidapi's interface list into handles (testable with a fake)."""
    try:
        entries = list(enumerate_entries())
    except ImportError as exc:
        raise HidppError(
            "enumerating HID++ devices on this platform needs the 'hid' "
            "package (pip install hidapi, or pip install periflow[hid])"
        ) from exc
    handles: list[DeviceHandle] = []
    seen: set = set()
    for info in entries:
        path = info.get("path")
        if path in seen:  # the same interface twice
            continue
        seen.add(path)
        product_name = info.get("product_string") or ""
        usage_page = info.get("usage_page") or 0
        vendor_id = info.get("vendor_id") or 0
        product_id = info.get("product_id") or 0
        if isinstance(path, bytes):
            # Keep raw paths in str without loss (see HidApiTransport).
            hint = path.decode("utf-8", "surrogateescape")
        else:
            hint = str(path)
        if _is_receiver(product_name, vendor_id, product_id):
            if usage_page >= VENDOR_USAGE_PAGE:
                # Only the receiver's vendor-defined collection speaks HID++.
                handles.extend(
                    DeviceHandle(hint, slot, product_name)
                    for slot in range(1, RECEIVER_SLOT_COUNT + 1)
                )
        elif _name_matches(product_name, name_contains):
            # Over Bluetooth a device shows one interface per collection and
            # the HID++ one is not always the vendor page, so do not filter;
            # the daemon's probe drops the unusable ones.
            handles.append(DeviceHandle(hint, DIRECT_DEVICE_INDEX, product_name))
    return handles


# -- public entry points -------------------------------------------------------


def find_change_host_devices(name_contains: str | list[str]) -> list[DeviceHandle]:
    """List HID++ devices whose product name matches and that support
    changeHost (has feature 0x1814). Works on the current OS.

    Discovery itself opens nothing: a receiver node yields one handle per
    slot (1..6) because sysfs and hidapi cannot name the paired devices, and
    the daemon confirms changeHost by probing each handle with
    ``open_device`` + ``Device.get_host_info``.
    """
    if sys.platform.startswith("linux"):
        return _linux_handles(name_contains, SYS_CLASS_HIDRAW)
    return _hidapi_handles(name_contains, _hidapi_enumerate)


def open_device(handle: DeviceHandle) -> Device:
    """Open a transport for a handle and return a Device bound to it.

    Linux uses the stdlib hidraw transport; other platforms lazily use the
    `hid` package.
    """
    if sys.platform.startswith("linux"):
        transport: Transport = HidrawTransport(handle.transport_hint)
    else:
        transport = HidApiTransport(handle.transport_hint)
    return Device(transport, handle.device_index)
