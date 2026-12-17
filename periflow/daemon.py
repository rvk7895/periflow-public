"""The periflow daemon: one orchestrator per host.

Per host there is one state, ACTIVE (the devices are here) or PASSIVE (they
are with a peer), and one wire per peer. The switch sequence is
docs/architecture.md, "The switch state machine":

  sending devices to a peer (only the ACTIVE host can; the device radios
  live here right now):
    1. refuse unless the peer connection is healthy (the dead-channel rule:
       a mouse sent to an unreachable host is only recoverable with the
       button underneath it)
    2. send Switch and wait for SwitchAck, so the peer has warped its
       cursor and armed its injector before the radio moves
    3. send HID++ setCurrentHost (config channels are 1-based, HID++ is
       zero-based); a success never replies - silence is success
    4. become PASSIVE; the host that physically holds the keyboard (exactly
       one per pair, config host.keyboard_attached) grabs it and streams
       events to the peer, and the peer injects them

  receiving devices (Switch arrives): warp the cursor to the mirrored entry
  point, arm the entry grace so the landing position cannot immediately
  switch back, take back whatever relay we own, reply SwitchAck. The
  reply must not wait on the relay teardown: releasing a grab joins
  reader threads that a close cannot wake, so the release runs on its
  own thread while the ack goes out at once.

Stuck keys never survive a switch: the source releases its grab (the local
OS never saw the keys) and each sink releases every key it still holds when
it stops, so the two sides do not need a coordinated flush.

Failsafe: if the wire to the active peer dies while we hold its keyboard,
the grab is released immediately - the local keyboard keeps working even if
the mouse is stranded on a dead channel (the Easy-Switch button under the
mouse is the documented way back).

The CLI talks to the daemon through a second serve() listener on an
ephemeral port, authenticated with the same token, speaking Admin/AdminOk.
Its port and pid are written to $XDG_STATE_HOME/periflow/periflowd.json.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

from periflow import messages
from periflow.config import Config, Peer, mirrored_edge
from periflow.hidpp import Device, HidppError, find_change_host_devices, open_device
from periflow.input import KeyEvent, get_platform
from periflow.input.core import EdgeEvent, EdgeTrigger
from periflow.net import ConnectionConfig, PeerConnection, ServerHandle, serve

logger = logging.getLogger(__name__)

SWITCH_ACK_TIMEOUT_S = 2.0
#: The name the daemon announces on its control listener; the CLI uses the
#: same one, and any authed connection there is a CLI by construction.
CONTROL_NAME = "periflow-cli"


def state_file_path() -> Path:
    """Where the daemon publishes its control port for the CLI."""
    base = os.environ.get("XDG_STATE_HOME")
    root = Path(base) if base else Path.home() / ".local" / "state"
    return root / "periflow" / "periflowd.json"


def _keyboard_label(name_contains: str | list[str]) -> str:
    """A printable name for the KbStart message (its field is one string)."""
    return name_contains if isinstance(name_contains, str) else " / ".join(name_contains)


def open_mouse_device(name_contains: str | list[str]) -> Device | None:
    """Open the first discoverable device that really speaks changeHost.

    Discovery may return several handles (a receiver exposes one slot per
    paired device); get_host_info() is the probe that confirms feature
    0x1814 is actually there before we rely on the slot.
    """
    for handle in find_change_host_devices(name_contains):
        try:
            device = open_device(handle)
        except (HidppError, OSError, ValueError) as exc:
            logger.debug("cannot open device %r: %s", handle.product_name, exc)
            continue
        try:
            device.get_host_info()
            return device
        except (HidppError, OSError, ValueError) as exc:
            # Release the transport's fd: it is a raw fd, so nothing closes it
            # on its own, and a daemon that retries on every switch would
            # otherwise leak one descriptor per attempt (seen in the field:
            # five fds on /dev/hidraw0 after five refused switches).
            try:
                device.transport.close()
            except Exception:
                logger.debug("closing the failed probe's transport failed", exc_info=True)
            logger.debug("skipping device %r: %s", handle.product_name, exc)
    return None


class Daemon:
    """Orchestrates one host's share of the Flow-style switching."""

    def __init__(
        self,
        config: Config,
        *,
        platform: Any | None = None,
        hidpp_open: Callable[[str | list[str]], Device | None] | None = None,
        connect: Callable[[ConnectionConfig], PeerConnection] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._config = config
        self._platform = platform if platform is not None else get_platform()
        self._hidpp_open = hidpp_open if hidpp_open is not None else open_mouse_device
        self._connect = connect if connect is not None else _connect_peer
        self._clock = clock if clock is not None else time.monotonic

        self._edge = EdgeTrigger(config.host.width, config.host.height)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stopped = asyncio.Event()
        #: How long we wait for the peer's SwitchAck before calling the
        #: switch off; an instance attribute so tests can shorten it.
        self._ack_timeout_s = SWITCH_ACK_TIMEOUT_S

        self._active = True  # devices start here until a Switch says otherwise
        self._active_peer: str | None = None
        self._conns: dict[str, PeerConnection] = {}

        self._pointer_feed: Any | None = None
        self._keyboard_source: Any | None = None
        self._key_sink: Any | None = None
        self._last_position: tuple[int, int] | None = None
        # Serializes keyboard releases so two of them never interleave
        # grabs; the releases themselves run off the event loop (see
        # _release_keyboard_source_async).
        self._release_lock = threading.Lock()

        self._switching = False  # one outgoing switch at a time
        self._device: Device | None = None
        self._mouse_note = "not looked for yet"
        self._ack_future: asyncio.Future | None = None

        self._peer_server: ServerHandle | None = None
        self._control_server: ServerHandle | None = None
        self._control_port: int | None = None
        self._tasks: list[asyncio.Task] = []

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def run(self) -> None:
        """Serve until stop(); setups the platform, wires and listeners."""
        self._loop = asyncio.get_running_loop()
        cfg = self._config

        self._pointer_feed = self._platform.open_pointer_feed(
            cfg.mouse.name_contains, cfg.host.width, cfg.host.height
        )
        self._pointer_feed.start(self._on_position_thread)

        self._peer_server = await serve(
            cfg.host.name,
            cfg.host.width,
            cfg.host.height,
            cfg.token,
            cfg.listen_port,
            self._on_peer,
        )

        for peer in cfg.peers:
            conn = self._connect(
                ConnectionConfig(
                    local_name=cfg.host.name,
                    local_width=cfg.host.width,
                    local_height=cfg.host.height,
                    token=cfg.token,
                    address=peer.address,
                )
            )
            self.wire_peer(peer.name, conn)
            self._tasks.append(asyncio.create_task(self._run_connection(conn)))

        self._control_server = await serve(
            CONTROL_NAME, 0, 0, cfg.token, 0, self._on_control_peer,
            bind_host="127.0.0.1",
        )
        self._control_port = self._control_server.port
        self._write_state_file()
        logger.info(
            "periflowd ready on host %r: peers %s, control port %s",
            cfg.host.name,
            [peer.name for peer in cfg.peers],
            self._control_port,
        )
        try:
            await self._stopped.wait()
        finally:
            await self._shutdown()

    def wire_peer(self, name: str, conn: PeerConnection) -> None:
        """Register one peer wire; run() does it, tests do it directly."""
        self._conns[name] = conn
        conn.on_message(lambda msg, _conn=conn: self.handle_message(_conn, msg))
        conn.on_state(self._make_state_handler(name))

    async def _run_connection(self, conn: PeerConnection) -> None:
        try:
            await conn.start()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("peer connection loop ended unexpectedly")

    async def stop(self) -> None:
        """Ask run() to shut down cleanly."""
        self._stopped.set()

    async def _shutdown(self) -> None:
        if self._peer_server is not None:
            await self._peer_server.stop()
        if self._control_server is not None:
            await self._control_server.stop()
        for conn in self._conns.values():
            try:
                await conn.close()
            except Exception:
                logger.exception("closing the wire to %r failed", conn.peer_name)
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._release_keyboard_source()
        self._sink_stop()
        if self._pointer_feed is not None:
            try:
                self._pointer_feed.stop()
            except Exception:
                logger.exception("stopping the pointer feed failed")
        if hasattr(self._platform, "close"):
            try:
                self._platform.close()
            except Exception:
                logger.exception("closing the platform failed")
        try:
            state_file_path().unlink()
        except OSError:
            pass
        self._stopped.set()

    def _write_state_file(self) -> None:
        try:
            path = state_file_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(
                    {
                        "control_port": self._control_port,
                        "pid": os.getpid(),
                        "host": self._config.host.name,
                    }
                ),
                encoding="utf-8",
            )
        except OSError as exc:
            logger.warning("could not write the state file (%s); periflow status will not find the daemon", exc)

    # ------------------------------------------------------------------
    # Wires: who connects to us
    # ------------------------------------------------------------------

    async def _on_peer(self, conn: PeerConnection) -> None:
        """A peer dialed us; it is authed already (serve() did that)."""
        name = conn.peer_name or "?"
        logger.info("peer %r inbound wire authed", name)
        conn.on_message(lambda msg, _conn=conn: self.handle_message(_conn, msg))

        async def on_state(state: str) -> None:
            logger.info("peer %r inbound wire %s", name, state)

        conn.on_state(on_state)

    async def _on_control_peer(self, conn: PeerConnection) -> None:
        """The CLI dialed the control listener; same treatment."""
        conn.on_message(lambda msg, _conn=conn: self.handle_message(_conn, msg))

    def _make_state_handler(self, peer_name: str) -> Callable[[str], Any]:
        async def on_state(state: str) -> None:
            # "outbound": this is our dial. The peer's dial to us is a separate
            # wire with its own log lines; a failed dial here leaves it alone.
            logger.info("peer %r outbound wire %s", peer_name, state)
            if state in ("lost", "closed") and self._active_peer == peer_name and not self._active:
                logger.error(
                    "the active peer %r disappeared while we held its keyboard;"
                    " releasing the local grab (the mouse may be stranded: use"
                    " the button under it)",
                    peer_name,
                )
                # Off the loop: the release joins reader threads, and this
                # handler runs with every wire's attention.
                self._release_keyboard_source_async()
                self._sink_stop()
                self._active_peer = None

        return on_state

    # ------------------------------------------------------------------
    # Inbound message dispatch
    # ------------------------------------------------------------------

    async def handle_message(self, conn: PeerConnection, msg: object) -> None:
        """One message from one wire; every callback lands here."""
        if isinstance(msg, messages.Switch):
            await self._handle_switch(conn, msg)
        elif isinstance(msg, messages.SwitchAck):
            future = self._ack_future
            if future is not None and not future.done():
                future.set_result(True)
        elif isinstance(msg, messages.KbStart):
            self._handle_kb_start(conn, msg)
        elif isinstance(msg, messages.KbEvent):
            self._handle_kb_event(msg)
        elif isinstance(msg, messages.KbStop):
            self._sink_stop()
            logger.info("keyboard relay from %r ended", conn.peer_name)
        elif isinstance(msg, messages.Admin):
            await self._handle_admin(conn, msg)
        else:
            logger.debug("ignoring %s from %r", type(msg).__name__, conn.peer_name)

    # ------------------------------------------------------------------
    # Sending devices away (the Flow sequence)
    # ------------------------------------------------------------------

    def _on_position_thread(self, x: int, y: int, t: float, pressure: int = 1) -> None:
        """The platform reader thread reports a pointer position."""
        loop = self._loop
        if loop is not None:
            loop.call_soon_threadsafe(self._position_soon, x, y, t, pressure)

    def _position_soon(self, x: int, y: int, t: float, pressure: int = 1) -> None:
        """On the loop thread: track, and maybe fire an edge."""
        self._last_position = (x, y)
        if not self._active:
            return  # the mouse is with a peer; its motion is not ours
        event = self._edge.feed(x, y, t, pressure)
        if event is not None:
            asyncio.create_task(self._edge_fired(event))

    async def _edge_fired(self, event: EdgeEvent) -> None:
        peer = self._config.peer_by_edge(event.edge)
        if peer is None:
            logger.debug("edge %s has no configured peer; ignoring", event.edge)
            return
        await self._start_switch(peer, event.x, event.y)

    async def _start_switch(self, peer: Peer, x: int, y: int) -> None:
        """Send the devices to one peer, one switch at a time.

        Field run (mac, 18:39:01): one long push fired the edge twice, and
        two switches ran at once. The peer got two Switch messages, they
        raced over the one ack future, and the loser logged a false 'no
        SwitchAck'. A second edge while a switch is in flight is dropped.
        """
        if self._switching:
            logger.debug("switch to %r already in flight; ignoring the repeat edge", peer.name)
            return
        self._switching = True
        try:
            await self._start_switch_once(peer, x, y)
        finally:
            self._switching = False

    async def _start_switch_once(self, peer: Peer, x: int, y: int) -> None:
        """Send the devices to one peer; refused unless every gate passes."""
        if not self._active:
            logger.warning("ignoring switch to %r: devices are already with %r", peer.name, self._active_peer)
            return
        conn = self._conns.get(peer.name)
        if conn is None:
            logger.error("no wire to peer %r; cannot switch", peer.name)
            return
        if not conn.healthy:
            # The dead-channel rule: never park the mouse on an unreachable
            # host; the button under it would be the only way back.
            logger.warning("refusing to switch to %r: connection not healthy", peer.name)
            return
        device = self._live_device()
        if device is None:
            logger.error(
                "refusing to switch to %r: no changeHost-capable %r here"
                " (the mouse must be connected to this host)",
                peer.name,
                self._config.mouse.name_contains,
            )
            return

        assert self._loop is not None
        self._ack_future = self._loop.create_future()
        await conn.send(
            messages.Switch(
                from_edge=peer.edge, x=x, y=y, mouse_channel=peer.mouse_channel
            )
        )
        logger.info(
            "telling %r to arm for our %s edge at (%d, %d)",
            peer.name,
            peer.edge,
            x,
            y,
        )
        try:
            await asyncio.wait_for(self._ack_future, self._ack_timeout_s)
        except TimeoutError:
            logger.error("no SwitchAck from %r; the devices stay here", peer.name)
            return

        try:
            # Config channels are 1-based (Easy-Switch 1..3); HID++ is 0-based.
            device.set_current_host(peer.mouse_channel - 1)
        except (HidppError, OSError) as exc:
            if isinstance(exc, OSError):
                self._drop_device()  # the write itself failed: handle is dead
            # The peer armed itself, but the radio never moved; it stays the
            # passive side and its armed sink is harmless.
            logger.error("HID++ switch to channel %d failed: %s", peer.mouse_channel, exc)
            return

        self._active = False
        self._active_peer = peer.name
        logger.info("devices sent to %r on channel %d", peer.name, peer.mouse_channel)

        if self._config.host.keyboard_attached:
            await self._start_relay_to(peer.name)
        else:
            # We were the sink (active non-owner); the relay ends here. The
            # owner's daemon releases its own grab when it arms nothing new.
            self._sink_stop()

    def _drop_device(self) -> None:
        """Forget the cached mouse handle, closing it if we can."""
        device, self._device = self._device, None
        transport = getattr(device, "transport", None)
        if transport is not None:
            try:
                transport.close()
            except Exception:
                logger.debug("closing the stale mouse handle failed", exc_info=True)

    def _live_device(self) -> Device | None:
        """The mouse handle, proven live by a round trip; reopened once if stale.

        A Bluetooth mouse that left this host and came back is a new HID
        device to the OS, so a handle cached before it left is dead: macOS
        hidapi raises 'read error' on it. Check before arming the peer.
        """
        device = self._ensure_device()
        if device is None:
            return None
        try:
            device.get_host_info()
            return device
        except (HidppError, OSError) as exc:
            logger.info("cached mouse handle is stale (%s); reopening", exc)
        self._drop_device()
        device = self._ensure_device()
        if device is None:
            return None
        try:
            device.get_host_info()
        except (HidppError, OSError) as exc:
            logger.error("reopened mouse handle does not answer either: %s", exc)
            self._drop_device()
            return None
        return device

    def _ensure_device(self) -> Device | None:
        if self._device is not None:
            return self._device
        self._device = self._hidpp_open(self._config.mouse.name_contains)
        if self._device is None:
            self._mouse_note = (
                f"no changeHost-capable device matching {self._config.mouse.name_contains!r}"
                " is connected to this host"
            )
        else:
            self._mouse_note = "present"
        return self._device

    # ------------------------------------------------------------------
    # Receiving devices
    # ------------------------------------------------------------------

    async def _handle_switch(self, conn: PeerConnection, msg: messages.Switch) -> None:
        """A peer is sending us its devices; become ACTIVE."""
        x, y = self._entry_point(msg, conn)
        try:
            self._platform.warp_pointer(x, y)
        except Exception:
            logger.exception("warp to (%d, %d) failed; the cursor stays where it is", x, y)
        self._edge.notify_switched(self._clock())

        # The keyboard returns to this host: drop our half of the relay.
        # The peer's sink releases its own held keys, so no coordinated
        # flush is needed (see the module docstring, "stuck keys").
        # Field regression (mac#7): the release used to run inline here,
        # and it joins reader threads that closing the fd cannot wake
        # (~12 s across the M1W's six nodes) - past the peer's 2 s
        # SwitchAck deadline, so the peer kept the mouse. Ownership moves
        # now; the release itself happens on its own thread while the
        # KbStop/SwitchAck below go out immediately.
        if self._keyboard_source is not None:
            self._release_keyboard_source_async()
            try:
                await conn.send(messages.KbStop())
            except Exception:
                logger.exception("could not tell %r to drop its sink", conn.peer_name)

        self._active = True
        self._active_peer = None
        await conn.send(messages.SwitchAck())
        logger.info(
            "devices arriving from %r (it left via its %s edge); cursor at (%d, %d)",
            conn.peer_name,
            msg.from_edge,
            x,
            y,
        )

    def _entry_point(self, msg: messages.Switch, conn: PeerConnection) -> tuple[int, int]:
        """Mirror the peer's exit point onto our desktop, scaled.

        The peer's (x, y) is in its own screen coordinates; we enter through
        the mirrored edge at the proportionally same spot.
        """
        my_w, my_h = self._config.host.width, self._config.host.height
        peer_w = conn.peer_width or my_w  # zero/unknown: assume equal geometry
        peer_h = conn.peer_height or my_h
        span_x = max(1, peer_w - 1)
        span_y = max(1, peer_h - 1)
        if msg.from_edge == "right":  # peer's right edge is our left
            return 0, round(msg.y * (my_h - 1) / span_y)
        if msg.from_edge == "left":
            return my_w - 1, round(msg.y * (my_h - 1) / span_y)
        if msg.from_edge == "top":  # peer's top is our bottom
            return round(msg.x * (my_w - 1) / span_x), my_h - 1
        return round(msg.x * (my_w - 1) / span_x), 0

    # ------------------------------------------------------------------
    # The keyboard relay
    # ------------------------------------------------------------------

    async def _start_relay_to(self, peer_name: str) -> None:
        """Grab the local keyboard and stream it to the active peer."""
        conn = self._conns.get(peer_name)
        try:
            source = self._platform.open_keyboard_source(self._config.keyboard.name_contains)
        except (LookupError, RuntimeError, OSError) as exc:
            logger.error(
                "keyboard grab failed (%s); the mouse switches without the keyboard",
                exc,
            )
            return
        # Own the source BEFORE starting it: start() grabs the device, so a
        # failure after that must leave the daemon holding the source for
        # release, never an orphaned grabbed keyboard (field regression: a
        # caps-reading crash inside start() stranded the grab and killed the
        # edge task, so the peer never got KbStart).
        self._keyboard_source = source
        try:
            source.start(self._on_key_thread)
        except Exception:
            # Off the loop as well: the failure release still joins
            # reader threads, and this runs inside the edge task.
            self._release_keyboard_source_async()
            logger.exception(
                "keyboard relay start failed; the mouse switches without the keyboard"
            )
            return
        try:
            caps = source.caps()
        except Exception:
            caps = ()
            logger.exception("could not read the keyboard caps; the peer gets an empty cap set")
        if conn is not None:
            await conn.send(
                messages.KbStart(
                    device_name=_keyboard_label(self._config.keyboard.name_contains),
                    caps=caps,
                )
            )
        logger.info("keyboard relaying to %r", peer_name)

    def _release_keyboard_source_async(self) -> None:
        """Take the keyboard source now; release it off the event loop.

        stop() joins reader threads that stay parked in their read even
        after the fd is closed, so a release on the loop thread freezes
        every wire with it (pings, SwitchAcks, everything). Taking
        ownership here is synchronous - a new relay can start and old
        events are routed by _relay_soon's active_peer check - while the
        slow part runs on a dedicated thread, serialized by a lock so
        two releases never interleave their grabs.
        """
        source, self._keyboard_source = self._keyboard_source, None
        if source is None:
            return
        threading.Thread(
            target=self._stop_keyboard_source,
            args=(source,),
            name="periflow-key-release",
            daemon=True,
        ).start()

    def _stop_keyboard_source(self, source: Any) -> None:
        with self._release_lock:
            try:
                source.stop()
            except Exception:
                logger.exception("releasing the keyboard grab failed; try re-plugging")

    def _release_keyboard_source(self) -> None:
        """Synchronous release, for shutdown only: it may join readers."""
        source, self._keyboard_source = self._keyboard_source, None
        if source is None:
            return
        self._stop_keyboard_source(source)

    def _on_key_thread(self, ev: KeyEvent) -> None:
        """The platform reader thread reports one keyboard event."""
        loop = self._loop
        if loop is not None:
            loop.call_soon_threadsafe(self._relay_soon, ev)

    def _relay_soon(self, ev: KeyEvent) -> None:
        if self._active_peer is None:
            # The relay ended mid-flush (a Switch arrived); the peer's sink
            # releases every key it still holds, so dropping this is safe.
            return
        asyncio.create_task(self._relay_key_event(ev))

    async def _relay_key_event(self, ev: KeyEvent) -> None:
        conn = self._conns.get(self._active_peer or "")
        if conn is None:
            return
        await conn.send(messages.KbEvent(t=ev.t, c=ev.c, v=ev.v))

    def _handle_kb_start(self, conn: PeerConnection, msg: messages.KbStart) -> None:
        try:
            if self._key_sink is None:
                self._key_sink = self._platform.open_key_sink()
            self._key_sink.start(msg.caps)
            logger.info("keyboard relay from %r (%s) armed", conn.peer_name, msg.device_name)
        except Exception:
            logger.exception("arming the key sink for %r failed", conn.peer_name)

    def _handle_kb_event(self, msg: messages.KbEvent) -> None:
        sink = self._key_sink
        if sink is None:
            return
        try:
            sink.key_event(KeyEvent(t=msg.t, c=msg.c, v=msg.v))
        except Exception:
            logger.exception("injecting a key event failed")

    def _sink_stop(self) -> None:
        sink = self._key_sink
        if sink is None:
            return
        try:
            sink.stop()
        except Exception:
            logger.exception("stopping the key sink failed")

    # ------------------------------------------------------------------
    # The control channel
    # ------------------------------------------------------------------

    async def _handle_admin(self, conn: PeerConnection, msg: messages.Admin) -> None:
        text: str
        if msg.action == "status":
            text = self._status_text()
        elif msg.action == "switch":
            text = await self._admin_switch(msg.arg)
        else:
            text = f"unknown action {msg.action!r}"
        await conn.send(messages.AdminOk(text=text))

    async def _admin_switch(self, peer_name: str) -> str:
        peer = self._config.peer_by_name(peer_name)
        if peer is None:
            known = ", ".join(p.name for p in self._config.peers) or "none configured"
            return f"no configured peer named {peer_name!r} (known: {known})"
        if not self._active:
            return f"cannot switch: the devices are with {self._active_peer!r}"
        x, y = self._last_position or (
            self._config.host.width // 2,
            self._config.host.height // 2,
        )
        await self._start_switch(peer, x, y)
        if not self._active:
            return f"devices sent to {peer.name}"
        return f"switch to {peer.name} failed; see the daemon log"

    def _status_text(self) -> str:
        peers: dict[str, dict[str, object]] = {}
        for peer in self._config.peers:
            conn = self._conns.get(peer.name)
            peers[peer.name] = {
                "address": peer.address,
                "edge": peer.edge,
                "mouse_channel": peer.mouse_channel,
                "state": conn.state if conn is not None else None,
                "healthy": bool(conn.healthy) if conn is not None else False,
            }
        info: dict[str, object] = {
            "host": self._config.host.name,
            "active": self._active,
            "active_peer": self._active_peer,
            "keyboard_attached": self._config.host.keyboard_attached,
            "keyboard_relaying": self._keyboard_source is not None,
            "sink_armed": self._key_sink is not None,
            "mouse": {
                "matcher": self._config.mouse.name_contains,
                "channel_here": self._config.mouse.channel,
                "present": self._device is not None,
                "note": self._mouse_note,
            },
            "peers": peers,
        }
        return json.dumps(info, indent=2)


def _connect_peer(conn_config: ConnectionConfig) -> PeerConnection:
    """The default wire factory: a real dialing PeerConnection."""
    return PeerConnection(conn_config)
