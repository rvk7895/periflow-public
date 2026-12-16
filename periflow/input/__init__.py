"""Input capture and injection seam. Coordinator-owned: workers never edit
this file. The platform modules (linux.py, macos.py, windows.py) implement
the protocols below; get_platform() picks one at runtime.

Key codes on the wire
---------------------
The daemon and the KbEvent wire message use Linux evdev codes
(type, code, value). Linux injects them directly. macOS and Windows map
them to their native injection APIs in periflow/input/keymaps.py. The
mapping tables are data; cover at least the ANSI letter/digit block,
modifiers, arrows, F1-F12, and the common consumer keys.

Pointer tracking
----------------
Edge detection runs on a model fed with absolute positions:

  - Linux: a background thread reads the mouse's evdev node WITHOUT
    grabbing it (the compositor keeps its copy of events, so this works on
    X11 and every Wayland compositor), integrates deltas in
    core.PointerTracker, and reports positions.
  - macOS: a CGEventTap reports real positions (needs Accessibility
    permission, same as Flow's own agent).
  - Windows: a WH_MOUSE_LL hook reports positions.

core.EdgeTrigger turns positions into edge events: the pointer must be
pinned against an edge and keep pushing for `overshoot_px` of accumulated
motion, corners within `corner_deadzone` never trigger, and there is a
cooldown plus an entry grace right after a switch so the landing position
on the entry edge does not immediately switch back.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Callable, Protocol


@dataclass(frozen=True)
class KeyEvent:
    """One input event in evdev terms: type, code, value."""

    t: int  # 1=EV_KEY, 2=EV_REL, 4=EV_MSC
    c: int
    v: int


class KeySource(Protocol):
    """The locally attached keyboard, grabbed away from the OS."""

    def start(self, on_event: Callable[[KeyEvent], None]) -> None:
        """Grab the device; every event goes to on_event only."""
        ...

    def stop(self) -> None:
        """Release the grab. Must first emit key-up for every held key."""
        ...

    def caps(self) -> tuple[tuple[int, int], ...]:
        """(type, code) pairs the device can emit, sent in KbStart."""
        ...


class KeySink(Protocol):
    """Injection of relayed keyboard events on the peer."""

    def start(self, caps: tuple[tuple[int, int], ...]) -> None:
        """Create the virtual keyboard able to emit every cap in `caps`."""
        ...

    def key_event(self, ev: KeyEvent) -> None: ...

    def stop(self) -> None:
        """Tear down. Must first inject key-up for every held key."""
        ...


class PointerFeed(Protocol):
    """Absolute pointer positions of the flow mouse."""

    def start(self, on_position: Callable[[int, int, float], None]) -> None:
        """Begin reporting (x, y, monotonic_time) samples."""
        ...

    def stop(self) -> None: ...


class Platform(Protocol):
    """Everything the daemon needs from the operating system."""

    def open_pointer_feed(
        self, mouse_name_contains: str | list[str], width: int, height: int
    ) -> PointerFeed: ...

    def open_keyboard_source(self, keyboard_name_contains: str | list[str]) -> KeySource: ...
    def open_key_sink(self) -> KeySink: ...
    def warp_pointer(self, x: int, y: int) -> None:
        """Move the local cursor to (x, y) so a switch lands naturally."""
        ...


def get_platform() -> Platform:
    """Return the platform module for the current OS.

    Imports are lazy so that every module parses and the pure logic tests
    run on any OS; a missing optional dependency must raise a clear error
    naming the pip extra to install.
    """
    name = sys.platform
    if name.startswith("linux"):
        from periflow.input import linux as module
    elif name == "darwin":
        from periflow.input import macos as module
    elif name in ("win32", "cygwin"):
        from periflow.input import windows as module
    else:
        raise NotImplementedError(f"periflow does not support {name!r} yet")
    return module.get_platform()
