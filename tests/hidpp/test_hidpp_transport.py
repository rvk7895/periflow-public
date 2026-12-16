"""Transport tests, all through fakes or plain files: no hardware, no root.

- HidrawTransport is exercised against a regular file, which is enough to
  drive the real os.open/select/os.read/os.write code paths: the transport
  reads exactly one "report" per read, and the file plays the device's side.
- HidApiTransport is exercised against a fake `hid` module injected into
  sys.modules, proving the import stays lazy and the bytes pass through
  unchanged.
"""
from __future__ import annotations

import sys
import types

import pytest

from periflow.hidpp import HidppError
from periflow.hidpp.transport import HidApiTransport, HidrawTransport

REQUEST = b"\x10\xff\x00\x04\x18\x14\x00"  # a GetFeature request


class FakeHidDevice:
    """What the `hid` package would give us, as far as the transport cares."""

    def __init__(self):
        self.opened_paths: list[bytes] = []
        self.nonblocking = None
        self.written: list[bytes] = []
        self.replies: list[bytes] = []
        self.closed = False

    def open_path(self, path: bytes) -> None:
        self.opened_paths.append(bytes(path))

    def set_nonblocking(self, mode: int) -> None:
        self.nonblocking = mode

    def write(self, data: bytes) -> int:
        self.written.append(bytes(data))
        return len(data)

    def read(self, max_length: int, timeout_ms: int) -> list[int]:
        if self.replies:
            return list(self.replies.pop(0))
        return []

    def close(self) -> None:
        self.closed = True


# -- HidrawTransport ------------------------------------------------------------


def test_hidraw_writes_and_reads_one_report(tmp_path):
    node = tmp_path / "hidraw0"
    node.write_bytes(b"\x00" * len(REQUEST))  # landing zone for the request
    reply = b"\x10\xff\x00\x04\x0a\x00\x01"

    transport = HidrawTransport(str(node))
    try:
        transport.write_report(REQUEST)
        assert node.read_bytes()[: len(REQUEST)] == REQUEST

        # The device answers after our request lands.
        with open(node, "r+b") as device_side:
            device_side.seek(len(REQUEST))
            device_side.write(reply)

        assert transport.read_report(0.5) == reply
        # Nothing more within the window: read_report reports silence.
        assert transport.read_report(0.01) is None
    finally:
        transport.close()
    assert transport._fd is None


def test_hidraw_close_is_idempotent_and_disables_the_transport(tmp_path):
    node = tmp_path / "hidraw0"
    node.write_bytes(b"")
    transport = HidrawTransport(str(node))
    transport.close()
    transport.close()  # must not raise on a second close
    assert transport.read_report(0.01) is None
    with pytest.raises(HidppError, match="closed"):
        transport.write_report(REQUEST)


def test_hidraw_open_failure_propagates_as_os_error(tmp_path):
    with pytest.raises(OSError):
        HidrawTransport(str(tmp_path / "missing"))


# -- HidApiTransport --------------------------------------------------------------


def test_hidapi_round_trip_with_a_fake_hid_module(monkeypatch):
    fake_device = FakeHidDevice()
    fake_device.replies = [b"\x10\xff\x00\x04\x0a\x00\x01"]
    fake_hid = types.SimpleNamespace(device=lambda: fake_device)
    monkeypatch.setitem(sys.modules, "hid", fake_hid)

    transport = HidApiTransport("3:4:5")
    assert fake_device.opened_paths == [b"3:4:5"]
    assert fake_device.nonblocking == 0

    transport.write_report(REQUEST)
    assert fake_device.written == [REQUEST]

    assert transport.read_report(0.5) == b"\x10\xff\x00\x04\x0a\x00\x01"
    assert transport.read_report(0.5) is None  # exhausted -> silence

    transport.close()
    assert fake_device.closed


def test_hidapi_path_bytes_round_trip_through_str(monkeypatch):
    """Non-UTF-8 hidapi paths survive the str round trip without loss."""
    fake_device = FakeHidDevice()
    monkeypatch.setitem(
        sys.modules, "hid", types.SimpleNamespace(device=lambda: fake_device)
    )
    raw_path = b"caf\xe9:1"  # latin-1 bytes, invalid UTF-8
    hint = raw_path.decode("utf-8", "surrogateescape")

    transport = HidApiTransport(hint)
    assert fake_device.opened_paths == [raw_path]
    assert transport.path == hint


def test_hidapi_missing_package_raises_hidpp_error(monkeypatch):
    # None in sys.modules makes `import hid` fail deterministically.
    monkeypatch.setitem(sys.modules, "hid", None)
    with pytest.raises(HidppError, match="pip install"):
        HidApiTransport("3:4:5")


# -- macOS: never seize the mouse ----------------------------------------------


def test_darwin_open_is_made_shared_after_hid_init():
    """hidapi seizes devices on macOS by default; a seized mouse is dead there."""
    from periflow.hidpp.transport import open_shared_on_darwin

    calls = []

    class FakeLib:
        def hid_init(self):
            calls.append("init")

        def hid_darwin_set_open_exclusive(self, value):
            calls.append(("exclusive", value))

    open_shared_on_darwin(FakeLib())
    assert calls == ["init", ("exclusive", 0)]


def test_hidapi_write_failure_raises_instead_of_passing_silently(monkeypatch):
    # cython-hidapi returns -1 rather than raising; a swallowed failure made
    # set_current_host report a switch that never happened.
    fake_device = FakeHidDevice()
    fake_device.write = lambda data: -1
    fake_device.error = lambda: "device gone"
    monkeypatch.setitem(sys.modules, "hid", types.SimpleNamespace(device=lambda: fake_device))
    transport = HidApiTransport("3:4:5")
    with pytest.raises(OSError, match="device gone"):
        transport.write_report(REQUEST)
