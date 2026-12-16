"""Shared fakes for the HID++ tests: no hardware, no root, no network.

Device-level tests drive periflow.hidpp through ScriptedTransport, which
records the exact bytes written and replays a scripted list of replies; an
exhausted list means "the device stayed silent".
"""
from __future__ import annotations


class ScriptedTransport:
    """Fake Transport: records writes, replays replies, then goes silent."""

    def __init__(self, replies=()):
        self.written: list[bytes] = []
        self.replies: list[bytes] = [bytes(r) for r in replies]
        self.reads = 0

    def write_report(self, report: bytes) -> None:
        self.written.append(bytes(report))

    def read_report(self, timeout: float) -> bytes | None:
        self.reads += 1
        return self.replies.pop(0) if self.replies else None

    def close(self) -> None:  # pragma: no cover - nothing to release
        pass


def scripted_transport(*replies: bytes) -> ScriptedTransport:
    """Convenience constructor: ScriptedTransport holding the given replies."""
    return ScriptedTransport(replies)


# Reply of a device that puts changeHost at feature index 0x0A for the root
# GetFeature request. Byte 3 echoes (fn << 4) | SW_ID = 0x04.
GET_FEATURE_REPLY = bytes.fromhex("10ff00040a0001")
# The same reply from a Bluetooth-connected device, which answers with
# device index 0 even though the request used 0xFF.
GET_FEATURE_REPLY_BT = bytes.fromhex("100000040a0001")
