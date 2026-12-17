"""macOS input adapters: CGEventTap sources, CGEventPost sink, cursor warp.

Layout discipline: everything above the "native calls" line is pure
logic with no pyobjc import, unit-tested from tests/macwin/ on any OS;
every Quartz/AppKit call lives in a small named function after it, so
this module still imports on Linux, where pyobjc cannot be installed.

Accessibility: both event taps need the periflow process granted
Accessibility; the grant steps are in docs/platform-notes.md. Two
platform facts the adapters inherit, also noted there:

- The taps are global: every pointing device drives the pointer feed and
  every keyboard is grabbed, so the name filters of the Platform seam
  cannot select one device here (true of every software KVM on macOS).
- The keyboard grab is the callback returning None: while the source is
  started the OS never sees keyboard events.
"""
from __future__ import annotations

import logging
import threading
import time

from periflow.input import KeyEvent
from periflow.input import keymaps
from periflow.messages import EV_KEY

log = logging.getLogger(__name__)

MAC_INSTALL_HINT = (
    "uv pip install pyobjc-framework-Quartz pyobjc-framework-Cocoa hidapi"
)

# CG event types (HIToolbox CGEvent.h / NSEvent.h) the taps watch.
_ET_KEY_DOWN = 10        # kCGEventKeyDown
_ET_KEY_UP = 11          # kCGEventKeyUp
_ET_FLAGS_CHANGED = 12   # kCGEventFlagsChanged
_ET_MEDIA = 14           # NSEventTypeSystemDefined: media keys ride these
_TAP_DISABLED_BY_TIMEOUT = 0xFFFFFFFE     # kCGEventTapDisabledByTimeout
_TAP_DISABLED_BY_USER_INPUT = 0xFFFFFFFF  # kCGEventTapDisabledByUserInput
_ET_MOUSE_MOVED = 5      # kCGEventMouseMoved
_ET_LEFT_DRAGGED = 6     # kCGEventLeftMouseDragged
_ET_RIGHT_DRAGGED = 7    # kCGEventRightMouseDragged
_ET_OTHER_DRAGGED = 27   # kCGEventOtherMouseDragged

_KEY_TAP_MASK = (
    (1 << _ET_KEY_DOWN)
    | (1 << _ET_KEY_UP)
    | (1 << _ET_FLAGS_CHANGED)
    | (1 << _ET_MEDIA)
)
_POINTER_TAP_MASK = (
    (1 << _ET_MOUSE_MOVED)
    | (1 << _ET_LEFT_DRAGGED)
    | (1 << _ET_RIGHT_DRAGGED)
    | (1 << _ET_OTHER_DRAGGED)
)


# ---------------------------------------------------------------------------
# Pure logic (no native imports below this comment until "native calls").
# ---------------------------------------------------------------------------
def mac_translate_key_event(
    etype: int, keycode: int, flags: int, media_data1: int, held: keymaps.HeldKeys
) -> KeyEvent | None:
    """One tapped event -> the evdev KeyEvent to relay, updating `held`.

    keycode/flags matter for keyDown/keyUp/flagsChanged; media_data1 (the
    NSEvent data1 word) only for NSSystemDefined media events. Returns None
    when the event carries nothing we can translate.
    """
    if etype in (_ET_KEY_DOWN, _ET_KEY_UP):
        code = keymaps.MAC_TO_EVDEV.get(keycode)
        if code is None:
            return None
        value = 1 if etype == _ET_KEY_DOWN else 0
        # The OS does not separate autorepeat from the first press; the
        # peer's own repeat logic handles repeated presses.
    elif etype == _ET_FLAGS_CHANGED:
        pair = keymaps.mac_modifier_event(keycode, flags)
        if pair is None:
            return None
        code, value = pair
    elif etype == _ET_MEDIA:
        pair = keymaps.mac_media_event(media_data1)
        if pair is None:
            return None
        code, value = pair
    else:
        return None
    held.note(code, value)
    return KeyEvent(EV_KEY, code, value)


def mac_key_tap_dispatch(
    active: bool,
    etype: int,
    keycode: int,
    flags: int,
    media_data1: int,
    held: keymaps.HeldKeys,
    on_event,
) -> bool:
    """The keyboard tap decision: relay what we can, and decide suppression.

    Returns True when the tap callback must return None so the OS never
    sees the event. While inactive the tap is transparent: no delivery, no
    suppression. While active every keyboard event is suppressed -- the
    grab is total -- even ones we cannot translate.
    """
    if not active:
        return False
    event = mac_translate_key_event(etype, keycode, flags, media_data1, held)
    if event is not None and on_event is not None:
        on_event(event)
    return True


def mac_keycode_for(code: int) -> tuple[bool, int] | None:
    """evdev code -> (is_media_key, native code) for the sink, or None.

    Media keys return their NX_KEYTYPE value and post through the
    NSSystemDefined path instead of a keystroke.
    """
    if code in keymaps.MAC_CONSUMER_CODES:
        return True, keymaps.EVDEV_TO_MAC[code]
    if code in keymaps.EVDEV_TO_MAC:
        return False, keymaps.EVDEV_TO_MAC[code]
    return None


def mac_caps() -> tuple[tuple[int, int], ...]:
    """caps() for the keyboard source: every (EV_KEY, code) the keymap covers."""
    return keymaps.caps_for(keymaps.EVDEV_TO_MAC)


# ---------------------------------------------------------------------------
# Native calls. Each is small, named, and imported lazily.
# ---------------------------------------------------------------------------
def _quartz():
    """The Quartz bindings (pyobjc-framework-Quartz), lazily."""
    try:
        import Quartz
    except ImportError as exc:
        raise RuntimeError(
            f"periflow needs pyobjc on macOS; install it with `{MAC_INSTALL_HINT}`"
        ) from exc
    return Quartz


def _appkit():
    """The AppKit bindings (pyobjc-framework-Cocoa), lazily."""
    try:
        import AppKit
    except ImportError as exc:
        raise RuntimeError(
            f"periflow needs pyobjc on macOS; install it with `{MAC_INSTALL_HINT}`"
        ) from exc
    return AppKit


class _EventTap:
    """One CGEventTap on its own thread, pumped by a CFRunLoop.

    start() blocks until the tap is live and raises a RuntimeError naming
    the Accessibility grant when CGEventTapCreate refuses us. stop()
    stops the loop; the tap thread then detaches the tap.
    """

    def __init__(self, name: str, mask: int, handler) -> None:
        self._name = name
        self._mask = mask
        self._handler = handler  # handler(quartz, event) -> event or None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._error: str | None = None
        self._quartz = None
        self._tap = None
        self._source = None
        self._loop = None

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._run, name=f"periflow-{self._name}-tap", daemon=True
        )
        self._thread.start()
        self._ready.wait()
        if self._error:
            raise RuntimeError(self._error)

    def _run(self) -> None:
        quartz = self._quartz = _quartz()
        try:
            # kCGSessionEventTap: session-level tap, the standard point for
            # Flow-style listeners; kCGEventTapOptionDefault lets the
            # callback suppress by returning None.
            self._tap = quartz.CGEventTapCreate(
                quartz.kCGSessionEventTap,
                quartz.kCGHeadInsertEventTap,
                quartz.kCGEventTapOptionDefault,
                self._mask,
                self._callback,
                None,
            )
            if self._tap is None:
                self._error = (
                    "CGEventTapCreate returned None: grant the periflow process "
                    "Accessibility (System Settings > Privacy & Security > "
                    "Accessibility), then restart it; see docs/platform-notes.md"
                )
                return
            self._source = quartz.CFMachPortCreateRunLoopSource(None, self._tap, 0)
            loop = quartz.CFRunLoopGetCurrent()
            quartz.CFRunLoopAddSource(loop, self._source, quartz.kCFRunLoopCommonModes)
            quartz.CGEventTapEnable(self._tap, True)
            self._loop = loop
        finally:
            self._ready.set()
        quartz.CFRunLoopRun()
        # The loop is stopping: take the tap down on its own thread.
        quartz.CGEventTapEnable(self._tap, False)
        quartz.CFRunLoopRemoveSource(self._loop, self._source, quartz.kCFRunLoopCommonModes)

    def _callback(self, proxy, etype, event, refcon):
        if etype in (_TAP_DISABLED_BY_TIMEOUT, _TAP_DISABLED_BY_USER_INPUT):
            # macOS turns a slow tap off and never back on by itself: without
            # this the grab or edge detection would silently end for good.
            log.warning("%s event tap was disabled (0x%X); re-enabling", self._name, etype)
            self._quartz.CGEventTapEnable(self._tap, True)
            return event
        return self._handler(self._quartz, event)

    def stop(self) -> None:
        if self._loop is not None:
            self._quartz.CFRunLoopStop(self._loop)
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        self._thread = None


def _media_event_data1(event) -> int | None:
    """data1 word of a media-key NSSystemDefined CGEvent, None when not one.

    Not 0: keytype 0 is NX_KEYTYPE_SOUND_UP, so 0 would read as volume-up.
    """
    ns_event = _appkit().NSEvent.eventWithCGEvent_(event)
    if ns_event is None or ns_event.type() != _ET_MEDIA or ns_event.subtype() != 8:
        return None
    return ns_event.data1()


def _post_cg_key(keycode: int, down: bool) -> None:
    """Post one keystroke at the HID event tap level."""
    quartz = _quartz()
    event = quartz.CGEventCreateKeyboardEvent(None, keycode, down)
    quartz.CGEventPost(quartz.kCGHIDEventTap, event)


def _post_media_key(keytype: int, down: bool) -> None:
    """Post one consumer key as an NSSystemDefined event.

    Media keys are not CGKeyCodes: they ride an AppKit system-defined
    event whose data1 word carries the NX_KEYTYPE constant and the key
    state (keymaps.mac_media_data1). The data1 layout is
    community-documented rather than in a public header; flagged for
    hardware verification in docs/platform-notes.md.
    """
    appkit = _appkit()
    quartz = _quartz()
    data1 = keymaps.mac_media_data1(keytype, down)
    ns_event = (
        appkit.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
            _ET_MEDIA, (0, 0), 0x100, 0, 0, None, 8, data1, -1
        )
    )
    quartz.CGEventPost(quartz.kCGHIDEventTap, ns_event.CGEvent())


def _post_key_or_media(is_media: bool, native_code: int, down: bool) -> None:
    """Send one translated key through its posting path."""
    if is_media:
        _post_media_key(native_code, down)
    else:
        _post_cg_key(native_code, down)


def _warp_mouse(x: int, y: int) -> None:
    """Move the cursor in global display coordinates (origin top-left)."""
    _quartz().CGWarpMouseCursorPosition((int(x), int(y)))


# ---------------------------------------------------------------------------
# Desktop space. macOS global coordinates put (0, 0) at the main display's
# top-left, so a display placed left of or above it has negative x or y.
# The daemon's model is 0..width-1 by 0..height-1, and EdgeTrigger reads
# x <= 0 / y <= 0 as "pinned to a wall". Everything crossing the seam is
# therefore shifted by the top-left of the union of all active displays.
# ---------------------------------------------------------------------------
def desktop_union(rects) -> tuple[int, int, int, int]:
    """(min_x, min_y, width, height) of the union of (x, y, w, h) rects."""
    rects = list(rects)
    if not rects:
        return (0, 0, 0, 0)
    min_x = min(r[0] for r in rects)
    min_y = min(r[1] for r in rects)
    max_x = max(r[0] + r[2] for r in rects)
    max_y = max(r[1] + r[3] for r in rects)
    return (int(min_x), int(min_y), int(max_x - min_x), int(max_y - min_y))


def _display_rects() -> list[tuple[float, float, float, float]]:
    quartz = _quartz()
    err, ids, count = quartz.CGGetActiveDisplayList(32, None, None)
    if err != 0:
        return []
    rects = []
    for display in ids[:count]:
        b = quartz.CGDisplayBounds(display)
        rects.append((b.origin.x, b.origin.y, b.size.width, b.size.height))
    return rects


class _DesktopOrigin:
    """The union's top-left, re-read at most every REFRESH_S seconds.

    Cheap enough for the tap callback, and a display plugged in or
    rearranged is picked up within a couple of seconds.
    """

    REFRESH_S = 2.0

    def __init__(self, rects_fn=_display_rects, clock=time.monotonic) -> None:
        self._rects_fn = rects_fn
        self._clock = clock
        self._origin = (0, 0)
        self._read_at: float | None = None

    def get(self) -> tuple[int, int]:
        now = self._clock()
        if self._read_at is None or now - self._read_at >= self.REFRESH_S:
            self._read_at = now
            try:
                min_x, min_y, w, h = desktop_union(self._rects_fn())
            except Exception:  # keep the last good origin
                log.exception("reading the display layout failed")
            else:
                if w and h:
                    self._origin = (min_x, min_y)
        return self._origin


_ORIGIN = _DesktopOrigin()


# ---------------------------------------------------------------------------
# Adapters for the Platform protocols (periflow/input/__init__.py).
# ---------------------------------------------------------------------------
#: Points of outward push that bank one unit of edge pressure on macOS.
#: EdgeTrigger fires at 40 units, so a push of ~200 points past the wall.
MAC_POINTS_PER_PRESSURE = 5


def mac_wall_pressure(x: int, y: int, dx: int, dy: int, width: int, height: int) -> int:
    """Edge pressure one macOS moved event carries.

    macOS posts a moved event only when the clamped cursor actually moves,
    so pushing straight into a wall yields a handful of events (from hand
    jitter along the wall), never the steady stream EdgeTrigger counts on
    Linux. Measured on the desk: ~4 events per push, each with a raw
    delta of 70-105 points into the wall. The delta still says how hard
    the push was, so a pinned event banks its outward travel.
    """
    if width <= 0 or height <= 0:
        return 1
    outward = 0
    if x >= width - 1:
        outward = max(outward, dx)
    elif x <= 0:
        outward = max(outward, -dx)
    if y >= height - 1:
        outward = max(outward, dy)
    elif y <= 0:
        outward = max(outward, -dy)
    return max(1, outward // MAC_POINTS_PER_PRESSURE)


class MacPointerFeed:
    """Absolute pointer positions from a CGEventTap on moved/dragged events.

    Needs Accessibility. The tap reports the one global cursor, so
    `mouse_name_contains` cannot filter devices here (noted in
    docs/platform-notes.md).
    """

    def __init__(self, width: int = 0, height: int = 0) -> None:
        self._on_position = None
        self._tap: _EventTap | None = None
        self._width = width
        self._height = height

    def start(self, on_position) -> None:
        self._on_position = on_position
        self._tap = _EventTap("pointer", _POINTER_TAP_MASK, self._handle)
        self._tap.start()

    def _handle(self, quartz, event):
        # Global display coordinates (origin: main display's top-left),
        # shifted so the union of all displays starts at (0, 0).
        point = quartz.CGEventGetLocation(event)
        if self._on_position is not None:
            ox, oy = _ORIGIN.get()
            x, y = int(point.x) - ox, int(point.y) - oy
            dx = quartz.CGEventGetIntegerValueField(event, quartz.kCGMouseEventDeltaX)
            dy = quartz.CGEventGetIntegerValueField(event, quartz.kCGMouseEventDeltaY)
            pressure = mac_wall_pressure(x, y, dx, dy, self._width, self._height)
            self._on_position(x, y, time.monotonic(), pressure)
        return event  # observe only: the pointer is never suppressed

    def stop(self) -> None:
        if self._tap is not None:
            self._tap.stop()
            self._tap = None
        self._on_position = None


class MacKeyboardSource:
    """The keyboard relay source: a CGEventTap that suppresses while active.

    The tap watches keyDown/keyUp/flagsChanged plus the NSSystemDefined
    media keys. While started, the callback returns None so the OS never
    sees any keyboard event: the grab is global (every keyboard, not
    just one named device -- same as every software KVM on macOS).
    """

    def __init__(self) -> None:
        self._active = False
        self._held = keymaps.HeldKeys()
        self._on_event = None
        self._tap: _EventTap | None = None

    def start(self, on_event) -> None:
        self._on_event = on_event
        self._tap = _EventTap("keyboard", _KEY_TAP_MASK, self._handle)
        self._tap.start()
        self._active = True

    def _handle(self, quartz, event):
        etype = quartz.CGEventGetType(event)
        if etype == _ET_MEDIA:
            keycode = flags = 0
            data1 = _media_event_data1(event)
            if data1 is None:
                return event  # other NSSystemDefined traffic: not a key
        else:
            data1 = 0
            keycode = quartz.CGEventGetIntegerValueField(
                event, quartz.kCGKeyboardEventKeycode
            )
            flags = quartz.CGEventGetFlags(event)
        suppress = mac_key_tap_dispatch(
            self._active, etype, keycode, flags, data1, self._held, self._on_event
        )
        return None if suppress else event

    def stop(self) -> None:
        """Release the grab, emitting key-up for every held key first."""
        self._active = False
        if self._on_event is not None:
            for code, value in self._held.release_all():
                self._on_event(KeyEvent(EV_KEY, code, value))
        self._on_event = None
        if self._tap is not None:
            self._tap.stop()
            self._tap = None

    def caps(self) -> tuple[tuple[int, int], ...]:
        """(EV_KEY, code) pairs this source can relay, from the keymap."""
        return mac_caps()


class MacKeySink:
    """Injection of relayed events on macOS via CGEventPost."""

    def __init__(self) -> None:
        self._held = keymaps.HeldKeys()

    def start(self, caps: tuple[tuple[int, int], ...]) -> None:
        """Arm the sink; warn on caps the keymap cannot inject."""
        supported, missing = keymaps.injectable_caps(caps, keymaps.EVDEV_TO_MAC)
        if missing:
            log.warning(
                "MacKeySink cannot inject %d cap(s) %s; those keys will be dropped",
                len(missing),
                missing,
            )
        if not supported:
            raise ValueError(
                "kb_start carried no caps the macOS keymap can inject; "
                "refusing to start a relay that can type nothing"
            )

    def key_event(self, ev: KeyEvent) -> None:
        """Inject one relayed event; bookkeeping first so stop() can undo."""
        if ev.t != EV_KEY:
            return  # EV_MSC and friends carry no keystroke to inject.
        native = mac_keycode_for(ev.c)
        if native is None:
            log.debug("dropping evdev key code %d: no macOS mapping", ev.c)
            return
        is_media, native_code = native
        self._held.note(ev.c, ev.v)
        _post_key_or_media(is_media, native_code, keymaps.is_down(ev.v))

    def stop(self) -> None:
        """Tear down, injecting key-up for every held key first."""
        for code, _value in self._held.release_all():
            native = mac_keycode_for(code)
            if native is not None:
                is_media, native_code = native
                _post_key_or_media(is_media, native_code, False)


class MacPlatform:
    """Platform for sys.platform == 'darwin' (periflow.input.get_platform)."""

    def open_pointer_feed(self, mouse_name_contains: str, width: int, height: int):
        # The tap reports the global cursor; the device name cannot filter.
        try:
            ux, uy, uw, uh = desktop_union(_display_rects())
        except Exception:
            log.exception("reading the display layout failed")
        else:
            log.info("desktop: %dx%d, top-left at (%d, %d) in macOS coordinates", uw, uh, ux, uy)
            if (uw, uh) != (width, height):
                log.warning(
                    "[host] width/height is %dx%d but the displays span %dx%d;"
                    " set width = %d, height = %d or edges will fire in the wrong place",
                    width, height, uw, uh, uw, uh,
                )
        return MacPointerFeed(width, height)

    def open_keyboard_source(self, keyboard_name_contains: str):
        # The grab is global; the device name cannot filter.
        return MacKeyboardSource()

    def open_key_sink(self):
        return MacKeySink()

    def warp_pointer(self, x: int, y: int) -> None:
        ox, oy = _ORIGIN.get()
        _warp_mouse(x + ox, y + oy)


def get_platform() -> MacPlatform:
    """Return the macOS Platform implementation for the input seam."""
    return MacPlatform()
