"""Message flow over an authenticated wire: round trips, errors, framing."""
from __future__ import annotations

import asyncio
import logging

from periflow import messages
from periflow.net import PeerConnection, serve
from peerlab import TOKEN, FakePeer, Recorder, client_config, expect_eof, soon


def test_roundtrip_switch_and_kb_event():
    async def scenario() -> None:
        server_rec = Recorder()
        client_rec = Recorder()
        inbound: list[PeerConnection] = []

        async def on_peer(conn: PeerConnection) -> None:
            inbound.append(conn)
            conn.on_message(server_rec.on_message)

        handle = await serve("serverbox", 1920, 1080, TOKEN, 0, on_peer)
        try:
            client = PeerConnection(client_config(handle.port))
            client.on_message(client_rec.on_message)
            client.on_state(client_rec.on_state)
            run = asyncio.create_task(client.start())
            await soon(lambda: bool(inbound) and client_rec.states[-1:] == ["authed"])

            outgoing = [
                messages.Switch(from_edge="left", x=123, y=456, mouse_channel=2),
                messages.KbEvent(t=messages.EV_KEY, c=30, v=1),
            ]
            for msg in outgoing:
                await client.send(msg)
            await soon(lambda: server_rec.messages == outgoing)
            assert server_rec.messages == outgoing  # order preserved

            server_conn = inbound[0]
            await server_conn.send(messages.SwitchAck())
            await server_conn.send(
                messages.KbStart(device_name="M1W", caps=((messages.EV_KEY, 30),))
            )
            await soon(lambda: len(client_rec.messages) == 2)
            assert client_rec.messages[0] == messages.SwitchAck()
            assert client_rec.messages[1] == messages.KbStart(
                device_name="M1W", caps=((messages.EV_KEY, 30),)
            )
            await client.close()
            await run
        finally:
            await handle.stop()

    asyncio.run(scenario())


def test_raising_handler_is_logged_and_survives(caplog):
    async def scenario() -> None:
        server_rec = Recorder(boom_on=lambda msg: isinstance(msg, messages.KbEvent))
        inbound: list[PeerConnection] = []

        async def on_peer(conn: PeerConnection) -> None:
            inbound.append(conn)
            conn.on_message(server_rec.on_message)

        handle = await serve("serverbox", 1920, 1080, TOKEN, 0, on_peer)
        try:
            client = PeerConnection(client_config(handle.port))
            rec = Recorder()
            client.on_message(rec.on_message)
            client.on_state(rec.on_state)
            run = asyncio.create_task(client.start())
            await soon(lambda: bool(inbound) and client.healthy)

            for _ in range(3):
                await client.send(messages.KbEvent(t=messages.EV_KEY, c=30, v=1))
            # every message reached the handler, every raise was swallowed
            await soon(lambda: len(server_rec.messages) == 3)

            # the wire survived the raises and still delivers
            await client.send(messages.Switch(from_edge="right", x=9, y=9, mouse_channel=1))
            await soon(lambda: len(server_rec.messages) == 4)
            await soon(lambda: client.healthy)
            assert rec.states[-1] == "authed"
            await client.close()
            await run
        finally:
            await handle.stop()

    asyncio.run(scenario())

    booms = [
        r
        for r in caplog.records
        if r.levelno >= logging.ERROR
        and r.exc_info
        and "boom from on_message handler" in str(r.exc_info[1])
    ]
    assert len(booms) == 3
    assert all(r.name.startswith("periflow.net") for r in booms), (
        "callback errors must go to the module logger"
    )


def test_bye_then_clean_close():
    async def scenario() -> None:
        server_states = Recorder()
        inbound: list[PeerConnection] = []

        async def on_peer(conn: PeerConnection) -> None:
            inbound.append(conn)
            conn.on_state(server_states.on_state)

        handle = await serve("serverbox", 1920, 1080, TOKEN, 0, on_peer)
        try:
            client = PeerConnection(client_config(handle.port))
            rec = Recorder()
            client.on_state(rec.on_state)
            run = asyncio.create_task(client.start())
            await soon(lambda: bool(inbound) and client.healthy)

            await client.close()
            await run
            await soon(lambda: server_states.states[-1:] == ["lost"])

            assert rec.states == ["connecting", "authed", "closed"]
            assert client.healthy is False
            await client.close()  # idempotent: a second close is a no-op
        finally:
            await handle.stop()

    asyncio.run(scenario())


def test_close_sends_bye_on_the_wire():
    async def scenario() -> None:
        fake = FakePeer()
        await fake.start()
        try:
            client = PeerConnection(client_config(fake.port))
            rec = Recorder()
            client.on_state(rec.on_state)
            run = asyncio.create_task(client.start())
            await soon(lambda: client.healthy)

            await client.close()
            await run
            # Bye must be the last line on the wire, sent before the close
            await soon(lambda: fake.received and fake.received[-1] == messages.Bye())
            assert fake.errors == []
        finally:
            await fake.stop()

    asyncio.run(scenario())


def test_oversized_line_closes_connection():
    async def scenario() -> None:
        delivered = Recorder()
        inbound: list[PeerConnection] = []

        async def on_peer(conn: PeerConnection) -> None:
            inbound.append(conn)
            conn.on_message(delivered.on_message)

        handle = await serve("serverbox", 1920, 1080, TOKEN, 0, on_peer)
        try:
            from periflow.net import framing

            reader, writer = await asyncio.open_connection(
                "127.0.0.1", handle.port, limit=framing.STREAM_LIMIT
            )
            nonce = messages.new_nonce()
            writer.write(
                messages.encode(messages.Hello(name="biggie", width=8, height=8, nonce=nonce))
            )
            # consume the server's Hello and HelloOk, finish the handshake
            line = await asyncio.wait_for(reader.readline(), timeout=2.0)
            server_hello = messages.decode(line[:-1])
            assert isinstance(server_hello, messages.Hello)
            line = await asyncio.wait_for(reader.readline(), timeout=2.0)
            assert isinstance(messages.decode(line[:-1]), messages.HelloOk)
            writer.write(
                messages.encode(
                    messages.HelloOk(
                        name="biggie",
                        proof=messages.auth_proof(TOKEN, nonce, server_hello.nonce),
                    )
                )
            )

            # now a line past the 64 KiB cap, followed by a valid message
            # that must never be delivered
            writer.write(b"x" * (messages.MAX_LINE + 1) + b"\n")
            writer.write(
                messages.encode(messages.Switch(from_edge="left", x=1, y=1, mouse_channel=1))
            )
            await expect_eof(reader)
            await soon(lambda: bool(inbound) and inbound[0].state == "lost")
            assert delivered.messages == []
            writer.close()
        finally:
            await handle.stop()

    asyncio.run(scenario())
