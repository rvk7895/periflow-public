"""EvdevKeySource: grab, stream every event, release held keys on stop."""
from __future__ import annotations

import threading
import time

import pytest

from periflow.input.linux import EV_SYN, SYN_REPORT, LinuxPlatform

EV_KEY = 0x01
EV_MSC = 0x04
KEY_A = 30
KEY_S = 31
MSC_SCAN = 4


def _events(make_event, spec):
    """Flatten [(type, code, value), ...] into an event list with SYNs."""
    events = []
    for type_, code, value in spec:
        events.append(make_event(type_, code, value))
        events.append(make_event(EV_SYN, SYN_REPORT, 0))
    return events


def test_grabs_streams_and_reports_caps(fake_evdev, make_event):
    events = _events(
        make_event,
        [(EV_KEY, KEY_A, 1), (EV_MSC, MSC_SCAN, KEY_A), (EV_KEY, KEY_A, 0)],
    )
    caps = {EV_KEY: [KEY_A, KEY_S], EV_MSC: [MSC_SCAN], EV_SYN: [0, 1, 2]}
    fake_evdev.add_device("/dev/input/event4", "MonsGeek M1W", events=events, caps=caps)
    source = LinuxPlatform(evdev=fake_evdev).open_keyboard_source("MonsGeek")

    got = threading.Event()
    seen = []

    def on_event(key):
        seen.append(key)
        if len(seen) == 3:
            got.set()

    source.start(on_event)
    assert got.wait(timeout=5), f"expected 3 key events, saw {seen}"
    # EV_SYN is the evdev batching artifact: never delivered
    assert [(k.t, k.c, k.v) for k in seen] == [
        (EV_KEY, KEY_A, 1),
        (EV_MSC, MSC_SCAN, KEY_A),
        (EV_KEY, KEY_A, 0),
    ]
    assert source.caps() == ((EV_KEY, KEY_A), (EV_KEY, KEY_S), (EV_MSC, MSC_SCAN))

    source.stop()
    device = fake_evdev.opened[-1]
    assert device.grabs == 1  # EVIOCGRAB
    assert device.ungrabs == 1
    assert device.closes == 1


def test_caps_requires_start(fake_evdev):
    source = LinuxPlatform(evdev=fake_evdev).open_keyboard_source("MonsGeek")
    with pytest.raises(RuntimeError, match="start"):
        source.caps()


def test_stop_emits_keyups_before_releasing_the_grab(fake_evdev, make_event):
    path = "/dev/input/event4"
    log = []
    events = _events(make_event, [(EV_KEY, KEY_A, 1), (EV_KEY, KEY_S, 1)])
    fake_evdev.add_device(path, "MonsGeek M1W", events=events, log=log)
    source = LinuxPlatform(evdev=fake_evdev).open_keyboard_source("MonsGeek")

    got = threading.Event()

    def on_event(key):
        log.append(("cb", key.t, key.c, key.v))
        downs = [e for e in log if e[0] == "cb" and e[3] == 1]
        if len(downs) == 2:
            got.set()

    source.start(on_event)
    assert got.wait(timeout=5), f"expected both key-downs, log={log}"
    source.stop()

    ups = [e for e in log if e[0] == "cb" and e[3] == 0]
    assert sorted(e[2] for e in ups) == [KEY_A, KEY_S]
    ungrab_at = log.index((path, "ungrab"))
    for up in ups:
        # key-ups reach the peer before the grab goes
        assert log.index(up) < ungrab_at, f"key-up {up} after the ungrab; log={log}"
    assert log.index((path, "close")) > ungrab_at


def test_stop_is_idempotent_and_the_source_restarts(fake_evdev, make_event):
    events = _events(make_event, [(EV_KEY, KEY_A, 1), (EV_KEY, KEY_A, 0)])
    fake_evdev.add_device("/dev/input/event4", "MonsGeek M1W", events=events)
    source = LinuxPlatform(evdev=fake_evdev).open_keyboard_source("MonsGeek")

    first = threading.Event()

    def on_event1(key):
        first.set()

    source.start(on_event1)
    assert first.wait(timeout=5)
    source.stop()
    source.stop()  # idempotent

    second = threading.Event()
    source.start(lambda key: second.set())  # fresh device replays the events
    assert second.wait(timeout=5)
    source.stop()


def test_start_twice_raises(fake_evdev):
    fake_evdev.add_device("/dev/input/event4", "MonsGeek M1W")
    source = LinuxPlatform(evdev=fake_evdev).open_keyboard_source("MonsGeek")
    source.start(lambda key: None)
    with pytest.raises(RuntimeError, match="already started"):
        source.start(lambda key: None)
    source.stop()


def test_name_match_is_case_insensitive(fake_evdev):
    fake_evdev.add_device("/dev/input/event4", "monsgeek M1W")
    source = LinuxPlatform(evdev=fake_evdev).open_keyboard_source("MonsGeek")
    source.start(lambda key: None)
    source.stop()


def test_no_matching_device_raises_with_candidates(fake_evdev):
    fake_evdev.add_device("/dev/input/event4", "MonsGeek M1W")
    source = LinuxPlatform(evdev=fake_evdev).open_keyboard_source("Keychron")
    with pytest.raises(LookupError, match="Keychron.*MonsGeek M1W"):
        source.start(lambda key: None)


def test_caps_normalizes_evdev2_abs_tuples(fake_evdev):
    """Field regression: evdev 2.0's capabilities() returns ABS axes as
    (code, AbsInfo) tuples, which crashed caps reading with TypeError after
    the keyboard was already grabbed, so the peer never received KbStart."""
    from periflow.input.linux import ABS_X, EV_ABS

    fake_evdev.add_device(
        "/dev/input/event7",
        "ROYUAN MonsGeek Keyboard",
        caps={
            EV_KEY: [KEY_A, KEY_S],
            EV_ABS: [(ABS_X, fake_evdev.AbsInfo(0, 0, 255, 0, 0, 0))],
        },
    )
    source = LinuxPlatform(evdev=fake_evdev).open_keyboard_source("MonsGeek")

    source.start(lambda key: None)
    caps = source.caps()

    assert (EV_ABS, ABS_X) in caps  # the code survived, the AbsInfo was dropped
    assert (EV_KEY, KEY_A) in caps
    assert all(not isinstance(code, tuple) for _, code in caps)
    source.stop()


def test_multi_node_keyboard_is_grabbed_as_a_whole(fake_evdev):
    """Field regression: the MonsGeek M1W splits its keys across several
    /dev/input/event* nodes sharing one name, and the first in sorted order
    (event23) carries a single ABS axis and no keys at all. The source must
    grab every matching node and report the union of their caps."""
    from periflow.input.linux import ABS_X, EV_ABS

    fake_evdev.add_device(
        "/dev/input/event23",
        "ROYUAN MonsGeek Keyboard",
        caps={EV_ABS: [(ABS_X, fake_evdev.AbsInfo(0, 0, 255, 0, 0, 0))]},
    )
    fake_evdev.add_device(
        "/dev/input/event3",
        "ROYUAN MonsGeek Keyboard",
        caps={EV_KEY: [KEY_A, KEY_S]},
    )
    platform = LinuxPlatform(evdev=fake_evdev)
    source = platform.open_keyboard_source("MonsGeek")

    source.start(lambda key: None)

    monsgeek = [d for d in fake_evdev.opened if "MonsGeek" in d.name]
    assert len(monsgeek) == 2
    assert all(device.grabs == 1 for device in monsgeek)
    assert set(source.caps()) == {
        (EV_ABS, ABS_X),
        (EV_KEY, KEY_A),
        (EV_KEY, KEY_S),
    }

    source.stop()
    assert all(device.ungrabs == 1 and device.closes == 1 for device in monsgeek)


def test_name_matcher_accepts_both_usb_and_bluetooth_names(fake_evdev):
    """Field regression: the M1W is 'ROYUAN MonsGeek Keyboard' over USB
    and 'RongYuan Corp. Keyboard' over Bluetooth. One needle lost the
    keyboard the moment it went wireless (LookupError at relay start);
    with a list, whichever transport it is on matches."""
    matcher = ["MonsGeek", "RongYuan"]
    platform = LinuxPlatform(evdev=fake_evdev)

    fake_evdev.add_device("/dev/input/event3", "ROYUAN MonsGeek Keyboard")
    usb = platform.open_keyboard_source(matcher)
    usb.start(lambda key: None)
    assert {d.name for d in fake_evdev.opened if d.grabs} == {"ROYUAN MonsGeek Keyboard"}
    usb.stop()

    fake_evdev.specs.clear()
    fake_evdev.opened.clear()
    fake_evdev.add_device("/dev/input/event2", "RongYuan Corp.   Keyboard")
    bt = platform.open_keyboard_source(matcher)
    bt.start(lambda key: None)
    assert {d.name for d in fake_evdev.opened if d.grabs} == {"RongYuan Corp.   Keyboard"}
    bt.stop()


def test_stop_joins_readers_within_one_deadline(fake_evdev, monkeypatch):
    """Field regression (mac#7): closing an fd does not wake a thread
    already blocked in read() - the kernel keeps that syscall parked - so
    joining six M1W readers with a timeout each measured ~12 s on the
    return trip, past the peer's 2 s SwitchAck deadline. One shared
    deadline must bound the whole stop, whatever the readers do."""
    import periflow.input.linux as linux

    monkeypatch.setattr(linux, "_JOIN_TIMEOUT_S", 0.1)

    original_open = fake_evdev.InputDevice
    wedges = []

    def open_parked(path):
        device = original_open(path)
        wedge = threading.Event()

        def parked_read():
            wedge.wait(timeout=10)
            return iter(())

        device.read_loop = parked_read
        wedges.append(wedge)
        return device

    fake_evdev.InputDevice = open_parked
    for n in range(3):
        fake_evdev.add_device(f"/dev/input/event{n}", "MonsGeek M1W")
    source = LinuxPlatform(evdev=fake_evdev).open_keyboard_source("MonsGeek")
    source.start(lambda key: None)

    started = time.monotonic()
    source.stop()
    elapsed = time.monotonic() - started

    # 3 readers x 0.1 s each (the old code) would take ~0.3 s; the shared
    # deadline is one 0.1 s budget for all of them.
    assert elapsed < 0.2, f"stop() took {elapsed:.2f}s; joins are summing again"
    # the grab still went back to the OS even while readers stayed parked
    assert all(device.ungrabs == 1 for device in fake_evdev.opened)

    for wedge in wedges:  # let the parked readers exit cleanly
        wedge.set()
