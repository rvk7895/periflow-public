"""Byte-exact framing tests for periflow.hidpp.framing.

Expected bytes follow docs/research.md and the two sources it cites: the
openlogi.org HID++ reference and mxswitch's tests/fixtures/frames.json (the
match/error/ignore rules below are that file's cases, with our SW_ID=4).
"""
from __future__ import annotations

import pytest

from periflow.hidpp import framing
from periflow.hidpp.framing import (
    CHANGE_HOST_FEATURE,
    ReplyOutcome,
    build_frame,
    classify_reply,
    error_code_name,
    error_fields,
)

# A changeHost feature resolved to index 0x0A on a directly connected device.
DEV = 0xFF
FIDX = 0x0A


def test_change_host_requests_are_byte_exact():
    """Every documented function encodes to the exact 7-byte short report."""
    # root fn 0 GetFeature(0x1814): params are the feature id, big-endian.
    assert (
        build_frame(framing.SHORT_REPORT_ID, DEV, framing.ROOT_FEATURE, 0, bytes((0x18, 0x14, 0)))
        == b"\x10\xff\x00\x04\x18\x14\x00"
    )
    # changeHost fn 0 getHostInfo: no parameters.
    assert build_frame(framing.SHORT_REPORT_ID, DEV, FIDX, 0) == b"\x10\xff\x0a\x04\x00\x00\x00"
    # fn 1 setCurrentHost(1): [host, padding, padding].
    assert build_frame(framing.SHORT_REPORT_ID, DEV, FIDX, 1, bytes((1,))) == b"\x10\xff\x0a\x14\x01\x00\x00"
    # fn 2 getCookies: no parameters; host_count bounds the reply, not the request.
    assert build_frame(framing.SHORT_REPORT_ID, DEV, FIDX, 2) == b"\x10\xff\x0a\x24\x00\x00\x00"
    # fn 3 setCookie(1, 0x55): [host, cookie, padding].
    assert build_frame(framing.SHORT_REPORT_ID, DEV, FIDX, 3, bytes((1, 0x55))) == b"\x10\xff\x0a\x34\x01\x55\x00"


def test_long_report_is_20_bytes_and_zero_padded():
    frame = build_frame(framing.LONG_REPORT_ID, DEV, framing.ROOT_FEATURE, 0, bytes((0x18, 0x14, 0)))
    assert frame == b"\x11\xff\x00\x04\x18\x14\x00" + b"\x00" * 13
    assert len(frame) == framing.FRAME_LENGTHS[framing.LONG_REPORT_ID] == 20


def test_receiver_slot_request_uses_device_index():
    """Behind a receiver the same requests carry the paired slot's index."""
    frame = build_frame(framing.SHORT_REPORT_ID, 2, FIDX, 1, bytes((1,)))
    assert frame == b"\x10\x02\x0a\x14\x01\x00\x00"


def test_build_frame_rejects_programmer_errors():
    with pytest.raises(ValueError, match="report id"):
        build_frame(0x21, DEV, FIDX, 0)
    with pytest.raises(ValueError, match="parameter bytes"):
        build_frame(framing.SHORT_REPORT_ID, DEV, FIDX, 0, b"\x01\x02\x03\x04")
    with pytest.raises(ValueError, match="sw_id"):
        build_frame(framing.SHORT_REPORT_ID, DEV, FIDX, 0, sw_id=0)
    with pytest.raises(ValueError, match="function"):
        build_frame(framing.SHORT_REPORT_ID, DEV, FIDX, 0x10)
    with pytest.raises(ValueError, match="device_index"):
        build_frame(framing.SHORT_REPORT_ID, 0x100, FIDX, 0)


def test_matching_reply_is_recognized():
    assert classify_reply(b"\x10\xff\x0a\x04\x03\x01\x00", DEV, FIDX, 0) is ReplyOutcome.MATCH
    long_reply = b"\x11\xff\x0a\x04\x03\x01\x00" + b"\x00" * 13
    assert classify_reply(long_reply, DEV, FIDX, 0) is ReplyOutcome.MATCH


def test_bluetooth_zero_device_index_matches_direct_requests():
    """A Bluetooth device answers with device index 0 for a 0xFF request."""
    assert classify_reply(b"\x10\x00\x0a\x04\x03\x01\x00", DEV, FIDX, 0) is ReplyOutcome.MATCH


def test_unrelated_traffic_is_ignored():
    reply = b"\x10\xff\x0a\x04\x03\x01\x00"
    cases = {
        "another device index": b"\x10\x01\x0a\x04\x03\x01\x00",
        "another feature": b"\x10\xff\x05\x04\x00\x00\x00",
        "another software id": b"\x10\xff\x0a\x14\x03\x01\x00",
        "another function": b"\x10\xff\x0a\x34\x03\x01\x00",
        "unknown report id": b"\x21\xff\x0a\x04\x03\x01\x00",
    }
    for label, frame in cases.items():
        assert classify_reply(frame, DEV, FIDX, 0) is ReplyOutcome.IGNORE, label


def test_malformed_replies_are_too_short():
    cases = {
        "empty": b"",
        "shorter than a header": b"\x11\xff\x0a",
        "truncated short report": b"\x10\xff\x0a\x04\x03",
        "truncated long report": b"\x11\xff\x0a\x04\x03\x01\x00",
        "truncated error report": b"\x11\xff\xff\x0a\x04",
    }
    for label, frame in cases.items():
        assert classify_reply(frame, DEV, FIDX, 0) is ReplyOutcome.TOO_SHORT, label


def test_error_reply_confirms_the_failed_request():
    # [report, dev, 0xFF, failed feature index, failed fn/swid, error code]
    error = b"\x11\xff\xff\x0a\x14\x03" + b"\x00" * 14
    assert classify_reply(error, DEV, FIDX, 1) is ReplyOutcome.ERROR
    assert error_fields(error) == (FIDX, 0x14, 0x03)


def test_error_reply_for_other_traffic_is_ignored():
    cases = {
        "error for another software id": b"\x11\xff\xff\x0a\x1b\x01" + b"\x00" * 14,
        "error for another feature": b"\x11\xff\xff\x05\x04\x01" + b"\x00" * 14,
    }
    for label, frame in cases.items():
        assert classify_reply(frame, DEV, FIDX, 0) is ReplyOutcome.IGNORE, label


def test_hidpp10_error_sub_id_is_also_an_error_reply():
    """Register-access error replies share the 0xFF layout on the wire."""
    reply = b"\x10\xff\x8f\x0a\x04\x01\x00"
    assert classify_reply(reply, DEV, FIDX, 0) is ReplyOutcome.ERROR
    assert error_fields(reply) == (FIDX, 0x04, 0x01)
    assert error_code_name(0x01, hidpp10=True) == "invalid sub-id"


def test_error_code_names():
    assert error_code_name(0x00) == "no error"
    assert error_code_name(0x02) == "invalid argument"
    assert error_code_name(0x03) == "argument out of range"
    assert error_code_name(0x08) == "device busy"
    assert error_code_name(0x99) == "unknown error code"


def test_contract_constants():
    assert framing.SW_ID == 4
    assert framing.ROOT_FEATURE == 0x0000
    assert framing.CHANGE_HOST_FEATURE == CHANGE_HOST_FEATURE == 0x1814
    assert framing.DIRECT_DEVICE_INDEX == 0xFF
    assert framing.RECEIVER_SLOT_COUNT == 6
    assert framing.FRAME_LENGTHS == {0x10: 7, 0x11: 20}
