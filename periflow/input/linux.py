"""Linux platform: evdev reads and uinput injection.

The evdev package (the `linux` extra) is imported lazily inside
LinuxPlatform's tiny wrapper methods, so this module imports and its logic
is testable on machines without evdev installed; the tests drive every
native interaction through a fake evdev module.

Warp coordinate convention: the virtual pointer advertises ABS_X in
0 .. width-1 and ABS_Y in 0 .. height-1, so warp_pointer(x, y) lands the
cursor exactly at local screen coordinate (x, y). The daemon scales the
peer's entry point into local bounds before calling; macOS and Windows
warp with the same 0-based convention, so coordinates stay compatible
across platforms.

Manual bring-up checklist (needs real hardware; the tests cover only
the logic):

1. uinput: `modprobe uinput` and give your user write access to
   /dev/uinput (udev rule), or run the daemon as root.
2. Find the nodes: `cat /proc/bus/input/devices`; the config's
   mouse.name_contains / keyboard.name_contains must match the device
   names shown there (case-insensitive substring; a list matches any of
   them, for devices that rename themselves across USB and Bluetooth).
3. Watch the feed: with the daemon running, move the mouse; the model
   should pin at the walls exactly when the on-screen cursor does.
4. Switch to a peer: the cursor should land at the mirrored entry
   point. If it lands proportionally wrong, check the virtual pointer's
   ABS range with `evtest /dev/input/eventN` (expect 0 .. width-1).
5. Keyboard: with the relay stopped, confirm the local OS sees the
   keyboard again (the grab is released on stop).
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any

from periflow.config import name_needles
from periflow.input import KeyEvent
from periflow.input.core import EV_KEY, HeldKeys, PointerTracker

__all__ = [
    "EV_SYN",
    "EV_REL",
    "EV_ABS",
    "SYN_REPORT",
    "REL_X",
    "REL_Y",
    "ABS_X",
    "ABS_Y",
    "BTN_LEFT",
    "EvdevPointerFeed",
    "EvdevKeySource",
    "UinputKeySink",
    "LinuxPlatform",
    "get_platform",
]

logger = logging.getLogger(__name__)

# Kernel event ABI (include/linux/input-event-codes.h). These mirror the
# evdev.ecodes constants so nothing here imports evdev before a wrapper
# runs; the numbers are frozen kernel ABI, so there is no drift risk.
EV_SYN = 0x00
EV_REL = 0x02
EV_ABS = 0x03
SYN_REPORT = 0x00
REL_X = 0x00
REL_Y = 0x01
ABS_X = 0x00
ABS_Y = 0x01
BTN_LEFT = 0x110

# Reader threads are daemons; stop() joins with this timeout so shutdown
# never hangs on a wedged fd.
_JOIN_TIMEOUT_S = 2.0

# How long the pointer feed waits between rescans while the mouse's evdev
# node is missing (the mouse is with a peer, or off, or renumbering after
# a Bluetooth reconnect).
_RESCAN_INTERVAL_S = 0.5


class LinuxPlatform:
    """The Platform for Linux: watch evdev devices, inject via uinput.

    Every native interaction is one small _-method below; the adapter
    classes hold only logic on top of them. Tests inject a fake evdev
    module through the `evdev` argument; passing None (the default, and
    what get_platform() uses) imports the real package lazily.
    """

    def __init__(self, evdev: Any | None = None) -> None:
        self._evdev = evdev
        self._width: int | None = None
        self._height: int | None = None
        self._warp_device: Any | None = None
        self._pointer_feed: "EvdevPointerFeed | None" = None

    # ------------------------------------------------------------------
    # Native wrappers: the only places evdev objects are touched.
    # ------------------------------------------------------------------

    def _load_evdev(self) -> Any:
        """The evdev module, imported lazily inside the method that needs it."""
        if self._evdev is not None:
            return self._evdev
        try:
            import evdev
        except ImportError:
            raise RuntimeError(
                "periflow on Linux needs the evdev package; "
                "install it with: pip install 'periflow[linux]'"
            ) from None
        return evdev

    def _list_devices(self) -> list[str]:
        return sorted(self._load_evdev().list_devices())

    def _open_device(self, path: str) -> Any:
        return self._load_evdev().InputDevice(path)

    def _read_loop(self, device: Any) -> Any:
        return device.read_loop()

    def _close_device(self, device: Any) -> None:
        device.close()

    def _grab(self, device: Any) -> None:
        device.grab()  # EVIOCGRAB

    def _ungrab(self, device: Any) -> None:
        device.ungrab()

    def _capabilities(self, device: Any) -> dict[int, list[int]]:
        return device.capabilities()

    def _create_uinput(self, events: dict[int, list], name: str) -> Any:
        """Create a uinput device able to emit `events`.

        evdev 2.0 API: there is no absinfo kwarg; axis ranges ride inside
        the events dict as (code, AbsInfo) tuples.
        """
        return self._load_evdev().UInput(events=events, name=name)

    def _absinfo(self, maximum: int) -> Any:
        return self._load_evdev().AbsInfo(0, 0, maximum, 0, 0, 0)

    def _uinput_write(self, uinput: Any, t: int, c: int, v: int) -> None:
        uinput.write(t, c, v)

    def _uinput_syn(self, uinput: Any) -> None:
        uinput.syn()

    def _uinput_close(self, uinput: Any) -> None:
        uinput.close()

    # ------------------------------------------------------------------
    # Logic around the wrappers.
    # ------------------------------------------------------------------

    def _find_devices(self, name_contains: str | list[str]) -> list[Any]:
        """Open EVERY /dev/input/event* node whose name matches.

        Matching is a case-insensitive substring test against any of the
        configured needles, the same rule the config documents. A device
        can advertise different names per transport (the M1W is
        'ROYUAN MonsGeek Keyboard' on USB and 'RongYuan Corp. Keyboard'
        on Bluetooth), so the config accepts a list and any match wins.
        Non-matching nodes are closed again; a node that cannot be
        opened (permissions, races) is skipped, not fatal.

        The keyboard source needs them all: multi-interface keyboards
        split their keys across several nodes sharing one name (base,
        consumer control, system control, knobs), and the first node in
        sorted order may carry no keys at all.
        """
        needles = name_needles(name_contains)
        matches: list[Any] = []
        seen: list[str] = []
        for path in self._list_devices():
            try:
                device = self._open_device(path)
            except OSError:
                logger.debug("cannot open %s; skipping", path, exc_info=True)
                continue
            if any(needle in device.name.lower() for needle in needles):
                matches.append(device)
                continue
            seen.append(device.name)
            try:
                self._close_device(device)
            except OSError:
                logger.debug("cannot close %s", path, exc_info=True)
        if not matches:
            names = ", ".join(sorted(seen)) or "no devices visible"
            raise LookupError(f"no input device matching {name_contains!r}; found: {names}")
        return matches

    def _find_device(self, name_contains: str) -> Any:
        """The first matching node, the pointer feed's single device."""
        devices = self._find_devices(name_contains)
        for extra in devices[1:]:
            try:
                self._close_device(extra)
            except OSError:
                logger.debug("could not close an extra match", exc_info=True)
        return devices[0]

    # ------------------------------------------------------------------
    # The Platform protocol.
    # ------------------------------------------------------------------

    def open_pointer_feed(self, mouse_name_contains: str, width: int, height: int) -> EvdevPointerFeed:
        """A feed over the ungrabbed mouse node.

        Also remembers (width, height): warp_pointer sizes its uinput ABS
        range from them, since this call is the only place the daemon
        hands the platform the desktop geometry.
        """
        self._width = width
        self._height = height
        self._pointer_feed = EvdevPointerFeed(self, mouse_name_contains, width, height)
        return self._pointer_feed

    def open_keyboard_source(self, keyboard_name_contains: str) -> EvdevKeySource:
        return EvdevKeySource(self, keyboard_name_contains)

    def open_key_sink(self) -> UinputKeySink:
        return UinputKeySink(self)

    def warp_pointer(self, x: int, y: int) -> None:
        """Move the local cursor to screen (x, y) through the virtual pointer."""
        device = self._warp_uinput()
        x = max(0, min(int(x), self._width - 1))
        y = max(0, min(int(y), self._height - 1))
        self._uinput_write(device, EV_ABS, ABS_X, x)
        self._uinput_write(device, EV_ABS, ABS_Y, y)
        self._uinput_syn(device)
        # The feed integrates raw deltas into its own model of the cursor;
        # move the model with the real cursor, or the next exit sends the
        # peer the position from before this switch.
        if self._pointer_feed is not None:
            self._pointer_feed.sync_position(x, y)

    def _warp_uinput(self) -> Any:
        """The lazily created virtual ABS pointer, shared by every warp."""
        if self._warp_device is not None:
            return self._warp_device
        if self._width is None or self._height is None:
            raise RuntimeError(
                "warp_pointer needs the desktop bounds to size the uinput ABS"
                " range; open the pointer feed first (open_pointer_feed passes"
                " width/height)"
            )
        # ABS_X/ABS_Y carry the position with their range inline as
        # (code, AbsInfo) tuples (evdev 2.0); BTN_LEFT is registered only
        # so compositors classify the device as a pointer
        # (docs/architecture.md, "Platform matrix"); it is never emitted.
        events = {
            EV_ABS: [
                (ABS_X, self._absinfo(self._width - 1)),
                (ABS_Y, self._absinfo(self._height - 1)),
            ],
            EV_KEY: [BTN_LEFT],
        }
        self._warp_device = self._create_uinput(events, name="periflow pointer")
        return self._warp_device

    def close(self) -> None:
        """Tear down the warp pointer (extra API; the protocol has no close)."""
        device, self._warp_device = self._warp_device, None
        if device is not None:
            try:
                self._uinput_close(device)
            except OSError:
                logger.warning("could not close the warp pointer", exc_info=True)


class EvdevPointerFeed:
    """PointerFeed over the mouse's evdev node, deliberately ungrabbed.

    The compositor keeps its own copy of every event, which is the whole
    point: the desktop cursor is untouched, so this works on X11 and on
    every Wayland compositor (docs/architecture.md, "Edge detection
    details"). Deltas are integrated by a PointerTracker; every non-empty
    report is delivered to the callback as (x, y, time.monotonic()) on the
    reader thread. The node is never grabbed - that is what makes this
    work where the hook-based Flow clones give up.

    A Bluetooth mouse that hops to a peer takes its node with it: reads
    die (ENODEV), the node disappears, and the mouse often comes back
    renumbered. The reader therefore runs find -> read -> reconnect
    forever instead of opening once in start() (field regression: a
    single-shot feed meant every switch after the first silently did
    nothing until the daemon was restarted).
    """

    def sync_position(self, x: int, y: int) -> None:
        """The cursor was warped to (x, y): move the delta model there too."""
        self._tracker.set(x, y)

    def __init__(self, platform: LinuxPlatform, name_contains: str, width: int, height: int) -> None:
        self._platform = platform
        self._name_contains = name_contains
        self._tracker = PointerTracker(width, height)
        self._on_position: Any | None = None
        self._device: Any | None = None
        self._thread: threading.Thread | None = None
        self._stop_event: threading.Event | None = None
        self._gone_logged = False

    def start(self, on_position: Any) -> None:
        """Start the reader thread; it finds the mouse node itself.

        Opening happens inside the thread, so a missing node (the mouse
        is currently with a peer, or the daemon simply booted first) is
        waited for, not fatal: the daemon must come up and serve its
        wires no matter where the mouse is.
        """
        if self._thread is not None and self._thread.is_alive():
            raise RuntimeError("pointer feed already started")
        self._on_position = on_position
        self._stop_event = threading.Event()
        self._thread = threading.Thread(
            target=self._run,
            args=(self._stop_event,),
            name="periflow-pointer-feed",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        stop_event = self._stop_event
        if stop_event is not None:
            stop_event.set()
        device, self._device = self._device, None
        if device is not None:
            self._close_quietly(device)
        if self._thread is not None:
            self._thread.join(timeout=_JOIN_TIMEOUT_S)
        self._thread = None
        self._stop_event = None
        self._gone_logged = False

    def _run(self, stop_event: threading.Event) -> None:
        """Reader thread: find -> read -> reconnect, until stop().

        A batch is one EV_SYN/SYN_REPORT group; wheel-only batches never
        reach the callback because dx and dy stay zero.
        """
        dx = dy = 0
        while not stop_event.is_set():
            try:
                device = self._platform._find_device(self._name_contains)
            except (LookupError, OSError) as exc:
                # _find_device names the candidates it saw, which makes a
                # wrong mouse.name_contains diagnosable from the journal.
                self._note_gone("waiting for the mouse's evdev node (%s)", exc)
                if stop_event.wait(_RESCAN_INTERVAL_S):
                    return
                continue
            except RuntimeError:
                # A broken install (no evdev) cannot fix itself by
                # rescanning; say it once and end the thread - the sink
                # and the warp raise the same message on first use.
                logger.exception("the pointer feed is giving up")
                return
            self._device = device
            try:
                # stop() may fire while we are parked in this read; it
                # closes the device (we assigned it first, so stop() can
                # see it), which is what wakes us.
                for event in self._platform._read_loop(device):
                    if stop_event.is_set():
                        break
                    if event.type == EV_REL and event.code == REL_X:
                        dx += event.value
                    elif event.type == EV_REL and event.code == REL_Y:
                        dy += event.value
                    elif event.type == EV_SYN and event.code == SYN_REPORT:
                        if dx or dy:
                            x, y = self._tracker.feed(dx, dy)
                            dx = dy = 0
                            self._note_back(device)
                            self._deliver(x, y)
            except OSError as exc:
                # Either the node vanished under us (the usual ENODEV of a
                # Bluetooth hop) or stop() closed the fd; the flag decides.
                logger.debug("the mouse node errored out: %s", exc)
            finally:
                # A read that ends mid-batch leaves half a report behind;
                # the next node's SYN would otherwise carry stale deltas.
                dx = dy = 0
                self._device = None
                self._close_quietly(device)
            if stop_event.is_set():
                return
            self._note_gone("the mouse's evdev node went away; rescanning by name")
            if stop_event.wait(_RESCAN_INTERVAL_S):
                return

    def _note_gone(self, message: str, *args: Any) -> None:
        if not self._gone_logged:
            self._gone_logged = True
            logger.info(message, *args)

    def _note_back(self, device: Any) -> None:
        if self._gone_logged:
            self._gone_logged = False
            logger.info("mouse events again via %r", getattr(device, "name", device))

    def _close_quietly(self, device: Any) -> None:
        try:
            self._platform._close_device(device)
        except OSError:
            # stop() already closed it, or the node is gone; either way
            # the reader is exiting and there is nothing left to release.
            logger.debug("closing the mouse node failed", exc_info=True)

    def _deliver(self, x: int, y: int) -> None:
        try:
            self._on_position(x, y, time.monotonic())
        except Exception:
            # A daemon callback bug must not kill the feed thread.
            logger.exception("pointer feed callback failed")


class EvdevKeySource:
    """KeySource: the local keyboard, grabbed away from the OS.

    Multi-interface keyboards (the MonsGeek M1W included) split their keys
    across several /dev/input/event* nodes that share one name: base
    keys, consumer control, system control, a knob-mouse node. start()
    therefore fans out over EVERY node whose name matches, grabbing them
    all and reading each with its own thread, so nothing the user can
    type or turn escapes the relay (field finding: the first node in
    sorted order carried a single ABS axis and no keys at all). caps() is
    the union of every node's (type, code) pairs for the KbStart message.
    Every event except EV_SYN (the evdev batching artifact - the sink adds
    its own SYN) is handed to the callback as a KeyEvent. stop() first
    emits key-up for every still-held key through the callback (the peer
    must see the releases), then releases every grab and closes every node.
    """

    def __init__(self, platform: LinuxPlatform, name_contains: str) -> None:
        self._platform = platform
        self._name_contains = name_contains
        self._held = HeldKeys()
        self._on_event: Any | None = None
        self._devices: list[Any] = []
        self._threads: list[threading.Thread] = []
        self._stop_event: threading.Event | None = None
        self._caps: tuple[tuple[int, int], ...] = ()

    def start(self, on_event: Any) -> None:
        if any(thread.is_alive() for thread in self._threads):
            raise RuntimeError("keyboard source already started")
        self._on_event = on_event
        self._held = HeldKeys()
        self._stop_event = threading.Event()
        devices = self._platform._find_devices(self._name_contains)
        pairs: list[tuple[int, int]] = []
        for device in devices:
            self._platform._grab(device)
            self._devices.append(device)
            pairs.extend(self._read_caps(device))
            thread = threading.Thread(
                target=self._run,
                args=(device, self._stop_event),
                name="periflow-key-source",
                daemon=True,
            )
            thread.start()
            self._threads.append(thread)
        self._caps = tuple(sorted(set(pairs)))

    def caps(self) -> tuple[tuple[int, int], ...]:
        if not self._devices:
            raise RuntimeError("keyboard source not started; call start() first")
        return self._caps

    def _read_caps(self, device: Any) -> tuple[tuple[int, int], ...]:
        """(type, code) pairs one node can emit, sorted, EV_SYN skipped.

        EV_SYN is a batching marker, not something a uinput keyboard
        registers; everything else (EV_KEY, EV_MSC, ...) is forwarded so
        the sink can mirror the device. evdev 2.0 returns ABS axes inside
        capabilities() as (code, AbsInfo) tuples: only the code part is a
        code, the AbsInfo is the axis range.
        """
        pairs: list[tuple[int, int]] = []
        for etype, codes in self._platform._capabilities(device).items():
            if etype == EV_SYN:
                continue
            for code in codes:
                if isinstance(code, tuple):
                    code = code[0]  # (code, AbsInfo) from evdev 2.0
                pairs.append((etype, int(code)))
        return tuple(sorted(pairs))

    def stop(self) -> None:
        devices, self._devices = list(self._devices), []
        if not devices:
            return
        if self._stop_event is not None:
            self._stop_event.set()
        try:
            # Key-ups first, so the peer sees the keys released...
            self._held.release_all(self._emit_up)
        finally:
            # ...then hand the keyboard back to the local OS, every node.
            for device in devices:
                try:
                    self._platform._ungrab(device)
                except OSError:
                    logger.warning("could not release the keyboard grab", exc_info=True)
                try:
                    self._platform._close_device(device)
                except OSError:
                    logger.warning("could not close the keyboard device", exc_info=True)
            self._join_readers()
            self._threads = []
            self._caps = ()

    def _join_readers(self) -> None:
        """Join every reader within ONE deadline, not one per thread.

        A thread blocked in read() stays parked even after another
        thread closes its fd, so a per-thread join timeout summed across
        the M1W's six nodes measured ~12 s in the field - long past the
        peer's 2 s SwitchAck deadline (the callers therefore release on
        their own thread; see Daemon._release_keyboard_source_async).
        One shared deadline bounds the release; a straggler exits on the
        device's next event and delivers nothing, because _run checks
        the stop flag before every delivery.
        """
        deadline = time.monotonic() + _JOIN_TIMEOUT_S
        for thread in self._threads:
            thread.join(timeout=max(0.0, deadline - time.monotonic()))
        stragglers = [thread for thread in self._threads if thread.is_alive()]
        if stragglers:
            logger.warning(
                "%d keyboard reader(s) still parked in a read after %.1fs;"
                " they exit on the device's next event",
                len(stragglers),
                _JOIN_TIMEOUT_S,
            )

    def _emit_up(self, t: int, c: int, v: int) -> None:
        self._deliver(KeyEvent(t=t, c=c, v=v))

    def _run(self, device: Any, stop_event: threading.Event) -> None:
        """Reader thread: every event except EV_SYN goes to the callback.

        The stop flag comes in as an argument, not via self: a restarted
        source must never be able to clear a straggler's flag.
        """
        try:
            for event in self._platform._read_loop(device):
                if stop_event.is_set():
                    break
                if event.type == EV_SYN:
                    continue
                self._held.note(event.type, event.code, event.value)
                self._deliver(KeyEvent(t=event.type, c=event.code, v=event.value))
        except OSError:
            if stop_event.is_set():
                return  # stop() closed the device under a blocking read
            # The node vanished (unplug, USB sleep) while we held its
            # grab. The keyboard is USB and never hops hosts with the
            # mouse, so a mid-session rescan would rebuild caps the peer
            # cannot inject anyway; instead: no silent death. The relay
            # comes back whole on the next edge crossing, which is the
            # next _start_relay_to() with fresh nodes and fresh caps.
            logger.warning(
                "keyboard node %r stopped delivering; if it was re-plugged,"
                " re-cross the edge to restart the relay",
                getattr(device, "name", device),
            )

    def _deliver(self, ev: KeyEvent) -> None:
        try:
            self._on_event(ev)
        except Exception:
            # A daemon callback bug must not kill the reader thread.
            logger.exception("keyboard source callback failed")


class UinputKeySink:
    """KeySink: a virtual keyboard created from the source's caps.

    key_event() injects the (t, c, v) triple and a SYN_REPORT; stop()
    injects key-up for every key still held before closing the uinput
    device, so the peer is never left with keys stuck down.
    """

    def __init__(self, platform: LinuxPlatform) -> None:
        self._platform = platform
        self._uinput: Any | None = None
        self._held = HeldKeys()

    def start(self, caps: tuple[tuple[int, int], ...]) -> None:
        """Create the uinput keyboard able to emit every cap in `caps`."""
        if self._uinput is not None:
            raise RuntimeError("key sink already started")
        grouped: dict[int, list[int]] = {}
        for etype, code in caps:
            grouped.setdefault(etype, []).append(code)
        events = {etype: sorted(codes) for etype, codes in grouped.items()}
        self._held = HeldKeys()
        self._uinput = self._platform._create_uinput(events, name="periflow keyboard")

    def key_event(self, ev: KeyEvent) -> None:
        uinput = self._uinput
        if uinput is None:
            raise RuntimeError("key sink not started; call start(caps) first")
        self._platform._uinput_write(uinput, ev.t, ev.c, ev.v)
        self._platform._uinput_syn(uinput)
        self._held.note(ev.t, ev.c, ev.v)

    def stop(self) -> None:
        uinput = self._uinput
        if uinput is None:
            return
        try:
            self._held.release_all(lambda t, c, v: self._inject(uinput, t, c, v))
        finally:
            try:
                self._platform._uinput_close(uinput)
            finally:
                self._uinput = None

    def _inject(self, uinput: Any, t: int, c: int, v: int) -> None:
        self._platform._uinput_write(uinput, t, c, v)
        self._platform._uinput_syn(uinput)


def get_platform() -> LinuxPlatform:
    """The Platform for Linux (periflow.input.get_platform dispatches here).

    Real evdev is loaded lazily on first use, so this never fails on a
    machine without the package; the adapters raise a clear error naming
    the pip extra when they actually need it.
    """
    return LinuxPlatform()
