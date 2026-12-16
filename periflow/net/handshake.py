"""The Hello/HelloOk challenge-response handshake, run identically by both sides.

On connect both peers send Hello with a fresh random nonce. Each then sends
HelloOk carrying HMAC(token, own nonce | peer nonce) and checks the proof it
receives. The token never crosses the wire. A bad proof raises ProtocolError
before anything else is delivered, and the caller closes the socket
(docs/architecture.md, "Wire protocol (version 2)").
"""
from __future__ import annotations

import asyncio
import hmac
import re
from dataclasses import dataclass

from periflow import messages
from periflow.messages import Hello, HelloOk, ProtocolError
from periflow.net import framing


@dataclass(frozen=True)
class PeerInfo:
    """Who is on the other end, as learned from their Hello."""

    name: str
    width: int
    height: int


async def handshake(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    *,
    local_name: str,
    local_width: int,
    local_height: int,
    token: str,
) -> PeerInfo:
    """Authenticate the wire; raise ProtocolError on any failure.

    Callers must close the socket on ProtocolError without replying. What a
    peer without the token sees is our Hello (a random nonce) and our proof,
    which is bound to that nonce and useless on any other connection.
    """
    own_nonce = messages.new_nonce()
    framing.send_message(
        writer,
        Hello(name=local_name, width=local_width, height=local_height, nonce=own_nonce),
    )

    line = await framing.read_line(reader)
    if line is None:
        raise ProtocolError("peer closed the connection during the handshake")
    peer_hello = _expect(line, Hello, "hello")
    _check_hello_shape(peer_hello)
    if peer_hello.nonce == own_nonce:
        raise ProtocolError("peer echoed our nonce (reflection attempt)")

    framing.send_message(
        writer,
        HelloOk(name=local_name, proof=messages.auth_proof(token, own_nonce, peer_hello.nonce)),
    )
    line = await framing.read_line(reader)
    if line is None:
        raise ProtocolError("peer closed the connection during the handshake")
    peer_ok = _expect(line, HelloOk, "hello_ok")
    if not isinstance(peer_ok.proof, str) or not _HEX64.fullmatch(peer_ok.proof):
        raise ProtocolError("peer proof is malformed")
    expected = messages.auth_proof(token, peer_hello.nonce, own_nonce)
    if not hmac.compare_digest(peer_ok.proof, expected):
        # Nothing more is sent or delivered: the socket dies here.
        raise ProtocolError("peer token proof mismatch")
    return PeerInfo(name=peer_hello.name, width=peer_hello.width, height=peer_hello.height)


_HEX64 = re.compile(r"[0-9a-f]{64}")


def _expect(line: bytes, cls: type, wire_name: str) -> object:
    """Decode one line and require it to be of type `cls`."""
    msg = messages.decode(line)
    if not isinstance(msg, cls):
        raise ProtocolError(f"expected {wire_name}, got {type(msg).__name__}")
    return msg


def _check_hello_shape(hello: Hello) -> None:
    """Reject structurally bad Hellos.

    decode() only checks the JSON shape; field types come from the wire, and
    bool is an int subclass, so both need explicit guarding.
    """
    if not isinstance(hello.name, str) or not isinstance(hello.nonce, str):
        raise ProtocolError(f"hello from {hello.name!r} has non-string fields")
    if not _HEX64.fullmatch(hello.nonce):
        raise ProtocolError(f"hello from {hello.name!r} has a malformed nonce")
    for dimension in (hello.width, hello.height):
        if isinstance(dimension, bool) or not isinstance(dimension, int) or dimension < 0:
            raise ProtocolError(f"hello from {hello.name!r} has bad dimensions")
