"""Wire protocol between periflow daemons, version 2.

Framing: one JSON object per line, UTF-8, terminated with "\\n". A line longer
than MAX_LINE is a protocol error and closes the connection.

Key events use Linux evdev codes (type/code/value) on every platform; macOS
and Windows map them locally (see periflow/input/keymaps.py and
docs/architecture.md, "Key codes on the wire").

Auth (v2, challenge-response): Hello carries a fresh random nonce. Each side
then sends HelloOk with proof = HMAC-SHA256(token, label | own nonce | peer
nonce), so the token never crosses the wire, not even as a hash. A peer whose
proof does not verify is dropped before any other message is processed.
Version 1 sent sha256(token) in Hello, which anyone could read and replay.

Control channel: the CLI talks to the local daemon with Admin/AdminOk over a
separate ephemeral loopback listener (see periflow/daemon.py).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass

VERSION = 1
MAX_LINE = 65536

EV_KEY = 0x01
EV_REL = 0x02
EV_SYN = 0x00
EV_MSC = 0x04


class ProtocolError(Exception):
    """A malformed line, an unknown message type, or an auth failure."""


@dataclass(frozen=True)
class Hello:
    """First line on a new connection; both sides send one."""

    name: str
    width: int
    height: int
    nonce: str  # 64 hex chars, fresh per connection


@dataclass(frozen=True)
class HelloOk:
    """Second handshake line: proves knowledge of the token for this wire."""

    name: str
    proof: str  # 64 hex chars, see periflow/net/handshake.py


@dataclass(frozen=True)
class Ping:
    pass


@dataclass(frozen=True)
class Pong:
    pass


@dataclass(frozen=True)
class Switch:
    """I am sending the devices to you.

    from_edge: the edge the pointer left MY screen through; you receive the
    pointer through the mirrored edge. x, y: where the pointer crossed.
    mouse_channel: 1-based Easy-Switch channel the mouse will use on you.
    The receiver warps its cursor to (x, y) scaled onto its own screen,
    arms its KeySink, then replies SwitchAck. The sender only releases the
    mouse after the ack.
    """

    from_edge: str
    x: int
    y: int
    mouse_channel: int


@dataclass(frozen=True)
class SwitchAck:
    pass


@dataclass(frozen=True)
class KbStart:
    """Keyboard relay session is starting. caps = evdev (type, code) pairs the
    source device can emit; the sink must be able to inject all of them."""

    device_name: str
    caps: tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class KbEvent:
    """One evdev event (type, code, value) from the grabbed keyboard."""

    t: int
    c: int
    v: int


@dataclass(frozen=True)
class KbStop:
    """Relay session over; the sink must release every held key."""


@dataclass(frozen=True)
class Bye:
    """Clean shutdown."""


@dataclass(frozen=True)
class Admin:
    """Control-channel request from the CLI: an action name and its argument.

    The daemon listens for these on a separate ephemeral loopback port whose
    number it writes to $XDG_STATE_HOME/periflow/periflowd.json; the same
    token authenticates it. Actions: "status", "switch" (arg = peer name).
    """

    action: str
    arg: str


@dataclass(frozen=True)
class AdminOk:
    """Control-channel reply."""

    text: str


# Message name -> dataclass, used by encode/decode.
_TYPES = {
    "hello": Hello,
    "hello_ok": HelloOk,
    "ping": Ping,
    "pong": Pong,
    "switch": Switch,
    "switch_ack": SwitchAck,
    "kb_start": KbStart,
    "kb_event": KbEvent,
    "kb_stop": KbStop,
    "bye": Bye,
    "admin": Admin,
    "admin_ok": AdminOk,
}

_FIELDS = {
    Hello: ("name", "width", "height", "nonce"),
    HelloOk: ("name", "proof"),
    Ping: (),
    Pong: (),
    Switch: ("from_edge", "x", "y", "mouse_channel"),
    SwitchAck: (),
    KbStart: ("device_name", "caps"),
    KbEvent: ("t", "c", "v"),
    KbStop: (),
    Bye: (),
    Admin: ("action", "arg"),
    AdminOk: ("text",),
}


def new_nonce() -> str:
    """A fresh 256-bit handshake nonce, hex."""
    return secrets.token_hex(32)


def auth_proof(token: str, sender_nonce: str, receiver_nonce: str) -> str:
    """HMAC proof one side sends in HelloOk.

    The sender's own nonce comes first, so a proof can never be reflected
    back as the other direction's proof (the nonces also must differ).
    """
    msg = f"periflow-auth-v2|{sender_nonce}|{receiver_nonce}".encode("ascii")
    return hmac.new(token.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def encode(msg: object) -> bytes:
    """Serialize a message into one framed line, newline included."""
    cls = type(msg)
    if cls not in _TYPE_NAMES:
        raise ProtocolError(f"cannot encode {cls.__name__}")
    payload: dict = {"type": _TYPE_NAMES[cls]}
    for field_name in _FIELDS[cls]:
        payload[field_name] = getattr(msg, field_name)
    line = json.dumps(payload, separators=(",", ":"))
    encoded = line.encode("utf-8") + b"\n"
    if len(encoded) > MAX_LINE:
        raise ProtocolError("message exceeds MAX_LINE")
    return encoded


# Class -> lowercase wire name, including the multiword ones.
_TYPE_NAMES = {
    Hello: "hello",
    HelloOk: "hello_ok",
    Ping: "ping",
    Pong: "pong",
    Switch: "switch",
    SwitchAck: "switch_ack",
    KbStart: "kb_start",
    KbEvent: "kb_event",
    KbStop: "kb_stop",
    Bye: "bye",
    Admin: "admin",
    AdminOk: "admin_ok",
}


def decode(line: bytes) -> object:
    """Parse one framed line (newline stripped) into a message."""
    if b"\n" in line:
        raise ProtocolError("decode() takes a single line without newline")
    try:
        payload = json.loads(line.decode("utf-8"))
    except (ValueError, RecursionError) as exc:
        # ValueError covers UnicodeDecodeError, JSONDecodeError and the
        # int-digit limit; RecursionError comes from deeply nested arrays.
        raise ProtocolError(f"invalid JSON: {type(exc).__name__}") from None
    if not isinstance(payload, dict) or "type" not in payload:
        raise ProtocolError("message must be a JSON object with a type")
    kind = payload["type"]
    if not isinstance(kind, str):
        raise ProtocolError("message type must be a string")
    if kind not in _TYPES:
        raise ProtocolError(f"unknown message type {kind!r}")
    cls = _TYPES[kind]
    kwargs = {}
    for field_name in _FIELDS[cls]:
        if field_name not in payload:
            raise ProtocolError(f"{kind} is missing {field_name}")
        kwargs[field_name] = payload[field_name]
    try:
        msg = cls(**kwargs)
    except TypeError as exc:
        raise ProtocolError(f"bad {kind}: {exc}") from None
    if isinstance(msg, KbStart):
        # JSON gives lists of lists; keep the dataclass shape stable.
        caps = tuple(tuple(pair) for pair in msg.caps)
        msg = KbStart(device_name=msg.device_name, caps=caps)
    return msg
