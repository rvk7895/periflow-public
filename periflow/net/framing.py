"""Newline-JSON framing on asyncio streams, capped at messages.MAX_LINE.

One message per line, UTF-8, terminated by b"\\n" (see periflow/messages.py).
A line longer than MAX_LINE is a protocol error and the connection is
closed by the caller. The length check below is authoritative; the stream
limit passed to open_connection()/start_server() is only a coarse guard,
sized so legal lines are never split or rejected by the stdlib first.
"""
from __future__ import annotations

import asyncio
from asyncio.exceptions import LimitOverrunError

from periflow import messages
from periflow.messages import ProtocolError

# Two bytes of slack: a legal line is at most MAX_LINE bytes including the
# newline, so no legal line ever trips the stdlib guard, and every oversized
# line either reaches the explicit check below or raises inside readline()
# (both become a ProtocolError, which the caller answers by closing).
STREAM_LIMIT = messages.MAX_LINE + 2


async def read_line(reader: asyncio.StreamReader) -> bytes | None:
    """Read one framed line, newline stripped.

    Returns None when the peer closed the socket (including mid-line).
    Raises ProtocolError when the line exceeds MAX_LINE.
    """
    try:
        # readline() converts a limit overrun into ValueError and returns
        # partial data without the newline at EOF.
        line = await reader.readline()
    except (ValueError, LimitOverrunError) as exc:
        raise ProtocolError(f"line exceeds MAX_LINE: {exc}") from None
    if not line or not line.endswith(b"\n"):
        return None
    if len(line) > messages.MAX_LINE:
        raise ProtocolError(f"line of {len(line)} bytes exceeds MAX_LINE")
    return line[:-1]


def send_message(writer: asyncio.StreamWriter, msg: object) -> None:
    """Buffer one message as a single write.

    One full write() call is atomic on the transport, so concurrent writers
    can never interleave inside a line. Encoding errors raise ProtocolError.
    """
    writer.write(messages.encode(msg))
