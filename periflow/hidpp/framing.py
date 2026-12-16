"""HID++ wire framing: report building, reply classification, error decoding.

Everything here is pure byte logic, so it runs (and is tested) without any
hardware. The layouts implemented are the ones marked verified in
docs/research.md, pinned against two of its sources:

- the openlogi.org HID++ reference (/hidpp for reports and errors,
  /hidpp/features/x0000-root for feature resolution,
  /hidpp/features/x1814-change-host for the changeHost functions);
- mxswitch (github.com/marcocosta97/mxswitch, build_frame/classify_reply and
  tests/fixtures/frames.json) for the reply-matching rules reproduced here,
  including the Bluetooth device-index-zero quirk.

Report layout, short 7 bytes / long 20 bytes:

    byte 0    report id      0x10 short, 0x11 long
    byte 1    device index   0xFF direct (Bluetooth/USB), 1..6 behind a receiver
    byte 2    feature index  position in THIS device's feature table
    byte 3    (function << 4) | software id
    byte 4+   parameters, zero-padded to the report length

The feature index is NOT the feature id: resolve feature ids at runtime
through the root feature (0x0000, function 0) via ``Device.get_feature_index``.
"""
from __future__ import annotations

import enum

SHORT_REPORT_ID = 0x10
LONG_REPORT_ID = 0x11
FRAME_LENGTHS = {SHORT_REPORT_ID: 7, LONG_REPORT_ID: 20}

ROOT_FEATURE = 0x0000
CHANGE_HOST_FEATURE = 0x1814
SW_ID = 4  # arbitrary non-zero software id

DIRECT_DEVICE_INDEX = 0xFF  # Bluetooth or USB-cable connected device
RECEIVER_SLOT_COUNT = 6  # devices paired behind a Unifying/Bolt receiver

# An error report carries 0xFF in the feature-index byte (HID++ 2.0); HID++ 1.0
# uses sub-id 0x8F. Both repeat the failed request's identifying bytes and end
# with an error code (openlogi.org /hidpp, "Errors").
ERROR_FEATURE_INDEX = 0xFF
HIDPP10_ERROR_SUB_ID = 0x8F


class HidppError(Exception):
    """A HID++ request failed; the message is safe to show in logs."""


class FeatureUnavailable(HidppError):
    """The device does not implement the requested feature."""


class ReplyOutcome(enum.Enum):
    """What one input report means for a pending request."""

    MATCH = "match"  # the reply the request was waiting for
    ERROR = "error"  # an error report confirming the request failed
    IGNORE = "ignore"  # unrelated traffic (another feature, device, software id)
    TOO_SHORT = "too_short"  # malformed; not a usable report


def _check_u8(name: str, value: int, minimum: int = 0) -> int:
    """Accept an int in [minimum, 0xFF] or raise ValueError (programmer error)."""
    if not isinstance(value, int) or isinstance(value, bool) or not minimum <= value <= 0xFF:
        raise ValueError(f"{name} must be an int in [{minimum}, 255], got {value!r}")
    return value


def build_frame(
    report_id: int,
    device_index: int,
    feature_index: int,
    function: int,
    params: bytes | bytearray = b"",
    *,
    sw_id: int = SW_ID,
) -> bytes:
    """Encode one HID++ request, zero-padded to the report's fixed length.

    Software id must be 1..15: a device sends 0 in its own notifications, so
    0 cannot be used to match a reply to a request (openlogi.org /hidpp,
    "Software ID").
    """
    if report_id not in FRAME_LENGTHS:
        raise ValueError(f"unknown report id {report_id:#04x}")
    _check_u8("device_index", device_index)
    _check_u8("feature_index", feature_index)
    if not 0 <= function <= 0x0F:
        raise ValueError(f"function must be an int in [0, 15], got {function!r}")
    _check_u8("sw_id", sw_id, minimum=1)
    params = bytes(params)
    max_params = FRAME_LENGTHS[report_id] - 4
    if len(params) > max_params:
        raise ValueError(
            f"{len(params)} parameter bytes do not fit report {report_id:#04x} "
            f"(max {max_params})"
        )
    header = bytes((report_id, device_index, feature_index, (function << 4) | sw_id))
    return (header + params).ljust(FRAME_LENGTHS[report_id], b"\x00")


def _same_device(reply_index: int, request_index: int) -> bool:
    # Bluetooth-connected devices answer with device index 0 even though the
    # request used 0xFF (mxswitch frames.json: "Bluetooth zero device index").
    return reply_index == request_index or (
        request_index == DIRECT_DEVICE_INDEX and reply_index == 0
    )


def classify_reply(
    reply: bytes,
    device_index: int,
    feature_index: int,
    function: int,
    *,
    sw_id: int = SW_ID,
) -> ReplyOutcome:
    """Classify one input report against a pending request.

    A reply echoes bytes 1..3 of its request (device index, feature index,
    function and software id byte). Error reports carry 0xFF (or sub-id 0x8F)
    in byte 2 and repeat the failed request's feature index and function/
    software-id byte in bytes 3..4. Anything else is cross-traffic to discard:
    a receiver shared with several devices delivers it out of order.
    """
    if len(reply) < 5:
        return ReplyOutcome.TOO_SHORT
    if reply[0] not in FRAME_LENGTHS:
        return ReplyOutcome.IGNORE
    if len(reply) < FRAME_LENGTHS[reply[0]]:
        return ReplyOutcome.TOO_SHORT
    if not _same_device(reply[1], device_index):
        return ReplyOutcome.IGNORE
    fn_sw_id = (function << 4) | sw_id
    if reply[2] in (ERROR_FEATURE_INDEX, HIDPP10_ERROR_SUB_ID):
        if len(reply) < 6:
            return ReplyOutcome.TOO_SHORT
        if reply[3] == feature_index and reply[4] == fn_sw_id:
            return ReplyOutcome.ERROR
        return ReplyOutcome.IGNORE  # error for someone else's request
    if reply[2] != feature_index:
        return ReplyOutcome.IGNORE  # unsolicited notification, another feature
    if reply[3] != fn_sw_id:
        return ReplyOutcome.IGNORE  # another function or another software id
    return ReplyOutcome.MATCH


def error_fields(report: bytes) -> tuple[int, int, int]:
    """Split an error report: (failed feature index, function/software-id byte, code).

    For a HID++ 1.0 error report (sub-id 0x8F) the "feature index" is the
    failed request's sub-id and the second field is its register address.
    """
    return report[3], report[4], report[5]


# Error-code tables from openlogi.org /hidpp ("Errors"). The 1.0 table only
# applies to register-access requests, but a receiver may send one in reply to
# traffic it cannot route, so both are decoded for logs.
HIDPP20_ERROR_NAMES = {
    0x00: "no error",
    0x01: "unknown error",
    0x02: "invalid argument",
    0x03: "argument out of range",
    0x04: "hardware error",
    0x05: "Logitech-internal error",
    0x06: "invalid feature index",
    0x07: "invalid function id",
    0x08: "device busy",
    0x09: "unsupported",
}

HIDPP10_ERROR_NAMES = {
    0x00: "success",
    0x01: "invalid sub-id",
    0x02: "invalid address",
    0x03: "invalid value",
    0x04: "connect fail",
    0x05: "too many devices",
    0x06: "already exists",
    0x07: "busy",
    0x08: "unknown device",
    0x09: "resource error",
    0x0A: "request unavailable",
    0x0B: "invalid parameter value",
    0x0C: "wrong PIN code",
}


def error_code_name(code: int, *, hidpp10: bool = False) -> str:
    """Human-readable name for an error code, or a fallback for unknown ones."""
    names = HIDPP10_ERROR_NAMES if hidpp10 else HIDPP20_ERROR_NAMES
    return names.get(code, "unknown error code")
