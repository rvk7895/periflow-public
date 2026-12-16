"""Tests for periflow.messages: framing, round-trips, and error handling."""
from __future__ import annotations

import hashlib
import json

import pytest

from periflow import messages as m


def test_auth_proof_is_directional_and_token_bound():
    a, b = m.new_nonce(), m.new_nonce()
    assert len(a) == 64 and a != b
    assert m.auth_proof("secret", a, b) != m.auth_proof("secret", b, a)
    assert m.auth_proof("secret", a, b) != m.auth_proof("other", a, b)
    assert "secret" not in m.auth_proof("secret", a, b)


def test_ping_round_trip():
    line = m.encode(m.Ping())
    assert line.endswith(b"\n")
    assert isinstance(m.decode(line.strip()), m.Ping)


def test_hello_round_trip():
    msg = m.Hello(name="desktop", width=2560, height=1440, nonce=m.new_nonce())
    back = m.decode(m.encode(msg).strip())
    assert back == msg


def test_switch_round_trip():
    msg = m.Switch(from_edge="right", x=2559, y=700, mouse_channel=1)
    back = m.decode(m.encode(msg).strip())
    assert back == msg
    assert back.from_edge == "right"


def test_kb_event_round_trip():
    msg = m.KbEvent(t=m.EV_KEY, c=30, v=1)
    back = m.decode(m.encode(msg).strip())
    assert back == msg


def test_admin_round_trip():
    msg = m.Admin(action="switch", arg="macbook")
    back = m.decode(m.encode(msg).strip())
    assert back == msg
    assert back.action == "switch"
    assert m.decode(m.encode(m.AdminOk(text="ok")).strip()) == m.AdminOk(text="ok")


def test_kb_start_caps_survive_json_lists():
    msg = m.KbStart(device_name="MonsGeek M1W", caps=((m.EV_KEY, 30), (m.EV_KEY, 42)))
    back = m.decode(m.encode(msg).strip())
    assert back.caps == ((m.EV_KEY, 30), (m.EV_KEY, 42))
    assert isinstance(back.caps[0], tuple)


def test_wire_type_names_are_snake_case():
    assert b'"type":"switch_ack"' in m.encode(m.SwitchAck())
    assert b'"type":"kb_stop"' in m.encode(m.KbStop())
    assert b'"type":"hello_ok"' in m.encode(m.HelloOk(name="x", proof="0" * 64))


def test_decode_rejects_unknown_type():
    with pytest.raises(m.ProtocolError, match="unknown message type"):
        m.decode(b'{"type":"teleport"}')


def test_decode_rejects_missing_field():
    with pytest.raises(m.ProtocolError, match="missing"):
        m.decode(b'{"type":"switch"}')


def test_decode_rejects_bad_json():
    with pytest.raises(m.ProtocolError, match="invalid JSON"):
        m.decode(b"{not json")


def test_decode_rejects_non_object_json():
    with pytest.raises(m.ProtocolError, match="JSON object"):
        m.decode(b'["not", "an", "object"]')


def test_decode_rejects_embedded_newline():
    with pytest.raises(m.ProtocolError, match="newline"):
        m.decode(b'{"type":"ping"}\n')


def test_encode_rejects_foreign_objects():
    with pytest.raises(m.ProtocolError, match="cannot encode"):
        m.encode({"type": "ping"})


def test_max_line_enforced():
    msg = m.KbStart(device_name="x" * (m.MAX_LINE + 10), caps=())
    with pytest.raises(m.ProtocolError, match="MAX_LINE"):
        m.encode(msg)


def test_encode_produces_single_compact_line():
    encoded = m.encode(m.Switch(from_edge="left", x=0, y=10, mouse_channel=2))
    assert encoded.count(b"\n") == 1
    payload = json.loads(encoded.decode("utf-8"))
    assert payload == {
        "type": "switch",
        "from_edge": "left",
        "x": 0,
        "y": 10,
        "mouse_channel": 2,
    }


@pytest.mark.parametrize(
    "line",
    [
        b'{"type": []}',                      # unhashable type
        b'{"type": 7}',                       # non-string type
        b"[" * 30000,                         # RecursionError in json
        b'{"type": "ping", "x": ' + b"9" * 5000 + b"}",  # int digit limit
    ],
)
def test_hostile_lines_raise_protocol_error_only(line):
    with pytest.raises(m.ProtocolError):
        m.decode(line)
