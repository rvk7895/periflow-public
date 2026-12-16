"""EvdevPointerFeed: ungrabbed mouse node -> PointerTracker -> positions."""
from __future__ import annotations

import threading
import time

import pytest

import periflow.input.linux as linux
from periflow.input.linux import (
    EV_REL,
    EV_SYN,
    REL_X,
    REL_Y,
    SYN_REPORT,
    LinuxPlatform,
)

REL_WHEEL = 0x08  # kernel ABI; any REL code but X/Y must be ignored


def _batch(make_event, dx: int, dy: int = 0):
    """One SYN_REPORT group with the given deltas."""
    return [
        make_event(EV_REL, REL_X, dx),
        make_event(EV_REL, REL_Y, dy),
        make_event(EV_SYN, SYN_REPORT, 0),
    ]


def _wait_until(predicate, timeout_s: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def test_reports_tracker_positions_with_monotonic_time(fake_evdev, make_event):
    events = [
        make_event(EV_REL, REL_X, -10), make_event(EV_REL, REL_Y, 0), make_event(EV_SYN, SYN_REPORT, 0),
        make_event(EV_REL, REL_X, 0), make_event(EV_REL, REL_Y, -20), make_event(EV_SYN, SYN_REPORT, 0),
        make_event(EV_REL, REL_X, 500), make_event(EV_REL, REL_Y, 500), make_event(EV_SYN, SYN_REPORT, 0),
    ]
    fake_evdev.add_device("/dev/input/event9", "Logitech MX Master 3", events=events)
    platform = LinuxPlatform(evdev=fake_evdev)
    feed = platform.open_pointer_feed("MX Master 3", 200, 100)  # starts at (100, 50)

    started = time.monotonic()
    seen = []
    got = threading.Event()

    def on_position(x, y, t):
        seen.append((x, y, t))
        if len(seen) == 3:
            got.set()

    feed.start(on_position)
    assert got.wait(timeout=5), f"expected 3 positions, saw {seen}"
    feed.stop()

    assert [(x, y) for x, y, _ in seen] == [(90, 50), (90, 30), (199, 99)]
    assert all(isinstance(t, float) and t >= started for _, _, t in seen)
    # the whole point of the feed: the compositor keeps its copy, so the
    # mouse node is never grabbed
    assert all(device.grabs == 0 for device in fake_evdev.opened)


def test_finds_the_matching_node_and_closes_the_rest(fake_evdev):
    fake_evdev.add_device("/dev/input/event0", "MonsGeek M1W")
    fake_evdev.add_device("/dev/input/event9", "Logitech MX Master 3")
    feed = LinuxPlatform(evdev=fake_evdev).open_pointer_feed("mx master 3", 100, 100)

    feed.start(lambda *a: None)  # case-insensitive substring match
    # the reader thread opens the nodes itself now
    assert _wait_until(lambda: len(fake_evdev.opened) == 2)
    keyboard, mouse = fake_evdev.opened[0], fake_evdev.opened[-1]
    assert keyboard.path == "/dev/input/event0"
    assert keyboard.closes == 1  # looked at, not kept
    assert mouse.path == "/dev/input/event9"
    feed.stop()
    # stop() closes the node, and the reader's own exit closes it again
    # (the second close hits an already-dead fd on real evdev)
    assert mouse.closes >= 1


def test_waits_when_the_mouse_is_absent_at_start(fake_evdev, make_event, monkeypatch):
    """Field regression: the feed used to open the mouse node inside
    start(), so a daemon restarted while the mouse sat with a peer died
    with LookupError before it could ever serve a wire. A missing node is
    a state to wait in, not an error to die on."""
    monkeypatch.setattr(linux, "_RESCAN_INTERVAL_S", 0.02)
    feed = LinuxPlatform(evdev=fake_evdev).open_pointer_feed("MX Master", 100, 100)

    seen = []
    got = threading.Event()

    def on_position(x, y, t):
        seen.append((x, y))
        got.set()

    feed.start(on_position)
    try:
        assert not got.wait(timeout=0.1), "no device is registered yet"
        # the mouse shows up (the daemon was simply started before it)
        fake_evdev.add_device(
            "/dev/input/event5", "Logitech MX Master 3", events=_batch(make_event, dx=10)
        )
        assert got.wait(timeout=5), "the feed never picked the mouse up"
        assert seen == [(60, 50)]
    finally:
        feed.stop()


def test_survives_the_mouse_leaving_and_coming_back_on_a_new_node(
    fake_evdev, make_event, monkeypatch
):
    """Field regression (mac#8): a Bluetooth mouse that hops to a peer
    takes its evdev node with it (ENODEV, node gone) and usually returns
    renumbered. A feed that opened the node once never reopened it, so
    every Linux -> peer switch after the first silently did nothing."""
    monkeypatch.setattr(linux, "_RESCAN_INTERVAL_S", 0.02)
    fake_evdev.add_device(
        "/dev/input/event9", "Logitech MX Master 3", events=_batch(make_event, dx=10)
    )
    feed = LinuxPlatform(evdev=fake_evdev).open_pointer_feed("MX Master", 100, 100)

    seen = []
    got_first = threading.Event()
    got_second = threading.Event()

    def on_position(x, y, t):
        seen.append((x, y))
        if len(seen) == 1:
            got_first.set()
        if len(seen) == 2:
            got_second.set()

    feed.start(on_position)
    assert got_first.wait(timeout=5), "the first batch never arrived"
    assert seen == [(60, 50)]

    # the mouse hops away: its node disappears and the parked read dies
    del fake_evdev.specs["/dev/input/event9"]
    fake_evdev.opened[-1].close()  # like the ENODEV of a vanished node
    # it comes back on a brand-new node number, as BT reconnection does
    fake_evdev.add_device(
        "/dev/input/event12", "Logitech MX Master 3", events=_batch(make_event, dx=10)
    )

    assert got_second.wait(timeout=5), f"the feed never reconnected; saw {seen}"
    feed.stop()

    assert seen == [(60, 50), (70, 50)]  # the tracker carried over, as it should
    assert "/dev/input/event12" in [device.path for device in fake_evdev.opened]
    # the one invariant that must never change: no grab, ever
    assert all(device.grabs == 0 for device in fake_evdev.opened)


def test_wheel_only_reports_do_not_move_the_model(fake_evdev, make_event):
    events = [make_event(EV_REL, REL_WHEEL, 1), make_event(EV_SYN, SYN_REPORT, 0)]
    fake_evdev.add_device("/dev/input/event9", "Logitech MX Master 3", events=events)
    feed = LinuxPlatform(evdev=fake_evdev).open_pointer_feed("MX Master", 100, 100)

    got = threading.Event()
    feed.start(lambda *a: got.set())
    try:
        assert not got.wait(timeout=0.3), "scrolling must not produce positions"
    finally:
        feed.stop()


def test_survives_a_raising_callback(fake_evdev, make_event):
    events = [
        make_event(EV_REL, REL_X, 1), make_event(EV_SYN, SYN_REPORT, 0),
        make_event(EV_REL, REL_X, 1), make_event(EV_SYN, SYN_REPORT, 0),
    ]
    fake_evdev.add_device("/dev/input/event9", "Logitech MX Master 3", events=events)
    feed = LinuxPlatform(evdev=fake_evdev).open_pointer_feed("MX Master", 100, 100)

    calls = []
    done = threading.Event()

    def on_position(x, y, t):
        calls.append((x, y))
        if len(calls) == 1:
            raise ValueError("daemon bug")
        if len(calls) == 2:
            done.set()

    feed.start(on_position)
    assert done.wait(timeout=5), f"a raising callback killed the feed after {calls}"
    feed.stop()
    assert calls == [(51, 50), (52, 50)]


def test_start_twice_raises(fake_evdev):
    fake_evdev.add_device("/dev/input/event9", "Logitech MX Master 3")
    feed = LinuxPlatform(evdev=fake_evdev).open_pointer_feed("MX Master", 100, 100)
    feed.start(lambda *a: None)
    with pytest.raises(RuntimeError, match="already started"):
        feed.start(lambda *a: None)
    feed.stop()


def test_stop_is_idempotent_and_the_feed_restarts(fake_evdev, make_event):
    events = [make_event(EV_REL, REL_X, 1), make_event(EV_SYN, SYN_REPORT, 0)]
    fake_evdev.add_device("/dev/input/event9", "Logitech MX Master 3", events=events)
    feed = LinuxPlatform(evdev=fake_evdev).open_pointer_feed("MX Master", 100, 100)

    seen = []
    first = threading.Event()

    def on_position(x, y, t):
        seen.append((x, y))
        first.set()

    feed.start(on_position)
    assert first.wait(timeout=5)
    feed.stop()
    feed.stop()  # idempotent

    second = threading.Event()
    feed.start(lambda *a: second.set())  # replays the same scripted events
    assert second.wait(timeout=5)
    feed.stop()
    assert seen == [(51, 50)]


def test_stop_before_start_is_a_noop(fake_evdev):
    feed = LinuxPlatform(evdev=fake_evdev).open_pointer_feed("MX Master", 100, 100)
    feed.stop()  # must not raise
