"""HID++ device control: talk to Logitech Easy-Switch devices like Flow does.

**Owner of this package: the hidpp worker.** Everything under periflow/hidpp/
may be restructured freely, but the public names defined in this file and
their signatures must not change, because the daemon imports them. Read
docs/research.md first: it contains the wire facts this package implements.

What this package must provide
-----------------------------

A `Device` wraps one HID++ connection and resolves feature indices at
runtime through the root feature (0x0000, function 0). Feature 0x1814
`changeHost` is the one Flow uses:

  - fn 0 `getHostInfo` -> host count, current zero-based channel, flags
  - fn 1 `setCurrentHost(host)` -> switch; **a success never replies** (the
    device drops off this host before it could), so this call is fire-and-
    forget and treats a read timeout as success
  - fn 2/3 `getCookies`/`setCookie` -> one persistent byte per channel; the
    daemon uses them to recognize which channel belongs to which peer

Transports:

  - `HidrawTransport` (Linux): open /dev/hidraw* with os.open, write
    reports, read replies with a timeout. Stdlib only, no third-party
    package, so it works in the sandbox and on every Linux box.
  - `HidApiTransport` (macOS/Windows): same interface over the `hid`
    package; import it lazily inside the function.

Discovery:

  - Linux: walk /sys/class/hidraw and match vendor/product/name; a receiver
    (Unifying/Bolt) exposes one connection per paired device with device
    index 1..6, while a direct USB/BT connection uses device index 0xFF.
  - macOS/Windows: enumerate with hidapi.

Wire facts (verified against the sources in docs/research.md):
  short report 0x10: 7 bytes [id, device_index, feature_index, (fn<<4)|swid, p0, p1, p2]
  long report 0x11: 20 bytes, same layout with 16 parameter bytes
  Unifying vendor interface: usage page 0xFF00 (usages 1 short, 2 long)
  Bolt vendor interface: usage page 0xFF43
  MX Master 3 speaks HID++ 4.5 with 3 host channels.

Layout: framing.py builds requests and classifies replies (pure byte logic),
transport.py holds the Transport protocol and the two concrete transports,
device.py implements Device/HostInfo, discovery.py implements
DeviceHandle, find_change_host_devices and open_device. Every module is
stdlib-only at import time and imports cleanly on Linux with no optional
package installed.
"""
from __future__ import annotations

from periflow.hidpp.device import Device, HostInfo
from periflow.hidpp.discovery import (
    DeviceHandle,
    find_change_host_devices,
    open_device,
)
from periflow.hidpp.framing import (
    CHANGE_HOST_FEATURE,
    ROOT_FEATURE,
    SW_ID,
    FeatureUnavailable,
    HidppError,
)
from periflow.hidpp.transport import HidApiTransport, HidrawTransport, Transport

__all__ = [
    "CHANGE_HOST_FEATURE",
    "Device",
    "DeviceHandle",
    "FeatureUnavailable",
    "HidApiTransport",
    "HidppError",
    "HostInfo",
    "HidrawTransport",
    "ROOT_FEATURE",
    "SW_ID",
    "Transport",
    "find_change_host_devices",
    "open_device",
]
