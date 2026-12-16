"""Peer connections between periflow daemons, and the loopback control channel.

**Owner of this package: the net worker.** Everything under periflow/net/ may
be restructured freely, but the public names and signatures in this file must
not change. Framing, auth and message semantics live in periflow/messages.py
and docs/architecture.md.

Layout: framing.py (line I/O with the MAX_LINE cap), handshake.py (the
Hello/HelloOk token exchange), connection.py (PeerConnection and the session
loops: keepalive, backoff, callback dispatch), server.py (serve() and
ServerHandle). The public names are re-exported below; ConnectionClosed is
what send() raises once close() has been called.

Requirements
------------
- asyncio TCP. Newline-JSON framing from periflow.messages (MAX_LINE cap).
- A connection must pass the Hello/HelloOk token handshake before any other
  message is delivered; a mismatched digest closes the socket.
- `PeerConnection` for outgoing connections: auto-connect, ping/pong
  keepalive, exponential reconnect backoff, and a `healthy` property the
  daemon consults before sending devices away.
- `serve()` accepts incoming connections; the daemon uses one per peer plus
  the same stack for the CLI's loopback control channel.
- Every callback runs on the event loop thread; errors in a callback must not
  kill the connection silently.
"""
from __future__ import annotations

from typing import Awaitable, Callable

from periflow.net.connection import InboundPeerConnection, PeerConnection
from periflow.net.exceptions import ConnectionClosed
from periflow.net.server import ServerHandle, serve

__all__ = [
    "ConnectionClosed",
    "ConnectionConfig",
    "InboundPeerConnection",
    "PeerConnection",
    "ServerHandle",
    "serve",
]


class ConnectionConfig:
    """Where to connect and who we are."""

    def __init__(
        self,
        local_name: str,
        local_width: int,
        local_height: int,
        token: str,
        address: str,
    ) -> None:
        self.local_name = local_name
        self.local_width = local_width
        self.local_height = local_height
        self.token = token
        self.address = address
