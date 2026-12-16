"""Keepalive and reconnect: staleness, liveness, and the dial-around loop."""
from __future__ import annotations

import asyncio

from periflow import messages
from periflow.net import PeerConnection, serve
from peerlab import TOKEN, FakePeer, Recorder, client_config, soon


def test_ping_pong_keeps_both_sides_healthy(monkeypatch):
    import periflow.net.connection as netcon

    monkeypatch.setattr(netcon, "PING_INTERVAL", 0.05)
    monkeypatch.setattr(netcon, "PONG_TIMEOUT", 0.25)

    async def scenario() -> None:
        client_rec = Recorder()
        inbound: list[PeerConnection] = []

        async def on_peer(conn: PeerConnection) -> None:
            inbound.append(conn)
            conn.on_message(Recorder().on_message)

        handle = await serve("serverbox", 1920, 1080, TOKEN, 0, on_peer)
        try:
            client = PeerConnection(client_config(handle.port))
            client.on_message(client_rec.on_message)
            run = asyncio.create_task(client.start())
            await soon(lambda: bool(inbound) and client.healthy)
            # several ping cycles each way; both sides stay fresh
            await asyncio.sleep(0.6)
            assert client.healthy is True
            assert inbound[0].healthy is True
            # ping/pong are protocol traffic and never reach on_message
            assert client_rec.messages == []
            await client.close()
            await run
        finally:
            await handle.stop()

    asyncio.run(scenario())


def test_stale_peer_flips_healthy_false(monkeypatch):
    import periflow.net.connection as netcon

    monkeypatch.setattr(netcon, "PING_INTERVAL", 0.05)
    monkeypatch.setattr(netcon, "PONG_TIMEOUT", 0.3)

    async def scenario() -> None:
        fake = FakePeer()
        await fake.start(silent=True)  # handshakes, then never answers pings
        try:
            client = PeerConnection(client_config(fake.port))
            rec = Recorder()
            client.on_state(rec.on_state)
            run = asyncio.create_task(client.start())
            await soon(lambda: client.healthy is True)  # fresh right after auth

            # the peer ignores pings: keepalive must declare it unreachable
            await soon(lambda: "lost" in rec.states, timeout=2.0)
            assert client.healthy is False
            assert fake.errors == []
            await client.close()
            await run
        finally:
            await fake.stop()

    asyncio.run(scenario())


def test_reconnects_after_server_restart(monkeypatch):
    import periflow.net.connection as netcon

    monkeypatch.setattr(netcon, "BACKOFF_START", 0.05)

    async def scenario() -> None:
        seen: list[PeerConnection] = []

        async def on_peer(conn: PeerConnection) -> None:
            seen.append(conn)

        handle = await serve("serverbox", 1920, 1080, TOKEN, 0, on_peer)
        port = handle.port
        client = PeerConnection(client_config(port))
        rec = Recorder()
        client.on_message(rec.on_message)
        client.on_state(rec.on_state)
        run = asyncio.create_task(client.start())
        await soon(lambda: client.healthy and len(seen) == 1)

        # kill the server side entirely
        await handle.stop()
        await soon(lambda: rec.states[-1:] == ["lost"])
        assert client.healthy is False

        # restart a listener on the same port; the client must come back
        handle2 = await serve("serverbox", 1920, 1080, TOKEN, port, on_peer)
        try:
            await soon(lambda: client.healthy, timeout=3.0)
            assert rec.states[-1] == "authed"
            assert len(seen) == 2

            # the re-established wire really delivers
            await seen[1].send(messages.KbEvent(t=messages.EV_KEY, c=30, v=0))
            await soon(lambda: rec.messages == [messages.KbEvent(t=messages.EV_KEY, c=30, v=0)])
            await client.close()
            await run
        finally:
            await handle2.stop()

    asyncio.run(scenario())
