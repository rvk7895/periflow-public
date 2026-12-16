"""Device-level tests: feature resolution and the changeHost round trips.

Every request is checked byte-exact against what the fake transport saw;
replies are scripted, so no hardware and no root are involved. Layouts follow
openlogi.org/hidpp/features/x1814-change-host (SW_ID=4 echoed in byte 3).
"""
from __future__ import annotations

import pytest

from periflow.hidpp import Device, FeatureUnavailable, HidppError, HostInfo
from periflow.hidpp.framing import CHANGE_HOST_FEATURE

from fakes import GET_FEATURE_REPLY, GET_FEATURE_REPLY_BT, ScriptedTransport

FIDX = 0x0A  # the fake device's runtime index for changeHost

# Common requests with SW_ID=4. Direct (0xFF) links speak the 20-byte long
# report: a Bluetooth MX Master 3S measured in the field ignores the short
# one entirely, so everything a direct device sends is long.
LONG_PAD = b"\x00" * 13
GET_FEATURE_REQUEST = b"\x11\xff\x00\x04\x18\x14\x00" + LONG_PAD
GET_HOST_INFO_REQUEST = b"\x11\xff\x0a\x04\x00\x00\x00" + LONG_PAD
GET_COOKIES_REQUEST = b"\x11\xff\x0a\x24\x00\x00\x00" + LONG_PAD


def test_feature_resolution_is_byte_exact():
    transport = ScriptedTransport([GET_FEATURE_REPLY])
    device = Device(transport, 0xFF)
    assert device.get_feature_index(CHANGE_HOST_FEATURE) == FIDX
    assert transport.written == [GET_FEATURE_REQUEST]


def test_feature_resolution_is_cached_per_feature():
    transport = ScriptedTransport([GET_FEATURE_REPLY])
    device = Device(transport, 0xFF)
    assert device.get_feature_index(CHANGE_HOST_FEATURE) == FIDX
    assert device.get_feature_index(CHANGE_HOST_FEATURE) == FIDX
    # One resolution on the wire; the second call is answered from the cache.
    assert transport.written == [GET_FEATURE_REQUEST]


def test_missing_feature_raises_feature_unavailable():
    # GetFeature replies feature index 0 when the feature is absent.
    transport = ScriptedTransport([b"\x10\xff\x00\x04\x00\x00\x00"])
    device = Device(transport, 0xFF)
    with pytest.raises(FeatureUnavailable, match="0x1814"):
        device.get_feature_index(CHANGE_HOST_FEATURE)


def test_bad_feature_id_is_rejected_before_any_traffic():
    device = Device(ScriptedTransport(), 0xFF)
    with pytest.raises(ValueError):
        device.get_feature_index(0x10000)
    with pytest.raises(ValueError):
        device.get_feature_index(-1)
    assert device.transport.written == []


def test_get_host_info_round_trip():
    transport = ScriptedTransport(
        [GET_FEATURE_REPLY, b"\x10\xff\x0a\x04\x03\x01\x00"]
    )
    device = Device(transport, 0xFF)
    assert device.get_host_info() == HostInfo(host_count=3, current_host=1, flags=0)
    assert transport.written == [GET_FEATURE_REQUEST, GET_HOST_INFO_REQUEST]


def test_get_host_info_accepts_long_replies():
    transport = ScriptedTransport(
        [GET_FEATURE_REPLY, b"\x11\xff\x0a\x04\x03\x01\x02" + b"\x00" * 13]
    )
    device = Device(transport, 0xFF)
    assert device.get_host_info() == HostInfo(host_count=3, current_host=1, flags=2)


def test_get_host_info_works_over_bluetooth_zero_index():
    transport = ScriptedTransport(
        [GET_FEATURE_REPLY_BT, b"\x10\x00\x0a\x04\x03\x01\x00"]
    )
    device = Device(transport, 0xFF)
    assert device.get_host_info() == HostInfo(host_count=3, current_host=1, flags=0)


def test_get_host_info_rejects_a_short_reply():
    transport = ScriptedTransport([GET_FEATURE_REPLY, b"\x11\xff\x0a\x04\x03\x01"])
    device = Device(transport, 0xFF)
    # A truncated reply is discarded as cross-traffic, then silence fails us.
    with pytest.raises(HidppError, match="no reply"):
        device.get_host_info()


def test_get_cookies_round_trip():
    transport = ScriptedTransport(
        [GET_FEATURE_REPLY, b"\x10\xff\x0a\x24\x11\x22\x33"]
    )
    device = Device(transport, 0xFF)
    assert device.get_cookies(3) == [0x11, 0x22, 0x33]
    assert transport.written == [GET_FEATURE_REQUEST, GET_COOKIES_REQUEST]


def test_get_cookies_rejects_a_short_reply():
    # Four channels requested, but the reply carries only three cookie bytes.
    transport = ScriptedTransport(
        [GET_FEATURE_REPLY, b"\x10\xff\x0a\x24\x11\x22\x33"]
    )
    device = Device(transport, 0xFF)
    with pytest.raises(HidppError, match="carried 3 of 4"):
        device.get_cookies(4)


def test_get_cookies_validates_host_count():
    device = Device(ScriptedTransport(), 0xFF)
    with pytest.raises(ValueError):
        device.get_cookies(-1)
    transport = ScriptedTransport(
        [GET_FEATURE_REPLY, b"\x10\xff\x0a\x24\x11\x22\x33"]
    )
    assert Device(transport, 0xFF).get_cookies(0) == []


def test_set_cookie_round_trip():
    transport = ScriptedTransport(
        [GET_FEATURE_REPLY, b"\x10\xff\x0a\x34\x00\x00\x00"]
    )
    device = Device(transport, 0xFF)
    device.set_cookie(1, 0x55)
    # fn 3 request: [host, cookie, padding]; the ack is awaited and discarded.
    assert transport.written == [GET_FEATURE_REQUEST, b"\x11\xff\x0a\x34\x01\x55\x00" + LONG_PAD]


def test_set_cookie_validates_arguments_before_traffic():
    device = Device(ScriptedTransport(), 0xFF)
    with pytest.raises(ValueError):
        device.set_cookie(-1, 0x00)
    with pytest.raises(ValueError):
        device.set_cookie(0, 0x100)
    assert device.transport.written == []


def test_set_current_host_is_silent_success():
    """A successful switch never replies; silence must not raise."""
    transport = ScriptedTransport([GET_FEATURE_REPLY])
    device = Device(transport, 0xFF)
    device.set_current_host(1)
    assert transport.written == [GET_FEATURE_REQUEST, b"\x11\xff\x0a\x14\x01\x00\x00" + LONG_PAD]


class VanishingAfterWriteTransport(ScriptedTransport):
    """The device drops off this host once the switch frame is written.

    Measured on macOS (hidapi) with a Bluetooth MX Master 3S: after a good
    setCurrentHost the mouse leaves this host's link and the next read raises
    OSError('read error') instead of timing out quietly.
    """

    def read_report(self, timeout: float) -> bytes | None:
        if len(self.written) >= 2:  # the switch frame is out
            self.reads += 1
            raise OSError("read error")
        return super().read_report(timeout)


def test_set_current_host_counts_the_device_vanishing_as_success():
    transport = VanishingAfterWriteTransport([GET_FEATURE_REPLY])
    device = Device(transport, 0xFF)
    device.set_current_host(1)  # must not raise
    assert transport.written[-1] == b"\x11\xff\x0a\x14\x01\x00\x00" + LONG_PAD


def test_set_current_host_ignores_cross_traffic_then_succeeds():
    transport = ScriptedTransport(
        [
            GET_FEATURE_REPLY,
            b"\x11\xff\x05\x04\x00\x00\x00" + b"\x00" * 13,  # another feature
            b"\x11\x01\x0a\x04\x03\x01\x00" + b"\x00" * 13,  # another device
            b"\x11\xff\xff\x0a\x24\x01" + b"\x00" * 14,  # error, other software id
            b"\x11\xff\xff\x05\x14\x01" + b"\x00" * 14,  # error, another feature
        ]
    )
    device = Device(transport, 0xFF)
    device.set_current_host(1)  # five replies ignored, then silence
    assert transport.reads == 6  # five cross-traffic reads plus the silent one


def test_set_current_host_raises_on_confirmed_error_report():
    transport = ScriptedTransport(
        [
            GET_FEATURE_REPLY,
            # [report, dev, 0xFF, failed feature, failed fn/swid, code 3]
            b"\x11\xff\xff\x0a\x14\x03" + b"\x00" * 14,
        ]
    )
    device = Device(transport, 0xFF)
    with pytest.raises(HidppError, match="argument out of range"):
        device.set_current_host(1)


def test_set_current_host_validates_host_before_traffic():
    device = Device(ScriptedTransport(), 0xFF)
    with pytest.raises(ValueError):
        device.set_current_host(-1)
    with pytest.raises(ValueError):
        device.set_current_host(0x100)
    assert device.transport.written == []


def test_request_reply_times_out():
    transport = ScriptedTransport([GET_FEATURE_REPLY])  # nothing after resolution
    device = Device(transport, 0xFF)
    with pytest.raises(HidppError, match="no reply"):
        device.get_host_info()


def test_requests_discard_cross_traffic_until_the_reply():
    transport = ScriptedTransport(
        [
            GET_FEATURE_REPLY,
            b"\x11\xff\x05\x04\x00\x00\x00" + b"\x00" * 13,  # another feature
            b"\x11\x01\x0a\x04\x03\x01\x00" + b"\x00" * 13,  # another device
            b"\x11\xff\x0a\x04\x03\x01\x00" + b"\x00" * 13,  # the real reply (long)
        ]
    )
    device = Device(transport, 0xFF)
    assert device.get_host_info() == HostInfo(host_count=3, current_host=1, flags=0)
    assert transport.reads == 4  # resolution, two ignored, then the real reply


def test_receiver_slot_device_uses_its_slot_index():
    transport = ScriptedTransport([bytes.fromhex("100200040a0001")])
    device = Device(transport, 2)  # paired behind a Unifying receiver, slot 2
    device.set_current_host(0)
    # Receiver slots keep the 7-byte short report: the receiver routes it.
    assert transport.written == [
        b"\x10\x02\x00\x04\x18\x14\x00",
        b"\x10\x02\x0a\x14\x00\x00\x00",
    ]


class BluetoothMouseTransport:
    """Answers only long reports, exactly like the real field device.

    A Bluetooth MX Master 3S ignores the 7-byte short report completely:
    no error, no reply. Requests sent short just vanish, which made feature
    resolution time out and a blind setCurrentHost "succeed" by silence.
    """

    def __init__(self, feature_index: int) -> None:
        self.feature_index = feature_index
        self.written: list[bytes] = []
        self.short_writes_ignored = 0

    def write_report(self, report: bytes) -> None:
        self.written.append(bytes(report))
        if report[0] != 0x11 or len(report) != 20:
            self.short_writes_ignored += 1

    def read_report(self, timeout: float) -> bytes | None:
        last = self.written[-1] if self.written else b""
        if len(last) != 20 or last[0] != 0x11:
            return None  # the device never saw a request it answers
        feature_index, fn = last[2], last[3] >> 4
        if feature_index == 0x00:  # root GetFeature
            requested = int.from_bytes(last[4:6], "big")
            found = self.feature_index if requested == 0x1814 else 0x00
            return bytes([0x11, 0xFF, 0x00, last[3], found, 0x00, 0x01]) + LONG_PAD
        if feature_index == self.feature_index and fn == 0:  # getHostInfo
            return bytes([0x11, 0xFF, self.feature_index, last[3], 3, 1, 0]) + LONG_PAD
        return None  # fn 1 is fire-and-forget: silence is success

    def close(self) -> None:  # pragma: no cover - nothing to release
        pass


def test_direct_device_speaks_long_reports_like_the_real_bluetooth_mouse():
    """Field regression: 0xFF links must send long frames end to end."""
    mouse = BluetoothMouseTransport(feature_index=FIDX)
    device = Device(mouse, 0xFF)
    assert device.get_host_info() == HostInfo(host_count=3, current_host=1, flags=0)
    assert all(frame[0] == 0x11 and len(frame) == 20 for frame in mouse.written)

    device.set_current_host(0)
    assert mouse.short_writes_ignored == 0
    assert mouse.written[-1] == b"\x11\xff\x0a\x14\x00\x00\x00" + LONG_PAD
