"""Pure input logic shared by every platform adapter.

Everything here is stdlib-only and hardware-free, so it runs and tests on
any OS. PointerTracker integrates raw mouse deltas into desktop-bounded
positions, EdgeTrigger turns those positions into edge events, and
HeldKeys gives both sides of the keyboard relay the stuck-key hygiene the
wire protocol requires (docs/architecture.md, "Stuck-key hygiene").

The evdev type/value numbers below mirror the kernel ABI
(include/linux/input-event-codes.h); they are also the on-wire key event
format in periflow.messages, so they are restated locally instead of
importing a platform package.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

__all__ = [
    "EV_KEY",
    "KEY_UP",
    "KEY_DOWN",
    "KEY_REPEAT",
    "LEFT",
    "RIGHT",
    "TOP",
    "BOTTOM",
    "EdgeEvent",
    "EdgeTrigger",
    "HeldKeys",
    "PointerTracker",
]

# evdev key event type and values; the same numbers travel on the wire.
EV_KEY = 0x01
KEY_UP = 0
KEY_DOWN = 1
KEY_REPEAT = 2

# Edge names, matching periflow.config.EDGES and the peer table's edge field.
LEFT = "left"
RIGHT = "right"
TOP = "top"
BOTTOM = "bottom"


def _clamp(value: int, low: int, high: int) -> int:
    return low if value < low else high if value > high else value


class PointerTracker:
    """Integrates raw mouse deltas into a position on a bounded desktop.

    Linux reads the mouse's evdev node without grabbing it, so this model
    is periflow's own view of where the pointer is; it starts at the
    center and clamps to the desktop bounds. Clamping is what makes edge
    detection work: the model pins at the same wall the real cursor pins
    at, so the two agree exactly where it matters, and desktop bounds are
    0 .. width-1 / 0 .. height-1 (the same convention every screen
    coordinate in periflow uses).
    """

    __slots__ = ("width", "height", "_x", "_y")

    def __init__(self, width: int, height: int) -> None:
        if width < 1:
            raise ValueError(f"width must be at least 1, got {width!r}")
        if height < 1:
            raise ValueError(f"height must be at least 1, got {height!r}")
        self.width = width
        self.height = height
        self._x = width // 2
        self._y = height // 2

    @property
    def position(self) -> tuple[int, int]:
        """The current (x, y); the same value the last feed() returned."""
        return (self._x, self._y)

    def set(self, x: int, y: int) -> None:
        """Jump the model to (x, y), clamped: the cursor was warped there.

        Without this the model keeps the position from before a switch, so
        the next exit reports the wrong y to the peer (review item I4).
        """
        self._x = _clamp(int(x), 0, self.width - 1)
        self._y = _clamp(int(y), 0, self.height - 1)

    def feed(self, dx: int, dy: int) -> tuple[int, int]:
        """Apply one raw delta and return the clamped position.

        Deltas that push past a wall are absorbed by the clamp: the
        position never carries "overshoot" with it, so a later inward move
        of n pixels brings the model back exactly n pixels.
        """
        self._x = _clamp(self._x + dx, 0, self.width - 1)
        self._y = _clamp(self._y + dy, 0, self.height - 1)
        return (self._x, self._y)


@dataclass(frozen=True)
class EdgeEvent:
    """The pointer pushed through one desktop edge.

    edge is one of "left", "right", "top", "bottom" (the names in
    periflow.config); x, y is the clamped screen position the push
    happened at, ready for the Switch wire message.
    """

    edge: str
    x: int
    y: int


class EdgeTrigger:
    """Turns absolute pointer positions into edge events.

    Positions arrive one report per mouse event, clamped at the wall:
    PointerTracker clamps on Linux and the OS cursor itself clamps on
    macOS and Windows. Once a pointer is pinned its coordinates can no
    longer move outward, so "keep pushing" is visible only as *reports
    that keep arriving at a pinned position*. Each such report banks one
    pixel of pressure, and an edge fires when its bank reaches
    overshoot_px: overshoot_px counts sustained pinned reports (~0.3 s
    at a 125 Hz mouse), not literal pixels of travel.

    Edge convention: a report is pinned left when x <= 0, right when
    x >= width-1, top when y <= 0, bottom when y >= height-1. Reports are
    normally clamped into those bounds already; out-of-range values are
    simply treated as pinned beyond the wall, and the EdgeEvent payload
    is clamped back into the desktop.

    - A pointer resting at an edge never fires: an idle mouse sends no
      reports, and a bank that goes PRESSURE_TIMEOUT_S without a report
      decays to zero, so a stray nudge cannot fire on stale pressure.
    - Corners are dead zones: within corner_deadzone of a corner the
      adjacent edges bank nothing (OS hot corners stay reachable).
    - Moving off the wall (mid-screen or into a dead zone) drops the bank.
    - Two fires are separated by cooldown_s, measured with the report's
      own `now`; a swallowed fire consumes the bank, so a second fire
      always needs a fresh sustained push.
    - notify_switched() arms the entry grace: until entry_grace_s has
      passed no edge fires, so the position a switch lands on cannot
      immediately switch back through the edge it arrived on.
    """

    #: A bank with no report for this long has decayed: a push is
    #: continuous, so old pressure must not fire on a stray nudge.
    PRESSURE_TIMEOUT_S: float = 0.5

    def __init__(
        self,
        width: int,
        height: int,
        corner_deadzone: int = 16,
        overshoot_px: int = 40,
        cooldown_s: float = 0.3,
        entry_grace_s: float = 0.5,
    ) -> None:
        if width < 1:
            raise ValueError(f"width must be at least 1, got {width!r}")
        if height < 1:
            raise ValueError(f"height must be at least 1, got {height!r}")
        if corner_deadzone < 0:
            raise ValueError(f"corner_deadzone must be >= 0, got {corner_deadzone!r}")
        if overshoot_px < 1:
            raise ValueError(f"overshoot_px must be at least 1, got {overshoot_px!r}")
        if cooldown_s < 0:
            raise ValueError(f"cooldown_s must be >= 0, got {cooldown_s!r}")
        if entry_grace_s < 0:
            raise ValueError(f"entry_grace_s must be >= 0, got {entry_grace_s!r}")
        self._width = width
        self._height = height
        self._dz = corner_deadzone
        self._overshoot_px = overshoot_px
        self._cooldown_s = cooldown_s
        self._entry_grace_s = entry_grace_s
        self._pressure = {LEFT: 0, RIGHT: 0, TOP: 0, BOTTOM: 0}
        self._last_report: dict[str, float | None] = {edge: None for edge in self._pressure}
        self._last_fire: float | None = None
        self._grace_until: float | None = None

    def feed(self, x: int, y: int, now: float, pressure: int = 1) -> EdgeEvent | None:
        """Bank one position report and fire when an edge has had enough.

        `now` is the report's monotonic timestamp; every decay, cooldown
        and grace decision uses it, never wall-clock time. `pressure` is
        what a pinned report banks: 1 where reports keep streaming at a
        pinned position (evdev), more where the platform reports few events
        but knows how far the push went (macOS, see MacPointerFeed).
        """
        if self._grace_until is not None:
            if now < self._grace_until:
                # Just landed from a switch: fire nothing, forget pressure.
                self._drop_pressure()
                return None
            self._grace_until = None

        edge = self._pinned_edge(x, y)
        if edge is None:
            # Mid-screen or in a corner dead zone: the push is over.
            self._drop_pressure()
            return None

        last = self._last_report[edge]
        if last is not None and now - last > self.PRESSURE_TIMEOUT_S:
            self._pressure[edge] = 0  # the previous push ended long ago
        self._last_report[edge] = now
        self._pressure[edge] += max(1, int(pressure))

        if self._pressure[edge] < self._overshoot_px:
            return None

        # Threshold reached. The bank is consumed either way, so a second
        # fire always needs a fresh sustained push.
        self._pressure[edge] = 0
        if self._last_fire is not None and now - self._last_fire < self._cooldown_s:
            return None
        self._last_fire = now
        return EdgeEvent(
            edge=edge,
            x=_clamp(x, 0, self._width - 1),
            y=_clamp(y, 0, self._height - 1),
        )

    def notify_switched(self, now: float) -> None:
        """Tell the trigger a switch just happened; the daemon calls this.

        Arms the entry grace (until now + entry_grace_s no edge fires, so
        the landing position cannot immediately fire back) and drops any
        banked pressure. Call it once per switch, with the same monotonic
        clock the reports carry.
        """
        self._grace_until = now + self._entry_grace_s
        self._drop_pressure()

    def _pinned_edge(self, x: int, y: int) -> str | None:
        """Which wall (x, y) is pinned against, or None if mid-screen or
        inside a corner dead zone.

        Vertical walls are dead within corner_deadzone of the top or
        bottom edge; horizontal walls within corner_deadzone of the left
        or right edge.
        """
        if x <= 0 or x >= self._width - 1:
            if y < self._dz or y >= self._height - self._dz:
                return None
            return LEFT if x <= 0 else RIGHT
        if y <= 0 or y >= self._height - 1:
            if x < self._dz or x >= self._width - self._dz:
                return None
            return TOP if y <= 0 else BOTTOM
        return None

    def _drop_pressure(self) -> None:
        for edge in self._pressure:
            self._pressure[edge] = 0


class HeldKeys:
    """Which keys are currently down, so stopping can release every one.

    The keyboard relay's stuck-key rule (docs/architecture.md,
    "Stuck-key hygiene"): whichever side stops - the source because the
    relay ended, the sink because it received kb_stop - must emit or
    inject key-up for every key still held. Both adapters keep one of
    these: note() every (t, c, v) event as it passes through, and
    release_all() on stop.

    Only EV_KEY events change state; EV_SYN/EV_MSC/... are ignored, and
    repeats (v == KEY_REPEAT) hold nothing new either.
    """

    def __init__(self) -> None:
        self._codes: set[int] = set()

    def note(self, t: int, c: int, v: int) -> None:
        """Record one (type, code, value) event as it passes through."""
        if t != EV_KEY:
            return
        if v == KEY_DOWN:
            self._codes.add(c)
        elif v == KEY_UP:
            self._codes.discard(c)

    @property
    def held(self) -> tuple[tuple[int, int], ...]:
        """The (EV_KEY, code) pairs currently down, sorted by code."""
        return tuple((EV_KEY, code) for code in sorted(self._codes))

    def release_all(self, emit: Callable[[int, int, int], None]) -> tuple[tuple[int, int], ...]:
        """Emit key-up for every held key through `emit`; clear the set.

        Returns the (EV_KEY, code) pairs that were released, in the order
        they were emitted.
        """
        released = sorted(self._codes)
        for code in released:
            emit(EV_KEY, code, KEY_UP)
        self._codes.clear()
        return tuple((EV_KEY, code) for code in released)
