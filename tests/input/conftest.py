"""Shared fakes for the Linux input adapter tests.

No evdev, no devices, no root: the adapters load their evdev module
through LinuxPlatform's tiny wrapper methods, so a fake module here
covers every native interaction.
"""
from __future__ import annotations

import threading
from collections import namedtuple

import pytest

_AbsInfo = namedtuple("AbsInfo", "value min max fuzz flat resolution")


class InputEvent:
    """One evdev-style report event."""

    __slots__ = ("type", "code", "value")

    def __init__(self, type: int, code: int, value: int) -> None:
        self.type = type
        self.code = code
        self.value = value


class FakeInputDevice:
    """An InputDevice whose read_loop replays scripted events, then blocks
    until close() (like a blocking fd read that stop() ends)."""

    def __init__(self, path, name, events, caps, log):
        self.path = path
        self.name = name
        self._events = list(events)
        self._caps = dict(caps)
        self.log = log
        self.grabs = 0
        self.ungrabs = 0
        self.closes = 0
        self._closed = threading.Event()

    def grab(self):
        self.grabs += 1
        self.log.append((self.path, "grab"))

    def ungrab(self):
        self.ungrabs += 1
        self.log.append((self.path, "ungrab"))

    def close(self):
        self.closes += 1
        self.log.append((self.path, "close"))
        self._closed.set()

    def read_loop(self):
        for event in self._events:
            yield event
        # block like a real read; stop() closes us and the loop ends
        self._closed.wait(timeout=30)

    def capabilities(self):
        return dict(self._caps)


class FakeUInput:
    """A UInput that records writes, SYNs and close, with a log so tests
    can assert ordering (key-ups before close)."""

    def __init__(self, events, name, log):
        self.events = events
        self.name = name
        self.log = log
        self.writes = []
        self.syns = 0
        self.closed = False

    def write(self, t, c, v):
        self.writes.append((t, c, v))
        self.log.append(("uinput-write", t, c, v))

    def syn(self):
        self.syns += 1
        self.log.append(("uinput-syn",))

    def close(self):
        self.closed = True
        self.log.append(("uinput-close",))


class FakeEvdev:
    """Stands in for the evdev module the platform loads lazily."""

    def __init__(self):
        self.specs = {}
        self.opened = []
        self.uinputs = []

    def add_device(self, path, name, events=(), caps=None, log=None):
        """Register a device spec; each InputDevice(path) gets a fresh copy
        of the events, so a stopped feed or source can start again."""
        self.specs[path] = {
            "name": name,
            "events": list(events),
            "caps": dict(caps or {}),
            "log": log if log is not None else [],
        }

    def list_devices(self):
        return sorted(self.specs)

    def InputDevice(self, path):
        spec = self.specs[path]
        device = FakeInputDevice(
            path, spec["name"], spec["events"], spec["caps"], spec["log"]
        )
        self.opened.append(device)
        return device

    def UInput(self, events=None, name="fake-uinput", **kwargs):
        # evdev 2.0 signature: axis ranges ride inside `events` as
        # (code, AbsInfo) tuples; there is no absinfo kwarg.
        uinput = FakeUInput(events, name, log=[])
        self.uinputs.append(uinput)
        return uinput

    AbsInfo = _AbsInfo


@pytest.fixture
def fake_evdev():
    return FakeEvdev()


@pytest.fixture
def make_event():
    """Factory for evdev-style (type, code, value) report events."""

    def make(type, code, value):
        return InputEvent(type, code, value)

    return make
