"""The Hello/HelloOk handshake: both directions authenticate, bad tokens do not."""
from __future__ import annotations

import asyncio
import logging

from periflow import messages
from periflow.net import ConnectionClosed, PeerConnection, serve
from peerlab import TOKEN, Recorder, client_config, soon


def test_handshake_authenticates_both_directions():
    async def scenario() -> None:
        peers: dict[str, PeerConnection] = {}

        async def on_peer(conn: PeerConnection) -> None:
            peers[conn.peer_name] = conn
            conn.on_message(Recorder().on_message)

        handle = await serve("serverbox", 1920, 1080, TOKEN, 0, on_peer)
        try:
            client = PeerConnection(client_config(handle.port))
            rec = Recorder()
            client.on_message(rec.on_message)
            client.on_state(rec.on_state)
            run = asyncio.create_task(client.start())
            await soon(lambda: rec.states == ["connecting", "authed"])
            assert client.healthy is True
            assert client.peer_name == "serverbox"
            assert client.peer_width == 1920 and client.peer_height == 1080

            await soon(lambda: set(peers) == {"clientbox"})
            server_side = peers["clientbox"]
            assert server_side.healthy is True
            assert server_side.peer_width == 1024 and server_side.peer_height == 768
            assert rec.messages == []  # handshake lines never surface as messages
            await client.close()
            await run
        finally:
            await handle.stop()

    asyncio.run(scenario())


def test_wrong_token_is_rejected_before_delivery(caplog):
    async def scenario() -> None:
        delivered: list[PeerConnection] = []

        async def on_peer(conn: PeerConnection) -> None:
            delivered.append(conn)

        with caplog.at_level(logging.INFO):
            handle = await serve("serverbox", 1920, 1080, TOKEN, 0, on_peer)
            try:
                reader, writer = await asyncio.open_connection("127.0.0.1", handle.port)
                intruder_nonce = messages.new_nonce()
                intruder = messages.Hello(name="intruder", width=1, height=1, nonce=intruder_nonce)
                writer.write(messages.encode(intruder))

                # The server's own Hello arrives first (both sides send one)...
                line = await asyncio.wait_for(reader.readline(), timeout=2.0)
                hello = messages.decode(line[:-1])
                assert isinstance(hello, messages.Hello)
                assert hello.name == "serverbox"
                # ...then its proof, bound to both nonces; ours is wrong.
                line = await asyncio.wait_for(reader.readline(), timeout=2.0)
                server_ok = messages.decode(line[:-1])
                assert isinstance(server_ok, messages.HelloOk)
                assert server_ok.proof == messages.auth_proof(
                    TOKEN, hello.nonce, intruder_nonce
                )
                writer.write(
                    messages.encode(
                        messages.HelloOk(
                            name="intruder",
                            proof=messages.auth_proof(
                                "not-the-shared-secret", intruder_nonce, hello.nonce
                            ),
                        )
                    )
                )
                # Queued right behind the bad proof: never delivered.
                try:
                    writer.write(
                        messages.encode(
                            messages.Switch(from_edge="left", x=1, y=2, mouse_channel=1)
                        )
                    )
                    await writer.drain()
                except (BrokenPipeError, ConnectionResetError):
                    pass  # even better: the server was already gone
                # ...then nothing more: just the close.
                data = await asyncio.wait_for(reader.read(64), timeout=2.0)
                assert data == b"", "a rejected peer must see EOF"

                assert delivered == []
                writer.close()
            finally:
                await handle.stop()

        rejections = [
            r for r in caplog.records if "rejected connection" in r.getMessage()
        ]
        assert rejections, "the rejection must be logged, not silent"
        assert any("mismatch" in r.getMessage() for r in rejections)

    asyncio.run(scenario())


def test_client_with_wrong_token_never_authes(monkeypatch):
    import periflow.net.connection as netcon

    monkeypatch.setattr(netcon, "BACKOFF_START", 0.05)

    async def scenario() -> None:
        delivered: list[PeerConnection] = []

        async def on_peer(conn: PeerConnection) -> None:
            delivered.append(conn)

        handle = await serve("serverbox", 1920, 1080, TOKEN, 0, on_peer)
        try:
            client = PeerConnection(
                client_config(handle.port, token="not-the-shared-secret")
            )
            rec = Recorder()
            client.on_message(rec.on_message)
            client.on_state(rec.on_state)
            run = asyncio.create_task(client.start())
            await asyncio.sleep(0.4)  # a few backoff cycles to try and fail
            assert "authed" not in rec.states
            assert client.healthy is False
            assert rec.messages == []
            assert delivered == []
            await client.close()
            await run
        finally:
            await handle.stop()

    asyncio.run(scenario())


def test_send_after_close_raises():
    async def scenario() -> None:
        async def on_peer(conn: PeerConnection) -> None:
            return None

        handle = await serve("serverbox", 1920, 1080, TOKEN, 0, on_peer)
        try:
            client = PeerConnection(client_config(handle.port))
            run = asyncio.create_task(client.start())
            await client.close()  # close before the wire even comes up
            await run
            try:
                await client.send(messages.Ping())
            except ConnectionClosed:
                pass  # the one error the contract names for this case
            else:
                raise AssertionError("send() after close() must raise ConnectionClosed")
        finally:
            await handle.stop()

    asyncio.run(scenario())


def test_hostile_and_idle_sockets_are_closed(monkeypatch):
    from periflow.net import server as server_mod

    monkeypatch.setattr(server_mod, "HANDSHAKE_TIMEOUT", 0.3)

    async def scenario() -> None:
        async def on_peer(conn: PeerConnection) -> None:
            raise AssertionError("no hostile socket may authenticate")

        handle = await serve("serverbox", 1920, 1080, TOKEN, 0, on_peer)
        try:
            for payload in (b'{"type": []}\n', b"[" * 30000 + b"\n", None):
                reader, writer = await asyncio.open_connection("127.0.0.1", handle.port)
                await reader.readline()  # the server's own Hello
                if payload is not None:
                    writer.write(payload)
                async with asyncio.timeout(2.0):
                    assert await reader.read() == b""  # server closed it
                writer.close()
        finally:
            await handle.stop()

    asyncio.run(scenario())


def test_control_server_can_bind_loopback_only():
    async def scenario() -> None:
        async def on_peer(conn: PeerConnection) -> None:
            pass

        handle = await serve("ctl", 0, 0, TOKEN, 0, on_peer, bind_host="127.0.0.1")
        try:
            host = handle._server.sockets[0].getsockname()[0]
            assert host == "127.0.0.1"
        finally:
            await handle.stop()

    asyncio.run(scenario())


def test_a_recorded_handshake_cannot_be_replayed():
    """The v1 bypass: echo what the server sent. Must fail under v2."""

    async def scenario() -> None:
        delivered: list[PeerConnection] = []

        async def on_peer(conn: PeerConnection) -> None:
            delivered.append(conn)

        handle = await serve("serverbox", 1920, 1080, TOKEN, 0, on_peer)
        try:
            # Session 1: record the server's Hello and proof.
            r1, w1 = await asyncio.open_connection("127.0.0.1", handle.port)
            first_hello = messages.decode((await r1.readline())[:-1])
            n1 = messages.new_nonce()
            w1.write(messages.encode(messages.Hello(name="evil", width=1, height=1, nonce=n1)))
            recorded = messages.decode((await r1.readline())[:-1])
            w1.close()

            # Session 2: replay the recorded nonce and proof back at it.
            r2, w2 = await asyncio.open_connection("127.0.0.1", handle.port)
            await r2.readline()  # a new Hello with a new nonce
            w2.write(
                messages.encode(
                    messages.Hello(name="evil", width=1, height=1, nonce=first_hello.nonce)
                )
            )
            await r2.readline()  # server's proof
            w2.write(messages.encode(messages.HelloOk(name="evil", proof=recorded.proof)))
            async with asyncio.timeout(2.0):
                assert await r2.read() == b""
            w2.close()
            await asyncio.sleep(0.05)
            assert delivered == []
        finally:
            await handle.stop()

    asyncio.run(scenario())


def test_a_reflected_nonce_is_rejected():
    async def scenario() -> None:
        async def on_peer(conn: PeerConnection) -> None:
            raise AssertionError("reflection must not authenticate")

        handle = await serve("serverbox", 1920, 1080, TOKEN, 0, on_peer)
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", handle.port)
            hello = messages.decode((await reader.readline())[:-1])
            writer.write(
                messages.encode(messages.Hello(name="m", width=1, height=1, nonce=hello.nonce))
            )
            async with asyncio.timeout(2.0):
                assert await reader.read() == b""
            writer.close()
        finally:
            await handle.stop()

    asyncio.run(scenario())
