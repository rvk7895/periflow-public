"""Test lab for the net slice: polling, recorders, and raw misbehaving peers.

Imported as a top-level module (pytest puts tests/net on sys.path); the name
is deliberately unique so it cannot collide with any other slice's helpers.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any, Callable

from periflow import messages
from periflow.net import ConnectionConfig, framing

TOKEN = "unit-test-shared-secret-0123456789"


async def soon(predicate: Callable[[], bool], timeout: float = 3.0) -> float:
    """Poll a sync predicate until it is true; return the elapsed seconds."""
    start = time.monotonic()
    deadline = start + timeout
    while time.monotonic() < deadline:
        if predicate():
            return time.monotonic() - start
        await asyncio.sleep(0.01)
    raise AssertionError(f"condition not met within {timeout:.1f}s")


class Recorder:
    """Records messages and states for one connection; can raise on demand."""

    def __init__(self, boom_on: Callable[[Any], bool] | None = None) -> None:
        self.messages: list[Any] = []
        self.states: list[str] = []
        self._boom_on = boom_on

    async def on_message(self, msg: Any) -> None:
        self.messages.append(msg)
        if self._boom_on is not None and self._boom_on(msg):
            raise RuntimeError("boom from on_message handler")

    async def on_state(self, state: str) -> None:
        self.states.append(state)


def client_config(port: int, token: str = TOKEN, name: str = "clientbox") -> ConnectionConfig:
    """A config pointing at a loopback listener."""
    return ConnectionConfig(
        local_name=name,
        local_width=1024,
        local_height=768,
        token=token,
        address=f"127.0.0.1:{port}",
    )


async def expect_eof(reader: asyncio.StreamReader) -> None:
    """The peer is gone: EOF or a reset are both 'closed'."""
    try:
        data = await asyncio.wait_for(reader.read(64), timeout=2.0)
    except (ConnectionError, OSError):
        return
    assert data == b"", f"expected EOF, got {data!r}"


class FakePeer:
    """A raw-socket peer that handshakes, then behaves as told.

    Unlike serve(), this one records exactly what arrives on the wire, so
    tests can assert on protocol bytes rather than on dispatch decisions.
    """

    def __init__(self) -> None:
        self.server: asyncio.AbstractServer | None = None
        self.port = 0
        self.received: list[Any] = []
        self.errors: list[BaseException] = []
        self._silent = False

    async def start(self, *, silent: bool = False) -> None:
        """Listen on an ephemeral loopback port."""
        self._silent = silent
        self.server = await asyncio.start_server(
            self._handle, "127.0.0.1", 0, limit=framing.STREAM_LIMIT
        )
        self.port = self.server.sockets[0].getsockname()[1]

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            nonce = messages.new_nonce()
            framing.send_message(
                writer,
                messages.Hello(name="fakepeer", width=100, height=50, nonce=nonce),
            )
            line = await framing.read_line(reader)
            if line is None:
                return
            hello = messages.decode(line)
            assert isinstance(hello, messages.Hello), hello
            framing.send_message(
                writer,
                messages.HelloOk(
                    name="fakepeer",
                    proof=messages.auth_proof(TOKEN, nonce, hello.nonce),
                ),
            )
            line = await framing.read_line(reader)
            if line is None:
                return
            assert isinstance(messages.decode(line), messages.HelloOk), line
            while True:
                line = await framing.read_line(reader)
                if line is None:
                    return
                msg = messages.decode(line)
                self.received.append(msg)
                if self._silent:
                    continue  # ignores pings: the client will go stale
                if isinstance(msg, messages.Ping):
                    framing.send_message(writer, messages.Pong())
        except asyncio.CancelledError:
            raise
        except BaseException as exc:  # surfaced by the test via self.errors
            self.errors.append(exc)
            writer.close()

    async def stop(self) -> None:
        if self.server is None:
            return
        self.server.close()
        try:
            async with asyncio.timeout(2.0):
                await self.server.wait_closed()
        except TimeoutError:
            pass
        self.server = None
