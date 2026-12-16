"""PeerConnection: one authenticated link to a peer daemon, kept alive.

An outgoing connection dials, handshakes, then runs ping/pong keepalive and
reconnects with exponential backoff until close(). Accepted connections
(server.py) reuse the same session machinery without the dialing loop.

The dead-channel rule (docs/research.md) is enforced by `healthy`: the daemon
must refuse to send devices to a peer unless healthy is True, i.e. authed with
a fresh pong.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import time
from collections import deque
from typing import Awaitable, Callable

from periflow.messages import Bye, Ping, Pong, ProtocolError, decode, encode
from periflow.net import framing
from periflow.net.exceptions import ConnectionClosed
from periflow.net.handshake import PeerInfo, handshake

logger = logging.getLogger(__name__)

# Keepalive and reconnect timing, in seconds. Module-level so tests can
# tighten them without waiting through the production intervals.
PING_INTERVAL = 2.0  # send a ping this often while authed
PONG_TIMEOUT = 5.0  # no pong for this long: the peer is stale, healthy goes false
BACKOFF_START = 1.0  # first reconnect delay after a loss
BACKOFF_MAX = 30.0  # reconnect delay cap

CLOSE_TIMEOUT = 2.0  # cap on flushing Bye and closing the transport
HANDSHAKE_TIMEOUT = 5.0  # cap on dialling plus authenticating one wire


def _parse_address(address: str) -> tuple[str, int]:
    """Split ConnectionConfig's "host:port" (IPv6 hosts in brackets)."""
    host, sep, port_text = address.rpartition(":")
    if not sep or not host:
        raise ValueError(f"address {address!r} must look like host:port")
    try:
        port = int(port_text)
    except ValueError:
        raise ValueError(f"address {address!r} has a non-numeric port") from None
    if not 1 <= port <= 65535:
        raise ValueError(f"address {address!r} port is out of range")
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    return host, port


class _Session:
    """One live, authenticated wire: reader loop, keepalive, outbound queue.

    A session ends when either side drops, a line is not a message, the peer
    goes stale, or PeerConnection.close() tears it down. Sessions never
    reconnect by themselves; that policy belongs to the owner.
    """

    def __init__(
        self, conn: "PeerConnection", reader: asyncio.StreamReader, writer: asyncio.StreamWriter, peer: PeerInfo
    ) -> None:
        self._conn = conn
        self._reader = reader
        self._writer = writer
        self.peer = peer
        self.last_pong = time.monotonic()  # a completed handshake proves liveness
        self.dead = asyncio.Event()
        self._tearing_down = False
        self._wake_writer = asyncio.Event()
        self._tasks = [
            asyncio.create_task(self._reader_loop()),
            asyncio.create_task(self._writer_loop()),
            asyncio.create_task(self._keepalive_loop()),
        ]

    # -- inbound -----------------------------------------------------

    async def _reader_loop(self) -> None:
        try:
            while True:
                line = await framing.read_line(self._reader)
                if line is None:
                    await self._conn._session_died(self, "peer closed the connection")
                    return
                try:
                    msg = decode(line)
                except ProtocolError as exc:
                    logger.warning("protocol error from peer %r: %s", self.peer.name, exc)
                    await self._conn._session_died(self, f"protocol error: {exc}")
                    return
                if isinstance(msg, Ping):
                    self._send_raw(Pong())
                elif isinstance(msg, Pong):
                    self.last_pong = time.monotonic()
                elif isinstance(msg, Bye):
                    logger.info("peer %r said bye", self.peer.name)
                    await self._conn._session_died(self, "peer said bye")
                    return
                else:
                    await self._conn._deliver(msg)
        except asyncio.CancelledError:
            raise
        except OSError as exc:  # includes every ConnectionError
            await self._conn._session_died(self, f"read failed: {exc}")
        except Exception:
            logger.exception("unexpected reader error for peer %r", self.peer.name)
            await self._conn._session_died(self, "unexpected reader error")

    # -- outbound ----------------------------------------------------

    async def _writer_loop(self) -> None:
        try:
            while True:
                outbox = self._conn._outbox
                if not outbox:
                    await self._wake_writer.wait()
                    self._wake_writer.clear()
                    continue
                msg = outbox.popleft()
                try:
                    data = encode(msg)
                except ProtocolError:
                    logger.error("cannot encode %r for peer %r; dropping it", msg, self.peer.name)
                    continue
                try:
                    self._writer.write(data)
                    await self._writer.drain()
                except OSError as exc:
                    await self._conn._session_died(self, f"write failed: {exc}")
                    return
        except asyncio.CancelledError:
            raise

    async def _keepalive_loop(self) -> None:
        try:
            while True:
                if time.monotonic() - self.last_pong > PONG_TIMEOUT:
                    logger.warning(
                        "peer %r is stale: no pong within %.1fs", self.peer.name, PONG_TIMEOUT
                    )
                    await self._conn._session_died(self, "peer stopped answering pings")
                    return
                self._send_raw(Ping())
                await asyncio.sleep(PING_INTERVAL)
        except asyncio.CancelledError:
            raise

    def wake_writer(self) -> None:
        self._wake_writer.set()

    def _send_raw(self, msg: object) -> None:
        """Send one protocol message (ping/pong) without flow control."""
        try:
            framing.send_message(self._writer, msg)
        except (OSError, ProtocolError) as exc:
            logger.debug("dropping %r to peer %r: %s", msg, self.peer.name, exc)

    # -- teardown ----------------------------------------------------

    async def teardown(self, *, bye: bool, reason: str) -> None:
        """Stop all session I/O, optionally send Bye, close the transport.

        Idempotent: a second concurrent caller waits for the first to finish.
        The current task is never cancelled (it could not then finish its own
        cleanup), which is safe because it returns right after.
        """
        if self._tearing_down:
            await self.dead.wait()
            return
        self._tearing_down = True
        me = asyncio.current_task()
        siblings = [task for task in self._tasks if task is not me]
        for task in siblings:
            task.cancel()
        if siblings:
            await asyncio.gather(*siblings, return_exceptions=True)
        if bye:
            try:
                self._writer.write(encode(Bye()))
                async with asyncio.timeout(CLOSE_TIMEOUT):
                    await self._writer.drain()
            except (OSError, ProtocolError, TimeoutError) as exc:
                logger.debug("could not send bye to peer %r: %s", self.peer.name, exc)
        try:
            self._writer.close()
            async with asyncio.timeout(CLOSE_TIMEOUT):
                await self._writer.wait_closed()
        except (OSError, TimeoutError) as exc:
            logger.debug("could not close transport for peer %r: %s", self.peer.name, exc)
        self.dead.set()


class PeerConnection:
    """An authenticated, framed connection to one peer daemon."""

    def __init__(self, config: "ConnectionConfig") -> None:
        self._config = config
        self._init_common()

    def _init_common(self) -> None:
        self._state: str | None = None
        self._session: _Session | None = None
        self._closing = False
        self._started = False
        self._outbox: deque = deque()
        self._wake_close = asyncio.Event()
        self._message_callbacks: list[Callable[[object], Awaitable[None]]] = []
        self._state_callbacks: list[Callable[[str], Awaitable[None]]] = []
        self.peer_name: str | None = None
        self.peer_width: int = 0
        self.peer_height: int = 0

    # -- lifecycle ---------------------------------------------------

    async def start(self) -> None:
        """Connect and run the keepalive/reconnect loop until close()."""
        if self._started:
            raise RuntimeError("start() was already called on this connection")
        if self._config is None:
            raise RuntimeError("start() dials out; accepted connections never do")
        self._started = True
        backoff = BACKOFF_START
        while not self._closing:
            await self._set_state("connecting")
            session: _Session | None = None
            try:
                session = await self._connect_once()
            except (OSError, ProtocolError, ValueError, TypeError) as exc:
                logger.info("connect to %s failed: %s", self._config.address, exc)
            if session is not None:
                backoff = BACKOFF_START
                await session.dead.wait()
            if self._closing:
                break
            await self._set_state("lost")
            await self._sleep(backoff)
            backoff = min(backoff * 2, BACKOFF_MAX)

    async def _connect_once(self) -> _Session:
        """Dial and handshake one wire; the caller owns error handling."""
        host, port = _parse_address(self._config.address)
        # Capped: a half-open peer (rebooted, NAT flow dropped) must not wedge
        # the dial forever; TimeoutError is an OSError, so start() retries.
        async with asyncio.timeout(HANDSHAKE_TIMEOUT):
            reader, writer = await asyncio.open_connection(
                host, port, limit=framing.STREAM_LIMIT
            )
        try:
            async with asyncio.timeout(HANDSHAKE_TIMEOUT):
                peer = await handshake(
                    reader,
                    writer,
                    local_name=self._config.local_name,
                    local_width=self._config.local_width,
                    local_height=self._config.local_height,
                    token=self._config.token,
                )
        except BaseException:
            writer.close()  # never authenticated: no Bye, no reply
            try:
                async with asyncio.timeout(CLOSE_TIMEOUT):
                    await writer.wait_closed()
            except (OSError, TimeoutError):
                pass
            raise
        session = _Session(self, reader, writer, peer)
        if self._closing:
            # close() raced the handshake; tear down without announcing.
            self._session = session
            await session.teardown(bye=False, reason="closed during handshake")
            self._session = None
            return session
        self._session = session
        self.peer_name = peer.name
        self.peer_width = peer.width
        self.peer_height = peer.height
        await self._set_state("authed")
        return session

    async def _sleep(self, delay: float) -> None:
        """Sleep out a backoff, but wake immediately if close() is called."""
        try:
            await asyncio.wait_for(self._wake_close.wait(), timeout=delay)
        except TimeoutError:
            pass
        self._wake_close.clear()

    async def close(self) -> None:
        """Stop cleanly: Bye first while authed, then the closed state."""
        if self._closing:
            return
        self._closing = True
        session = self._session
        self._session = None
        if session is not None:
            await session.teardown(bye=True, reason="close()")
        self._wake_close.set()
        await self._set_state("closed")

    # -- messaging ---------------------------------------------------

    async def send(self, msg: object) -> None:
        """Queue one message; raises ConnectionClosed if shutting down.

        Messages queued while the wire is down stay queued and are sent on
        the next authenticated session.
        """
        if self._closing:
            raise ConnectionClosed("connection is shutting down")
        self._outbox.append(msg)
        session = self._session
        if session is not None:
            session.wake_writer()

    def on_message(self, callback: Callable[[object], Awaitable[None]]) -> None:
        """Register a delivery callback for peer messages."""
        self._message_callbacks.append(callback)

    def on_state(self, callback: Callable[[str], Awaitable[None]]) -> None:
        """State changes: 'connecting', 'authed', 'lost', 'closed'."""
        self._state_callbacks.append(callback)

    @property
    def healthy(self) -> bool:
        """True only when authed and the last pong was fresh."""
        session = self._session
        if self._closing or session is None or self._state != "authed":
            return False
        return time.monotonic() - session.last_pong <= PONG_TIMEOUT

    @property
    def state(self) -> str | None:
        """The current state name, or None before start()/acceptance."""
        return self._state

    # -- internals ---------------------------------------------------

    async def _deliver(self, msg: object) -> None:
        """Hand one decoded message to the callbacks, on the loop thread.

        Every callback error is logged and swallowed: a raising handler must
        not kill the wire (the whole daemon talks through this connection).
        """
        for callback in list(self._message_callbacks):
            try:
                result = callback(msg)
                if inspect.isawaitable(result):
                    await result
            except Exception:
                logger.exception(
                    "on_message callback failed on %s from peer %r",
                    type(msg).__name__,
                    self.peer_name,
                )

    async def _set_state(self, state: str) -> None:
        if self._state == state:
            return
        self._state = state
        for callback in list(self._state_callbacks):
            try:
                result = callback(state)
                if inspect.isawaitable(result):
                    await result
            except Exception:
                logger.exception("on_state callback failed on %r", state)

    async def _session_died(self, session: _Session, reason: str) -> None:
        """A session task detected the end of the wire; tear it down.

        The lost state is announced at detection time, before the transport
        teardown: the daemon must stop trusting the peer immediately, not
        after the socket has finished closing.
        """
        if session is not self._session:
            return  # already replaced, or close() owns the teardown
        self._session = None
        logger.info("connection to peer %r lost: %s", session.peer.name, reason)
        if not self._closing:
            await self._set_state("lost")
        await session.teardown(bye=False, reason=reason)


class InboundPeerConnection(PeerConnection):
    """The server side of an accepted, already-authenticated connection.

    on_peer receives these; they behave like any PeerConnection except that
    they never dial out, and a lost wire ends the object instead of
    triggering a reconnect (the peer owns the reconnecting).
    """

    def __init__(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, peer: PeerInfo
    ) -> None:
        # Deliberately not calling super().__init__(), which takes a config
        # for dialing out; this side was handed its socket by serve().
        self._config = None
        self._init_common()
        self.peer_name = peer.name
        self.peer_width = peer.width
        self.peer_height = peer.height
        self._session = _Session(self, reader, writer, peer)
        self._state = "authed"  # authenticated before on_peer ever sees it

    async def _run_until_dead(self) -> None:
        """Await the end of the accepted wire.

        Loss and peer Bye are announced by _session_died; clean shutdown by
        close(). This coroutine only waits, so serve() can tie its handler
        lifetime to the connection.
        """
        session = self._session
        await session.dead.wait()
