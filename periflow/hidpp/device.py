"""The Device: feature resolution through the root feature, and changeHost.

Wire layouts here follow openlogi.org/hidpp/features/x1814-change-host and
/hidpp/features/x0000-root, cross-checked with mxswitch's request loop:

- getHostInfo fn0 reply: [host_count, current_host, flags]
- setCurrentHost fn1 request: [host, 0x00, 0x00]; a success never replies,
  because the device has already dropped off this host
- getCookies fn2 request: [0x00, 0x00, 0x00]; the reply carries one persistent
  cookie byte per channel, in channel order
- setCookie fn3 request: [host, cookie, 0x00]; the reply is an acknowledgement
  whose payload carries no meaning
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from periflow.hidpp.framing import (
    CHANGE_HOST_FEATURE,
    DIRECT_DEVICE_INDEX,
    FeatureUnavailable,
    HidppError,
    HIDPP10_ERROR_SUB_ID,
    LONG_REPORT_ID,
    ReplyOutcome,
    ROOT_FEATURE,
    SHORT_REPORT_ID,
    _check_u8,
    build_frame,
    classify_reply,
    error_code_name,
    error_fields,
)
from periflow.hidpp.transport import Transport

# How long to wait for a reply before giving up, in seconds. mxswitch waits
# 300-500 ms per call; wireless mice answer well inside that.
REQUEST_TIMEOUT = 0.5


@dataclass(frozen=True)
class HostInfo:
    """Reply of changeHost fn 0."""

    host_count: int  # number of host channels, typically 3
    current_host: int  # zero-based active channel
    flags: int


def _hidpp_error(reply: bytes, device_index: int) -> HidppError:
    """Turn a confirmed error report into a log-safe HidppError."""
    failed_feature, failed_fn_sw_id, code = error_fields(reply)
    hidpp10 = reply[2] == HIDPP10_ERROR_SUB_ID
    return HidppError(
        f"device {device_index:#04x}: feature {failed_feature:#04x} function "
        f"{failed_fn_sw_id >> 4} failed with error {code:#04x} "
        f"({error_code_name(code, hidpp10=hidpp10)})"
    )


class Device:
    """HID++ 4.x device bound to one transport and device index."""

    def __init__(self, transport: Transport, device_index: int) -> None:
        self.transport = transport
        self.device_index = device_index
        self._feature_indices: dict[int, int] = {}

    def _report_id(self) -> int:
        """Long reports on direct links, short ones behind a receiver.

        Measured on a Bluetooth-connected MX Master 3S: the device silently
        ignores the 7-byte short report (no error, no reply) and answers the
        20-byte long report. A direct link that sent short reports would
        fail feature resolution outright - and worse, the fire-and-forget
        setCurrentHost would "succeed" by silence while the switch never
        happened. Receivers route for several devices and accept both
        forms; short stays the default there to keep that proven path.
        """
        if self.device_index == DIRECT_DEVICE_INDEX:
            return LONG_REPORT_ID
        return SHORT_REPORT_ID

    # -- request plumbing ---------------------------------------------------

    def _request(
        self, feature_index: int, function: int, params: bytes = b""
    ) -> bytes:
        """Send one request and return the matching reply's full bytes.

        Cross-traffic is discarded until the reply arrives: a receiver shared
        with several devices delivers other devices' reports on the same
        interface. Raises HidppError on a confirmed error report and on
        silence beyond REQUEST_TIMEOUT.
        """
        frame = build_frame(
            self._report_id(), self.device_index, feature_index, function, params
        )
        self.transport.write_report(frame)
        deadline = time.monotonic() + REQUEST_TIMEOUT
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            reply = self.transport.read_report(remaining)
            if reply is None:
                # The transport saw silence for the whole window.
                break
            outcome = classify_reply(
                reply, self.device_index, feature_index, function
            )
            if outcome is ReplyOutcome.MATCH:
                return reply
            if outcome is ReplyOutcome.ERROR:
                raise _hidpp_error(reply, self.device_index)
            # IGNORE / TOO_SHORT: keep waiting for the real reply.
        raise HidppError(
            f"device {self.device_index:#04x}: no reply to feature "
            f"{feature_index:#04x} function {function} within {REQUEST_TIMEOUT:g}s"
        )

    def _wait_for_error_or_silence(self, feature_index: int, function: int) -> None:
        """Wait out the window after a fire-and-forget request.

        Returns on silence (which is success) and raises only on a confirmed
        error report. Unrelated traffic is discarded while waiting.
        """
        deadline = time.monotonic() + REQUEST_TIMEOUT
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            reply = self.transport.read_report(remaining)
            if reply is None:
                return
            outcome = classify_reply(
                reply, self.device_index, feature_index, function
            )
            if outcome is ReplyOutcome.ERROR:
                raise _hidpp_error(reply, self.device_index)
            # A normal reply or cross-traffic: only an error report fails us.

    # -- root feature -------------------------------------------------------

    def get_feature_index(self, feature_id: int) -> int:
        """Resolve a feature id (e.g. 0x1814) to this device's index for it.

        The index is the feature's position in this device's table, not the
        id, so it must be asked for at runtime through root fn 0 GetFeature
        and never hardcoded. The result is cached per feature id.

        Raises FeatureUnavailable if the device does not implement it.
        """
        if not isinstance(feature_id, int) or isinstance(feature_id, bool):
            raise ValueError(f"feature_id must be an int, got {feature_id!r}")
        if not 0 <= feature_id <= 0xFFFF:
            raise ValueError(f"feature_id must be in [0, 0xFFFF], got {feature_id!r}")
        cached = self._feature_indices.get(feature_id)
        if cached is not None:
            return cached
        # GetFeature request: the feature id, big-endian, in two bytes.
        reply = self._request(
            ROOT_FEATURE,
            0,
            bytes((feature_id >> 8, feature_id & 0xFF, 0x00)),
        )
        index = reply[4]
        if index == 0:
            raise FeatureUnavailable(
                f"device {self.device_index:#04x} does not implement "
                f"feature {feature_id:#06x}"
            )
        self._feature_indices[feature_id] = index
        return index

    # -- changeHost 0x1814 --------------------------------------------------

    def get_host_info(self) -> HostInfo:
        """changeHost fn 0: host count, current zero-based channel, flags."""
        feature_index = self.get_feature_index(CHANGE_HOST_FEATURE)
        reply = self._request(feature_index, 0)
        payload = reply[4:]
        if len(payload) < 3:
            raise HidppError(
                f"device {self.device_index:#04x}: short getHostInfo reply "
                f"({len(payload)} parameter bytes)"
            )
        return HostInfo(
            host_count=payload[0], current_host=payload[1], flags=payload[2]
        )

    def set_current_host(self, host: int) -> None:
        """changeHost fn 1: switch the device to a zero-based channel.

        Fire-and-forget: a successful switch gets no reply because the device
        has already left. Raise HidppError only on a confirmed error report.
        """
        _check_u8("host", host)  # validate before any traffic leaves
        feature_index = self.get_feature_index(CHANGE_HOST_FEATURE)
        frame = build_frame(
            self._report_id(), self.device_index, feature_index, 1, bytes([host])
        )
        self.transport.write_report(frame)
        try:
            self._wait_for_error_or_silence(feature_index, 1)
        except OSError:
            # The frame went out and then the device dropped off this host:
            # that is the switch happening. Measured on macOS (hidapi) with a
            # Bluetooth MX Master 3S, where the read raises 'read error'
            # instead of timing out. A failed write still raises above.
            return

    def get_cookies(self, host_count: int) -> list[int]:
        """changeHost fn 2: one persistent cookie byte per channel."""
        if not isinstance(host_count, int) or isinstance(host_count, bool) or host_count < 0:
            raise ValueError(f"host_count must be a non-negative int, got {host_count!r}")
        feature_index = self.get_feature_index(CHANGE_HOST_FEATURE)
        reply = self._request(feature_index, 2)
        payload = reply[4:]
        if len(payload) < host_count:
            raise HidppError(
                f"device {self.device_index:#04x}: getCookies reply carried "
                f"{len(payload)} of {host_count} cookies"
            )
        return list(payload[:host_count])

    def set_cookie(self, host: int, cookie: int) -> None:
        """changeHost fn 3: persist a cookie byte on one channel."""
        _check_u8("host", host)
        _check_u8("cookie", cookie)
        feature_index = self.get_feature_index(CHANGE_HOST_FEATURE)
        # The acknowledgement's payload carries no meaning, so it is simply
        # awaited for and discarded (openlogi.org x1814, setCookie).
        self._request(feature_index, 3, bytes([host, cookie, 0x00]))
