"""serve(): accept peer and loopback control-channel connections.

Every connection that passes the token handshake is handed to on_peer as an
InboundPeerConnection (a PeerConnection that never dials out). The daemon
uses one serve() per peer-facing port and the same stack for the CLI's
loopback control channel.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
from typing import Awaitable, Callable

from periflow import messages
from periflow.messages import ProtocolError
from periflow.net import framing
from periflow.net.connection import InboundPeerConnection, PeerConnection
from periflow.net.handshake import handshake

logger = logging.getLogger(__name__)

STOP_TIMEOUT = 2.0  # cap on closing each connection while stopping
HANDSHAKE_TIMEOUT = 5.0  # an unauthenticated socket may not idle longer


class ServerHandle:
    """A running accept loop; stop() shuts it down."""

    def __init__(self, server: asyncio.AbstractServer) -> None:
        self._server = server
        self._conns: set[PeerConnection] = set()
        self._stopping = False

    @property
    def port(self) -> int | None:
        """The bound port, useful when serve() was given port 0."""
        for sock in self._server.sockets or ():
            return sock.getsockname()[1]
        return None

    def _track(self, conn: PeerConnection) -> None:
        self._conns.add(conn)

    def _untrack(self, conn: PeerConnection) -> None:
        self._conns.discard(conn)

    async def stop(self) -> None:
        """Stop accepting, then close every connection this server owns."""
        if self._stopping:
            return
        self._stopping = True
        self._server.close()
        for conn in list(self._conns):
            self._conns.discard(conn)
            try:
                async with asyncio.timeout(STOP_TIMEOUT):
                    await conn.close()
            except TimeoutError:
                logger.warning("timed out closing the connection to peer %r", conn.peer_name)
        try:
            async with asyncio.timeout(STOP_TIMEOUT):
                await self._server.wait_closed()
        except TimeoutError:
            logger.warning("server socket did not close within %.1fs", STOP_TIMEOUT)


async def serve(
    host_name: str,
    width: int,
    height: int,
    token: str,
    listen_port: int,
    on_peer: Callable[[PeerConnection], Awaitable[None]],
    bind_host: str = "0.0.0.0",
) -> "ServerHandle":
    """Accept connections; every one that passes auth is handed to on_peer."""
    handles: list[ServerHandle] = []

    async def client_connected(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        handle = handles[0]
        peer_addr = writer.get_extra_info("peername")
        try:
            async with asyncio.timeout(HANDSHAKE_TIMEOUT):
                peer = await handshake(
                    reader,
                    writer,
                    local_name=host_name,
                    local_width=width,
                    local_height=height,
                    token=token,
                )
        except (ProtocolError, TimeoutError, OSError, ValueError, TypeError) as exc:
            # Rejected before any other message was delivered or sent. Every
            # failure closes the socket: an escaped exception would leak it.
            logger.info("rejected connection from %s: %r", peer_addr, exc)
            writer.close()
            try:
                async with asyncio.timeout(STOP_TIMEOUT):
                    await writer.wait_closed()
            except (OSError, TimeoutError):
                pass
            return
        conn = InboundPeerConnection(reader, writer, peer)
        handle._track(conn)
        try:
            result = on_peer(conn)
            if inspect.isawaitable(result):
                await result
        except Exception:
            logger.exception(
                "on_peer callback failed for peer %r; closing its connection", peer.name
            )
            handle._untrack(conn)
            await conn.close()
            return
        try:
            await conn._run_until_dead()
        finally:
            handle._untrack(conn)

    # One IPv4 all-interfaces socket: an empty host string resolves to both
    # 0.0.0.0 and [::] (two sockets, two ports when port=0, in an order that
    # varies per process), which would make ServerHandle.port name a v6-only
    # listener half the time. IPv4 is the deployment shape for v1.
    server = await asyncio.start_server(
        client_connected, host=bind_host, port=listen_port, limit=framing.STREAM_LIMIT
    )
    handle = ServerHandle(server)
    handles.append(handle)
    return handle
