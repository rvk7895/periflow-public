"""Behavioral tests for the periflow daemon's switch state machine.

Everything runs against fakes: a fake platform (feed/source/sink), a fake
peer wire that records sends and auto-acks switches, and a fake HID++ device
that records host switches. No sockets, no hardware, no real devices.

pytest has no asyncio plugin here, so each async test runs through
asyncio.run via the runs_async decorator (the same pattern tests/net uses).
"""
from __future__ import annotations

import asyncio
import functools
import json
import threading
import time
import types

from periflow import messages
from periflow.config import Config, HostConfig, KeyboardConfig, MouseConfig, Peer
from periflow.daemon import Daemon
from periflow.hidpp import HidppError
from periflow.input import KeyEvent


def runs_async(test_coroutine):
    """Turn an async test body into a sync pytest test via asyncio.run."""

    @functools.wraps(test_coroutine)
    def wrapper():
        asyncio.run(test_coroutine())

    return wrapper


# ---------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------


class FakePointerFeed:
    def __init__(self) -> None:
        self.on_position = None
        self.started = False

    def start(self, on_position) -> None:
        self.on_position = on_position
        self.started = True

    def stop(self) -> None:
        self.started = False


class FakeKeySource:
    def __init__(self) -> None:
        self.on_event = None
        self.started = False
        self.stopped = 0

    def start(self, on_event) -> None:
        self.on_event = on_event
        self.started = True

    def caps(self):
        return ((1, 30), (1, 42))

    def stop(self) -> None:
        self.stopped += 1
        self.started = False

    def press(self, code: int, value: int = 1) -> None:
        assert self.on_event is not None
        self.on_event(KeyEvent(t=1, c=code, v=value))


class FakeKeySink:
    def __init__(self) -> None:
        self.caps = None
        self.events: list[KeyEvent] = []
        self.stopped = 0

    def start(self, caps) -> None:
        self.caps = caps

    def key_event(self, ev: KeyEvent) -> None:
        self.events.append(ev)

    def stop(self) -> None:
        self.stopped += 1


class FakePlatform:
    def __init__(self) -> None:
        self.feed = FakePointerFeed()
        self.source = FakeKeySource()
        self.sink = FakeKeySink()
        self.warps: list[tuple[int, int]] = []

    def open_pointer_feed(self, name_contains, width, height):
        return self.feed

    def open_keyboard_source(self, name_contains):
        return self.source

    def open_key_sink(self):
        return self.sink

    def warp_pointer(self, x: int, y: int) -> None:
        self.warps.append((x, y))


class FakeDevice:
    def __init__(self) -> None:
        self.host_switches: list[int] = []

    def set_current_host(self, host: int) -> None:
        self.host_switches.append(host)

    def get_host_info(self):
        return types.SimpleNamespace(host_count=3, current_host=0, flags=0)


class FakeConn:
    """Records sends; can deliver messages and auto-ack a Switch."""

    def __init__(self, name="macbook", width=3840, height=2160, healthy=True):
        self.peer_name = name
        self.peer_width = width
        self.peer_height = height
        self.healthy = healthy
        self.state = "authed"
        self.sent: list = []
        self.auto_ack = True
        self._message_cb = None
        self._state_cb = None

    def on_message(self, cb) -> None:
        self._message_cb = cb

    def on_state(self, cb) -> None:
        self._state_cb = cb

    async def send(self, msg) -> None:
        self.sent.append(msg)
        if isinstance(msg, messages.Switch) and self.auto_ack:
            asyncio.create_task(self.deliver(messages.SwitchAck()))

    async def deliver(self, msg) -> None:
        # The real net layer invokes the callback with a single argument;
        # the daemon's dispatch lambda closes over its connection.
        assert self._message_cb is not None
        await self._message_cb(msg)

    async def notify_state(self, state: str) -> None:
        assert self._state_cb is not None
        await self._state_cb(state)

    async def start(self) -> None: ...
    async def close(self) -> None: ...


# ---------------------------------------------------------------------
# Fixtures as plain helpers (no pytest fixtures needed)
# ---------------------------------------------------------------------


def make_config(keyboard_attached: bool = True) -> Config:
    return Config(
        host=HostConfig(
            name="desktop", width=2560, height=1440, keyboard_attached=keyboard_attached
        ),
        token="0123456789abcdef0123456789abcdef",
        listen_port=42808,
        mouse=MouseConfig(name_contains="MX Master 3", channel=2),
        keyboard=KeyboardConfig(name_contains="MonsGeek"),
        peers=(
            Peer(
                name="macbook",
                address="macbook.local:42808",
                edge="right",
                mouse_channel=1,
            ),
        ),
    )


def make_daemon(keyboard_attached: bool = True, device=None):
    """A daemon wired to a fake platform, wire and HID++ device."""
    config = make_config(keyboard_attached)
    platform = FakePlatform()
    conn = FakeConn()
    daemon = Daemon(
        config,
        platform=platform,
        hidpp_open=lambda name: device if device is not None else FakeDevice(),
        connect=lambda cc: conn,
    )
    daemon.wire_peer("macbook", conn)
    daemon._loop = asyncio.get_running_loop()
    return daemon, platform, conn


async def settle(predicate, timeout_s: float = 1.0) -> None:
    """Let scheduled tasks run until predicate() holds (or fail loudly)."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError("timed out waiting for the daemon to settle")
        await asyncio.sleep(0.01)


def push_pinned_right(daemon: Daemon, reports: int = 60) -> None:
    """Sustained push against the right edge at y=700 (no corner dead zone)."""
    now = time.monotonic()
    for _ in range(reports):
        daemon._position_soon(2559, 700, now)
        now += 0.008  # 125 Hz cadence, well inside the decay window


def sent_of_type(conn, cls):
    return [msg for msg in conn.sent if isinstance(msg, cls)]


# ---------------------------------------------------------------------
# Sending devices away
# ---------------------------------------------------------------------


@runs_async
async def test_edge_fire_switches_devices_to_the_peer():
    daemon, platform, conn = make_daemon()
    push_pinned_right(daemon)
    await settle(lambda: not daemon._active)

    switch = sent_of_type(conn, messages.Switch)
    assert len(switch) == 1
    assert switch[0].from_edge == "right"
    assert switch[0].mouse_channel == 1
    assert (switch[0].x, switch[0].y) == (2559, 700)

    kb_start = sent_of_type(conn, messages.KbStart)
    assert len(kb_start) == 1
    assert kb_start[0].caps == ((1, 30), (1, 42))
    assert daemon._active_peer == "macbook"
    assert platform.source.started


@runs_async
async def test_kb_start_device_name_joins_alternative_names():
    """KbStart's device_name is one string on the wire; when the config
    carries alternative names (a keyboard renamed across USB and
    Bluetooth transports), the label joins them so the peer's armed-sink
    log still names the keyboard."""
    from dataclasses import replace

    config = replace(
        make_config(),
        keyboard=KeyboardConfig(name_contains=["MonsGeek", "RongYuan"]),
    )
    platform = FakePlatform()
    conn = FakeConn()
    daemon = Daemon(
        config,
        platform=platform,
        hidpp_open=lambda name: FakeDevice(),
        connect=lambda cc: conn,
    )
    daemon.wire_peer("macbook", conn)
    daemon._loop = asyncio.get_running_loop()

    push_pinned_right(daemon)
    await settle(lambda: not daemon._active)

    kb_start = sent_of_type(conn, messages.KbStart)
    assert len(kb_start) == 1
    assert kb_start[0].device_name == "MonsGeek / RongYuan"


@runs_async
async def test_switch_sends_zero_based_hidpp_channel():
    daemon, _, _ = make_daemon()
    device = FakeDevice()
    daemon._hidpp_open = lambda name: device
    push_pinned_right(daemon)
    await settle(lambda: not daemon._active)
    # config mouse_channel 1 -> HID++ channel 0
    assert device.host_switches == [0]


class StaleDevice(FakeDevice):
    """A handle cached before the mouse left and came back over Bluetooth.

    The OS gave the returning mouse a new HID device, so every exchange on
    the old handle fails the way hidapi does on macOS.
    """

    def __init__(self) -> None:
        super().__init__()
        self.closed = False
        self.transport = types.SimpleNamespace(close=self._close)

    def _close(self) -> None:
        self.closed = True

    def get_host_info(self):
        raise OSError("read error")

    def set_current_host(self, host: int) -> None:
        raise OSError("read error")


@runs_async
async def test_stale_cached_device_is_reopened_before_switching():
    daemon, _, _ = make_daemon()
    stale, fresh = StaleDevice(), FakeDevice()
    opened = iter([stale, fresh])
    daemon._hidpp_open = lambda name: next(opened)
    daemon._ensure_device()  # cached earlier, e.g. by a previous switch
    push_pinned_right(daemon)
    await settle(lambda: not daemon._active)
    assert stale.closed
    assert fresh.host_switches == [0]


@runs_async
async def test_a_second_edge_during_a_switch_is_ignored():
    """Field run 18:39:01: the edge fired twice in one push, two switches
    ran at once, the peer got two Switch messages, and one task logged a
    false 'no SwitchAck'. Only one switch may be in flight."""
    daemon, _, conn = make_daemon()
    device = FakeDevice()
    daemon._hidpp_open = lambda name: device
    peer = daemon._config.peer_by_edge("right")
    await asyncio.gather(
        daemon._start_switch(peer, 2559, 700),
        daemon._start_switch(peer, 2559, 700),
    )
    assert len(sent_of_type(conn, messages.Switch)) == 1
    assert device.host_switches == [0]


@runs_async
async def test_unhealthy_peer_never_receives_the_devices():
    daemon, _, conn = make_daemon()
    conn.healthy = False
    push_pinned_right(daemon)
    await asyncio.sleep(0.05)
    assert sent_of_type(conn, messages.Switch) == []
    assert daemon._active
    assert daemon._active_peer is None


@runs_async
async def test_missing_device_blocks_the_switch():
    daemon, _, conn = make_daemon()
    daemon._hidpp_open = lambda name: None
    push_pinned_right(daemon)
    await asyncio.sleep(0.05)
    assert sent_of_type(conn, messages.Switch) == []
    assert daemon._active


@runs_async
async def test_edge_without_peer_is_ignored():
    daemon, _, conn = make_daemon()
    now = time.monotonic()
    for _ in range(60):
        daemon._position_soon(0, 700, now)  # left edge: no peer configured
        now += 0.008
    await asyncio.sleep(0.05)
    assert sent_of_type(conn, messages.Switch) == []


@runs_async
async def test_non_owner_stops_its_sink_when_devices_leave():
    daemon, platform, conn = make_daemon(keyboard_attached=False)
    await conn.deliver(messages.KbStart(device_name="MonsGeek", caps=((1, 30),)))
    assert platform.sink.caps == ((1, 30),)
    push_pinned_right(daemon)
    await settle(lambda: not daemon._active)
    assert platform.sink.stopped == 1
    assert sent_of_type(conn, messages.KbStart) == []


@runs_async
async def test_no_second_switch_while_passive():
    daemon, _, conn = make_daemon()
    push_pinned_right(daemon)
    await settle(lambda: not daemon._active)
    push_pinned_right(daemon)  # no pointer events can arrive, but be safe
    await asyncio.sleep(0.05)
    assert len(sent_of_type(conn, messages.Switch)) == 1


# ---------------------------------------------------------------------
# Receiving devices
# ---------------------------------------------------------------------


@runs_async
async def test_stale_cached_handle_is_reopened_before_arming():
    """A Bluetooth mouse that left this host and came back is a new HID
    device to the OS, so a handle cached before it left is dead. Every
    outbound switch validates the handle live and reopens once (field
    regression: the second switch wrote setCurrentHost into the void and
    'succeeded' silently while the mouse never moved)."""
    daemon, _, _ = make_daemon()
    closed: list[bool] = []
    fresh = FakeDevice()
    daemon._hidpp_open = lambda name: fresh

    def boom():
        raise HidppError("device 0xff: read error (stale handle)")

    daemon._device = types.SimpleNamespace(
        transport=types.SimpleNamespace(close=lambda: closed.append(True)),
        get_host_info=boom,
    )

    device = daemon._live_device()

    assert device is fresh
    assert closed == [True]
    assert daemon._device is fresh


@runs_async
async def test_incoming_switch_makes_host_active_and_warps():
    daemon, platform, conn = make_daemon()
    daemon._active = False
    daemon._active_peer = "macbook"
    await conn.deliver(messages.Switch(from_edge="right", x=3839, y=1080, mouse_channel=2))

    assert daemon._active
    assert daemon._active_peer is None
    # peer 3840x2160 -> local 2560x1440, entered via our left edge
    assert platform.warps == [(0, 720)]
    assert sent_of_type(conn, messages.SwitchAck)


@runs_async
async def test_incoming_switch_stops_the_relay_we_own():
    daemon, platform, conn = make_daemon()
    await daemon._start_relay_to("macbook")
    daemon._active = False
    daemon._active_peer = "macbook"
    await conn.deliver(messages.Switch(from_edge="right", x=3839, y=1000, mouse_channel=2))

    # the release runs off the loop now, so it settles rather than completes
    await settle(lambda: platform.source.stopped == 1)
    assert sent_of_type(conn, messages.KbStop)
    assert daemon._keyboard_source is None
    assert daemon._active
    assert daemon._active_peer is None


@runs_async
async def test_incoming_switch_acks_before_the_keyboard_release_finishes():
    """Field regression (mac#7): the SwitchAck used to wait behind the
    keyboard release, which joins reader threads that closing the fd
    cannot wake (~12 s on the M1W's six nodes, against the peer's 2 s ack
    deadline) - so the peer kept the mouse. The ack must be on the wire
    while the release is still running."""
    daemon, platform, conn = make_daemon()

    class SlowStopSource(FakeKeySource):
        def __init__(self) -> None:
            super().__init__()
            self.parked = threading.Event()
            self.unblock = threading.Event()

        def stop(self) -> None:
            self.parked.set()
            assert self.unblock.wait(timeout=10)
            self.stopped += 1

    slow = SlowStopSource()
    platform.open_keyboard_source = lambda name_contains: slow
    await daemon._start_relay_to("macbook")
    daemon._active = False
    daemon._active_peer = "macbook"

    await conn.deliver(messages.Switch(from_edge="right", x=3839, y=1000, mouse_channel=2))

    assert sent_of_type(conn, messages.KbStop)
    assert sent_of_type(conn, messages.SwitchAck)
    assert daemon._active
    assert daemon._active_peer is None
    assert daemon._keyboard_source is None
    # the discriminating assertion: the ack is out while stop() is parked
    assert slow.parked.is_set()
    assert slow.stopped == 0

    slow.unblock.set()
    await settle(lambda: slow.stopped == 1)


def test_entry_point_mirrors_and_scales_every_edge():
    daemon, _, conn = make_daemon_with_loop()

    def point(from_edge, x, y):
        msg = messages.Switch(from_edge=from_edge, x=x, y=y, mouse_channel=1)
        return daemon._entry_point(msg, conn)

    # peer 3840x2160, local 2560x1440
    assert point("right", 3839, 1080) == (0, 720)
    assert point("left", 0, 1080) == (2559, 720)
    assert point("top", 1920, 0) == (1280, 1439)
    assert point("bottom", 1920, 2159) == (1280, 0)


def test_entry_point_assumes_equal_geometry_without_hello_dims():
    daemon, _, conn = make_daemon_with_loop()
    conn.peer_width = 0
    conn.peer_height = 0
    msg = messages.Switch(from_edge="right", x=3839, y=700, mouse_channel=1)
    assert daemon._entry_point(msg, conn) == (0, 700)


def make_daemon_with_loop():
    """For sync tests that only touch pure logic: a loop is still needed
    because make_daemon wires the daemon inside a running loop."""
    holder = {}

    async def setup():
        holder["daemon"] = make_daemon()

    asyncio.run(setup())
    daemon, platform, conn = holder["daemon"]
    return daemon, platform, conn


# ---------------------------------------------------------------------
# The keyboard relay
# ---------------------------------------------------------------------


@runs_async
async def test_kb_relay_streams_events_into_the_sink():
    daemon, platform, conn = make_daemon()
    await conn.deliver(messages.KbStart(device_name="MonsGeek", caps=((1, 30),)))
    await conn.deliver(messages.KbEvent(t=1, c=30, v=1))
    await conn.deliver(messages.KbEvent(t=1, c=30, v=0))
    await conn.deliver(messages.KbStop())
    assert platform.sink.caps == ((1, 30),)
    assert platform.sink.events == [KeyEvent(t=1, c=30, v=1), KeyEvent(t=1, c=30, v=0)]
    assert platform.sink.stopped == 1


@runs_async
async def test_keyboard_events_relay_to_the_active_peer():
    daemon, platform, conn = make_daemon()
    await daemon._start_relay_to("macbook")
    daemon._active_peer = "macbook"  # normally set by the switch sequence
    platform.source.press(30, 1)
    await settle(lambda: sent_of_type(conn, messages.KbEvent))
    assert sent_of_type(conn, messages.KbEvent) == [messages.KbEvent(t=1, c=30, v=1)]

    # The relay ended (a Switch arrived): later events, including the flush
    # key-ups, are dropped; the peer's sink releases its own held keys.
    await conn.deliver(messages.Switch(from_edge="right", x=1, y=1, mouse_channel=2))
    platform.source.press(30, 0)
    await asyncio.sleep(0.05)
    assert len(sent_of_type(conn, messages.KbEvent)) == 1


# ---------------------------------------------------------------------
# Failsafes
# ---------------------------------------------------------------------


@runs_async
async def test_peer_loss_releases_the_keyboard_grab():
    daemon, platform, conn = make_daemon()
    await daemon._start_relay_to("macbook")
    daemon._active = False
    daemon._active_peer = "macbook"
    await conn.notify_state("lost")

    await settle(lambda: platform.source.stopped == 1)
    assert daemon._keyboard_source is None
    assert daemon._active_peer is None
    assert not daemon._active  # the mouse may still be with the dead peer


@runs_async
async def test_peer_loss_is_ignored_while_active():
    daemon, platform, conn = make_daemon()
    await conn.notify_state("lost")
    assert platform.source.stopped == 0


# ---------------------------------------------------------------------
# The control channel
# ---------------------------------------------------------------------


def wire_control(daemon) -> FakeConn:
    control = FakeConn(name="periflow-cli", width=0, height=0)
    control.auto_ack = False
    daemon.wire_peer("cli", control)
    return control


@runs_async
async def test_admin_status_reports_state():
    daemon, _, peer_conn = make_daemon()
    control = wire_control(daemon)
    await control.deliver(messages.Admin(action="status", arg=""))
    reply = sent_of_type(control, messages.AdminOk)
    assert len(reply) == 1
    info = json.loads(reply[0].text)
    assert info["host"] == "desktop"
    assert info["active"] is True
    assert info["peers"]["macbook"]["healthy"] is True


@runs_async
async def test_admin_switch_sends_the_devices():
    daemon, _, peer_conn = make_daemon()
    control = wire_control(daemon)
    await control.deliver(messages.Admin(action="switch", arg="macbook"))
    reply = sent_of_type(control, messages.AdminOk)
    assert reply[0].text == "devices sent to macbook"
    assert sent_of_type(peer_conn, messages.Switch)
    assert not daemon._active


@runs_async
async def test_admin_switch_names_the_problem():
    daemon, _, _ = make_daemon()
    control = wire_control(daemon)

    await control.deliver(messages.Admin(action="switch", arg="nowhere"))
    assert "no configured peer" in sent_of_type(control, messages.AdminOk)[0].text

    daemon._active = False
    daemon._active_peer = "macbook"
    await control.deliver(messages.Admin(action="switch", arg="macbook"))
    assert "cannot switch" in sent_of_type(control, messages.AdminOk)[1].text


@runs_async
async def test_admin_switch_without_ack_fails_gracefully():
    daemon, _, peer_conn = make_daemon()
    peer_conn.auto_ack = False  # the peer never answers
    daemon._ack_timeout_s = 0.05
    control = wire_control(daemon)

    await control.deliver(messages.Admin(action="switch", arg="macbook"))
    reply = sent_of_type(control, messages.AdminOk)
    assert "failed" in reply[0].text
    assert daemon._active
    assert sent_of_type(peer_conn, messages.Switch)


@runs_async
async def test_relay_start_failure_releases_the_grab_and_survives():
    """Field regression: a crash inside source.start() (after the EVIOCGRAB)
    used to kill the edge task and strand the grabbed keyboard. The daemon
    must own the source before starting it, release it on failure, and
    carry on: the mouse switches, just without the keyboard."""
    config = make_config()
    platform = FakePlatform()

    class PoisonSource:
        def __init__(self) -> None:
            self.stopped = 0

        def start(self, on_event) -> None:
            raise TypeError("int() argument ... not 'tuple'")

        def caps(self):
            return ()

        def stop(self) -> None:
            self.stopped += 1

    poison = PoisonSource()
    platform.open_keyboard_source = lambda name_contains: poison
    daemon = Daemon(
        config,
        platform=platform,
        hidpp_open=lambda name: FakeDevice(),
        connect=lambda cc: FakeConn(),
    )
    daemon._loop = asyncio.get_running_loop()

    await daemon._start_relay_to("macbook")

    await settle(lambda: poison.stopped == 1)
    assert daemon._keyboard_source is None
