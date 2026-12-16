"""Windows input adapters: WH_*_LL hooks, SendInput sink, SetCursorPos warp.

Same layout discipline as periflow/input/macos.py: pure logic first (no
user32 access above the "native calls" line, so the module imports and
its tests run on any OS), every native call in a small named function
after it. ctypes itself is stdlib and harmless to import anywhere; the
WinDLL loader and get_last_error are Windows-only, which is why user32
is loaded inside _user32() with use_last_error.

Platform facts the adapters inherit (see docs/platform-notes.md):

- Low-level hooks need no permission, but they are global: every
  pointing device drives the pointer feed and every keyboard is grabbed,
  so the name filters of the Platform seam cannot select one device.
- The keyboard grab is the hook returning 1 while the source is active.
- Events flagged LLKHF_INJECTED come from local software, not the
  keyboard; they pass through so local automation keeps working and the
  sink's own SendInput can never loop back through this hook.
"""
from __future__ import annotations

import ctypes
import logging
import threading
import time
from ctypes import wintypes

from periflow.input import KeyEvent
from periflow.input import keymaps
from periflow.messages import EV_KEY

log = logging.getLogger(__name__)

# winuser.h constants.
WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_MOUSEMOVE = 0x0200
WM_QUIT = 0x0012
INPUT_KEYBOARD = 1
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008
LLKHF_EXTENDED = 0x01
LLKHF_INJECTED = 0x10

# LRESULT/ULONG_PTR are not in ctypes.wintypes; both are pointer-sized.
LRESULT = ctypes.c_ssize_t
ULONG_PTR = ctypes.c_size_t


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUT_UNION)]


# ---------------------------------------------------------------------------
# Pure logic (no win32 access below this comment until "native calls").
# ---------------------------------------------------------------------------
def win_ll_keyboard_value(wparam: int) -> int | None:
    """Low-level keyboard message -> evdev value: 1 down, 0 up, None other."""
    if wparam in (WM_KEYDOWN, WM_SYSKEYDOWN):
        return 1
    if wparam in (WM_KEYUP, WM_SYSKEYUP):
        return 0
    return None


def win_ll_keyboard_dispatch(
    active: bool,
    wparam: int,
    vk: int,
    scan: int,
    extended: bool,
    injected: bool,
    held: keymaps.HeldKeys,
    on_event,
) -> int:
    """Decide one WH_KEYBOARD_LL event; returns the hook result.

    1 blocks the event from the OS, 0 passes it to CallNextHookEx. While
    inactive the hook is transparent. While active every physical key
    event is blocked -- the grab is total, even ones we cannot translate
    -- and everything translatable is relayed to on_event. Events flagged
    LLKHF_INJECTED are local software, not the keyboard: they pass
    through unblocked and unrelayed.
    """
    if not active or injected:
        return 0
    value = win_ll_keyboard_value(wparam)
    if value is None:
        return 1  # not a press/release (WM_CHAR etc.); still part of the grab
    code = keymaps.win_ll_to_evdev(vk, scan, extended)
    if code is not None and on_event is not None:
        held.note(code, value)
        on_event(KeyEvent(EV_KEY, code, value))
    return 1


def win_ll_mouse_position(wparam: int, x: int, y: int) -> tuple[int, int] | None:
    """Only WM_MOUSEMOVE carries positions the edge model wants."""
    return (x, y) if wparam == WM_MOUSEMOVE else None


def win_sendinput_parts(code: int, down: bool) -> tuple[int, int] | None:
    """evdev code -> (wScan, SendInput dwFlags), or None when unmappable.

    Injection is scan-code driven: wVk stays 0 and the system derives the
    key from wScan, which keeps relay positional across layouts.
    """
    entry = keymaps.EVDEV_TO_WIN.get(code)
    if entry is None:
        return None
    _vk, scan = entry
    scan_byte, extended = keymaps.win_scan_parts(scan)
    flags = KEYEVENTF_SCANCODE
    if extended:
        flags |= KEYEVENTF_EXTENDEDKEY
    if not down:
        flags |= KEYEVENTF_KEYUP
    return scan_byte, flags


def win_caps() -> tuple[tuple[int, int], ...]:
    """caps() for the keyboard source: every (EV_KEY, code) the table covers."""
    return keymaps.caps_for(keymaps.EVDEV_TO_WIN)


# ---------------------------------------------------------------------------
# Native calls. Each is small, named, and touches only user32.
# ---------------------------------------------------------------------------
_user32_dll = None


def _user32():
    """The user32 dll, lazily (ctypes.WinDLL does not exist off-Windows).

    use_last_error makes ctypes snapshot the thread's last error right
    after each call, so _last_error() reports that call's error instead
    of a stale one from an unrelated earlier call. The instance is cached
    because WinDLL, unlike the windll loader, does not cache, and the
    sink calls this per injected key.
    """
    global _user32_dll
    if _user32_dll is None:
        try:
            _user32_dll = ctypes.WinDLL("user32", use_last_error=True)
        except (AttributeError, OSError, ValueError):
            raise RuntimeError(
                "periflow's Windows backend requires Windows; "
                "this process cannot load user32"
            ) from None
    return _user32_dll


def _last_error() -> int:
    """The error of the last call through _user32(); see _user32()."""
    return ctypes.get_last_error()


def _make_ll_hook_proc(dispatch):
    """Wrap a pure dispatch into a hook callback.

    WINFUNCTYPE is absent on non-Windows, so the type is created here,
    on the hook thread, never at import time.
    """
    return ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)(
        dispatch
    )


def _call_next_hook(ncode: int, wparam: int, lparam: int) -> int:
    """Chain to the next hook: mandatory whenever we do not block."""
    return _user32().CallNextHookEx(None, ncode, wparam, lparam)


def _read_keyboard_lparam(lparam: int) -> KBDLLHOOKSTRUCT:
    return KBDLLHOOKSTRUCT.from_address(lparam)


def _read_mouse_lparam(lparam: int) -> MSLLHOOKSTRUCT:
    return MSLLHOOKSTRUCT.from_address(lparam)


def _send_key_scan(scan: int, flags: int) -> None:
    """One SendInput KEYBDINPUT, scan-code driven (KEYEVENTF_SCANCODE)."""
    command = INPUT(type=INPUT_KEYBOARD)
    command.union.ki = KEYBDINPUT(
        wVk=0, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0
    )
    sent = _user32().SendInput(1, ctypes.byref(command), ctypes.sizeof(INPUT))
    if sent != 1:
        raise RuntimeError(f"SendInput failed: GetLastError()={_last_error()}")


def _set_cursor_pos(x: int, y: int) -> None:
    if not _user32().SetCursorPos(int(x), int(y)):
        raise RuntimeError(
            f"SetCursorPos({x}, {y}) failed: GetLastError()={_last_error()}"
        )


def _post_thread_quit(thread_id: int) -> None:
    """Wake the hook thread's GetMessage pump with WM_QUIT."""
    if not _user32().PostThreadMessageW(thread_id, WM_QUIT, 0, 0):
        raise RuntimeError(
            f"PostThreadMessageW(WM_QUIT) failed: GetLastError()={_last_error()}"
        )


class _LowLevelHook:
    """One WH_*_LL hook on its own thread, pumped by a GetMessage loop.

    Windows requires the thread that installs a low-level hook to pump
    messages, so this class owns the whole lifecycle on that thread and
    speaks to the rest of the module only through start()/stop().
    """

    def __init__(self, name: str, hook_id: int) -> None:
        self._name = name
        self._hook_id = hook_id
        self._dispatch = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._error: str | None = None
        self._hook = None
        self._proc = None  # keeps the ctypes callback alive

    def start(self, dispatch) -> None:
        self._dispatch = dispatch
        self._thread = threading.Thread(
            target=self._run, name=f"periflow-{self._name}-hook", daemon=True
        )
        self._thread.start()
        self._ready.wait()
        if self._error:
            raise RuntimeError(
                f"SetWindowsHookExW({self._hook_id}) failed on the "
                f"{self._name} hook thread: {self._error}"
            )

    def _run(self) -> None:
        user32 = _user32()
        try:
            self._proc = _make_ll_hook_proc(self._dispatch)
            self._hook = user32.SetWindowsHookExW(self._hook_id, self._proc, None, 0)
            if not self._hook:
                self._error = f"GetLastError()={_last_error()}"
                return
        finally:
            self._ready.set()
        msg = wintypes.MSG()
        # The hook dispatches inside GetMessage; the loop itself does nothing.
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
        user32.UnhookWindowsHookEx(self._hook)

    def stop(self) -> None:
        thread = self._thread
        if thread is not None and thread.is_alive() and thread.ident is not None:
            _post_thread_quit(thread.ident)
            thread.join(timeout=2.0)
        self._thread = None


# ---------------------------------------------------------------------------
# Adapters for the Platform protocols (periflow/input/__init__.py).
# ---------------------------------------------------------------------------
class WindowsPointerFeed:
    """Absolute pointer positions from a WH_MOUSE_LL hook.

    No permission needed. The hook reports the one global cursor, so
    `mouse_name_contains` cannot filter devices here (noted in
    docs/platform-notes.md).
    """

    def __init__(self) -> None:
        self._on_position = None
        self._hook: _LowLevelHook | None = None

    def start(self, on_position) -> None:
        self._on_position = on_position
        self._hook = _LowLevelHook("pointer", WH_MOUSE_LL)
        self._hook.start(self._dispatch)

    def _dispatch(self, ncode, wparam, lparam):
        if ncode < 0:
            return _call_next_hook(ncode, wparam, lparam)
        info = _read_mouse_lparam(lparam)
        position = win_ll_mouse_position(wparam, info.pt.x, info.pt.y)
        if position is not None and self._on_position is not None:
            self._on_position(position[0], position[1], time.monotonic())
        return _call_next_hook(ncode, wparam, lparam)

    def stop(self) -> None:
        if self._hook is not None:
            self._hook.stop()
            self._hook = None
        self._on_position = None


class WindowsKeyboardSource:
    """The keyboard relay source: a WH_KEYBOARD_LL hook that blocks.

    While active the hook returns 1 for every physical key event, so the
    OS never sees them, and relays what it can translate to on_event.
    The hook sees every keyboard; the name filter cannot select one
    (same as every software KVM on Windows).
    """

    def __init__(self) -> None:
        self._active = False
        self._held = keymaps.HeldKeys()
        self._on_event = None
        self._hook: _LowLevelHook | None = None

    def start(self, on_event) -> None:
        self._on_event = on_event
        self._hook = _LowLevelHook("keyboard", WH_KEYBOARD_LL)
        try:
            self._hook.start(self._dispatch)
        except RuntimeError:
            self._on_event = None
            raise
        self._active = True

    def _dispatch(self, ncode, wparam, lparam):
        if ncode < 0:
            return _call_next_hook(ncode, wparam, lparam)
        info = _read_keyboard_lparam(lparam)
        result = win_ll_keyboard_dispatch(
            self._active,
            wparam,
            info.vkCode,
            info.scanCode,
            bool(info.flags & LLKHF_EXTENDED),
            bool(info.flags & LLKHF_INJECTED),
            self._held,
            self._on_event,
        )
        if result == 0:
            return _call_next_hook(ncode, wparam, lparam)
        return result

    def stop(self) -> None:
        """Release the grab, emitting key-up for every held key first."""
        self._active = False
        if self._on_event is not None:
            for code, value in self._held.release_all():
                self._on_event(KeyEvent(EV_KEY, code, value))
        self._on_event = None
        if self._hook is not None:
            self._hook.stop()
            self._hook = None

    def caps(self) -> tuple[tuple[int, int], ...]:
        """(EV_KEY, code) pairs this source can relay, from the keymap."""
        return win_caps()


class WindowsKeySink:
    """Injection of relayed events on Windows via SendInput scan codes."""

    def __init__(self) -> None:
        self._held = keymaps.HeldKeys()

    def start(self, caps: tuple[tuple[int, int], ...]) -> None:
        """Arm the sink; warn on caps the table cannot inject."""
        supported, missing = keymaps.injectable_caps(caps, keymaps.EVDEV_TO_WIN)
        if missing:
            log.warning(
                "WindowsKeySink cannot inject %d cap(s) %s; those keys will be dropped",
                len(missing),
                missing,
            )
        if not supported:
            raise ValueError(
                "kb_start carried no caps the Windows keymap can inject; "
                "refusing to start a relay that can type nothing"
            )

    def key_event(self, ev: KeyEvent) -> None:
        """Inject one relayed event; bookkeeping first so stop() can undo."""
        if ev.t != EV_KEY:
            return  # EV_MSC and friends carry no keystroke to inject.
        parts = win_sendinput_parts(ev.c, keymaps.is_down(ev.v))
        if parts is None:
            log.debug("dropping evdev key code %d: no Windows mapping", ev.c)
            return
        self._held.note(ev.c, ev.v)
        _send_key_scan(*parts)

    def stop(self) -> None:
        """Tear down, injecting key-up for every held key first."""
        for code, _value in self._held.release_all():
            parts = win_sendinput_parts(code, False)
            if parts is not None:
                _send_key_scan(*parts)


class WindowsPlatform:
    """Platform for win32/cygwin (periflow.input.get_platform)."""

    def open_pointer_feed(self, mouse_name_contains: str, width: int, height: int):
        # The hook reports the global cursor; the device name cannot filter.
        return WindowsPointerFeed()

    def open_keyboard_source(self, keyboard_name_contains: str):
        # The grab is global; the device name cannot filter.
        return WindowsKeyboardSource()

    def open_key_sink(self):
        return WindowsKeySink()

    def warp_pointer(self, x: int, y: int) -> None:
        _set_cursor_pos(x, y)


def get_platform() -> WindowsPlatform:
    """Return the Windows Platform implementation for the input seam."""
    return WindowsPlatform()
