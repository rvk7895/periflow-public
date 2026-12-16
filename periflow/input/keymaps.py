"""Translation between the periflow wire key codes and native key codes.

The wire carries Linux evdev codes (`KEY_A = 30`); see
docs/architecture.md, "Key codes on the wire". Linux injects them
directly. macOS maps them to CGKeyCodes, Windows to (virtual key,
scan code) pairs for SendInput with KEYEVENTF_SCANCODE. This module is
pure data plus pure helpers: no native imports, so it loads on any OS
and tests/macwin/ exercises every helper with fake events.

Sources for the constants below:

- Linux evdev codes: include/uapi/linux/input-event-codes.h (linux.git).
- macOS CGKeyCodes: HIToolbox Events.h, the kVK_ANSI_*/kVK_* constants.
- macOS consumer keys: IOKit hidsystem ev_keymap.h, NX_KEYTYPE_* values.
  These are NOT CGKeyCodes: the sink posts them as NSSystemDefined
  events (periflow/input/macos._post_media_key). Their numeric range
  collides with real CGKeyCodes, which is why MAC_TO_EVDEV (the source
  side) must exclude them.
- Windows virtual keys: winuser.h, the VK_* constants.
- Windows scan codes: PS/2 set-1 make codes as emitted after the USB
  HID-to-PS/2 translation (Microsoft keyboard/scan-code docs). A scan
  code stored as 0xE0xx carries the extended-key prefix E0; SendInput
  wants that prefix expressed as KEYEVENTF_EXTENDEDKEY (see
  win_scan_parts).
"""
from __future__ import annotations

from periflow.messages import EV_KEY

# ---------------------------------------------------------------------------
# Linux evdev key codes (include/uapi/linux/input-event-codes.h).
# ---------------------------------------------------------------------------
KEY_ESC = 0x01
KEY_1 = 0x02
KEY_2 = 0x03
KEY_3 = 0x04
KEY_4 = 0x05
KEY_5 = 0x06
KEY_6 = 0x07
KEY_7 = 0x08
KEY_8 = 0x09
KEY_9 = 0x0A
KEY_0 = 0x0B
KEY_MINUS = 0x0C
KEY_EQUAL = 0x0D
KEY_BACKSPACE = 0x0E
KEY_TAB = 0x0F
KEY_Q = 0x10
KEY_W = 0x11
KEY_E = 0x12
KEY_R = 0x13
KEY_T = 0x14
KEY_Y = 0x15
KEY_U = 0x16
KEY_I = 0x17
KEY_O = 0x18
KEY_P = 0x19
KEY_LEFTBRACE = 0x1A
KEY_RIGHTBRACE = 0x1B
KEY_ENTER = 0x1C
KEY_LEFTCTRL = 0x1D
KEY_A = 0x1E
KEY_S = 0x1F
KEY_D = 0x20
KEY_F = 0x21
KEY_G = 0x22
KEY_H = 0x23
KEY_J = 0x24
KEY_K = 0x25
KEY_L = 0x26
KEY_SEMICOLON = 0x27
KEY_APOSTROPHE = 0x28
KEY_GRAVE = 0x29
KEY_LEFTSHIFT = 0x2A
KEY_BACKSLASH = 0x2B
KEY_Z = 0x2C
KEY_X = 0x2D
KEY_C = 0x2E
KEY_V = 0x2F
KEY_B = 0x30
KEY_N = 0x31
KEY_M = 0x32
KEY_COMMA = 0x33
KEY_DOT = 0x34
KEY_SLASH = 0x35
KEY_RIGHTSHIFT = 0x36
KEY_KPASTERISK = 0x37
KEY_LEFTALT = 0x38
KEY_SPACE = 0x39
KEY_CAPSLOCK = 0x3A
KEY_F1 = 0x3B
KEY_F2 = 0x3C
KEY_F3 = 0x3D
KEY_F4 = 0x3E
KEY_F5 = 0x3F
KEY_F6 = 0x40
KEY_F7 = 0x41
KEY_F8 = 0x42
KEY_F9 = 0x43
KEY_F10 = 0x44
KEY_NUMLOCK = 0x45
KEY_SCROLLLOCK = 0x46
KEY_KP7 = 0x47
KEY_KP8 = 0x48
KEY_KP9 = 0x49
KEY_KPMINUS = 0x4A
KEY_KP4 = 0x4B
KEY_KP5 = 0x4C
KEY_KP6 = 0x4D
KEY_KPPLUS = 0x4E
KEY_KP1 = 0x4F
KEY_KP2 = 0x50
KEY_KP3 = 0x51
KEY_KP0 = 0x52
KEY_KPDOT = 0x53
KEY_102ND = 0x56
KEY_F11 = 0x57
KEY_F12 = 0x58
KEY_KPENTER = 0x60
KEY_RIGHTCTRL = 0x61
KEY_KPSLASH = 0x62
KEY_SYSRQ = 0x63
KEY_RIGHTALT = 0x64
KEY_HOME = 0x66
KEY_UP = 0x67
KEY_PAGEUP = 0x68
KEY_LEFT = 0x69
KEY_RIGHT = 0x6A
KEY_END = 0x6B
KEY_DOWN = 0x6C
KEY_PAGEDOWN = 0x6D
KEY_INSERT = 0x6E
KEY_DELETE = 0x6F
KEY_MUTE = 0x71
KEY_VOLUMEDOWN = 0x72
KEY_VOLUMEUP = 0x73
KEY_PAUSE = 0x77
KEY_LEFTMETA = 0x7D
KEY_RIGHTMETA = 0x7E
KEY_NEXTSONG = 0xA3
KEY_PLAYPAUSE = 0xA4
KEY_PREVIOUSSONG = 0xA5
KEY_STOPCD = 0xA6

# ---------------------------------------------------------------------------
# evdev -> macOS CGKeyCode.
#
# Layout note: the CGKeyCode identifies a KEY POSITION, and the kVK_ANSI_*
# names assume a US ANSI layout. Relaying is positional, which is the
# correct behavior for a KVM: pressing the key that prints "z" on a German
# keyboard arrives as kVK_ANSI_Z and prints "y" on the peer, exactly as if
# that physical keyboard were plugged into it.
#
# Omitted on purpose: KEY_SCROLLLOCK and KEY_INSERT (no such key on Apple
# hardware), KEY_PAUSE (no equivalent; the PC Pause is an E1-prefixed
# PS/2 sequence, not a Mac key), KEY_STOPCD (ev_keymap.h defines no
# NX_KEYTYPE_STOP among the constants cited here).
# ---------------------------------------------------------------------------
EVDEV_TO_MAC: dict[int, int] = {
    KEY_ESC: 0x35,            # kVK_Escape
    KEY_1: 0x12,              # kVK_ANSI_1
    KEY_2: 0x13,              # kVK_ANSI_2
    KEY_3: 0x14,              # kVK_ANSI_3
    KEY_4: 0x15,              # kVK_ANSI_4
    KEY_5: 0x17,              # kVK_ANSI_5
    KEY_6: 0x16,              # kVK_ANSI_6
    KEY_7: 0x1A,              # kVK_ANSI_7
    KEY_8: 0x1C,              # kVK_ANSI_8
    KEY_9: 0x19,              # kVK_ANSI_9
    KEY_0: 0x1D,              # kVK_ANSI_0
    KEY_MINUS: 0x1B,          # kVK_ANSI_Minus
    KEY_EQUAL: 0x18,          # kVK_ANSI_Equal
    KEY_BACKSPACE: 0x33,      # kVK_Delete (the key labelled "delete"; Mac backspace)
    KEY_TAB: 0x30,            # kVK_Tab
    KEY_Q: 0x0C,              # kVK_ANSI_Q
    KEY_W: 0x0D,              # kVK_ANSI_W
    KEY_E: 0x0E,              # kVK_ANSI_E
    KEY_R: 0x0F,              # kVK_ANSI_R
    KEY_T: 0x11,              # kVK_ANSI_T
    KEY_Y: 0x10,              # kVK_ANSI_Y
    KEY_U: 0x20,              # kVK_ANSI_U
    KEY_I: 0x22,              # kVK_ANSI_I
    KEY_O: 0x1F,              # kVK_ANSI_O
    KEY_P: 0x23,              # kVK_ANSI_P
    KEY_LEFTBRACE: 0x21,      # kVK_ANSI_LeftBracket
    KEY_RIGHTBRACE: 0x1E,     # kVK_ANSI_RightBracket
    KEY_ENTER: 0x24,          # kVK_Return
    KEY_LEFTCTRL: 0x3B,       # kVK_Control
    KEY_A: 0x00,              # kVK_ANSI_A
    KEY_S: 0x01,              # kVK_ANSI_S
    KEY_D: 0x02,              # kVK_ANSI_D
    KEY_F: 0x03,              # kVK_ANSI_F
    KEY_G: 0x05,              # kVK_ANSI_G
    KEY_H: 0x04,              # kVK_ANSI_H
    KEY_J: 0x26,              # kVK_ANSI_J
    KEY_K: 0x28,              # kVK_ANSI_K
    KEY_L: 0x25,              # kVK_ANSI_L
    KEY_SEMICOLON: 0x29,      # kVK_ANSI_Semicolon
    KEY_APOSTROPHE: 0x27,     # kVK_ANSI_Quote
    KEY_GRAVE: 0x32,          # kVK_ANSI_Grave
    KEY_LEFTSHIFT: 0x38,      # kVK_Shift
    KEY_BACKSLASH: 0x2A,      # kVK_ANSI_Backslash
    KEY_Z: 0x06,              # kVK_ANSI_Z
    KEY_X: 0x07,              # kVK_ANSI_X
    KEY_C: 0x08,              # kVK_ANSI_C
    KEY_V: 0x09,              # kVK_ANSI_V
    KEY_B: 0x0B,              # kVK_ANSI_B
    KEY_N: 0x2D,              # kVK_ANSI_N
    KEY_M: 0x2E,              # kVK_ANSI_M
    KEY_COMMA: 0x2B,          # kVK_ANSI_Comma
    KEY_DOT: 0x2F,            # kVK_ANSI_Period
    KEY_SLASH: 0x2C,          # kVK_ANSI_Slash
    KEY_RIGHTSHIFT: 0x3C,     # kVK_RightShift
    KEY_KPASTERISK: 0x43,     # kVK_ANSI_KeypadMultiply
    KEY_LEFTALT: 0x3A,        # kVK_Option
    KEY_SPACE: 0x31,          # kVK_Space
    KEY_CAPSLOCK: 0x39,       # kVK_CapsLock
    KEY_F1: 0x7A,             # kVK_F1
    KEY_F2: 0x78,             # kVK_F2
    KEY_F3: 0x63,             # kVK_F3
    KEY_F4: 0x76,             # kVK_F4
    KEY_F5: 0x60,             # kVK_F5
    KEY_F6: 0x61,             # kVK_F6
    KEY_F7: 0x62,             # kVK_F7
    KEY_F8: 0x64,             # kVK_F8
    KEY_F9: 0x65,             # kVK_F9
    KEY_F10: 0x6D,            # kVK_F10
    KEY_NUMLOCK: 0x47,        # kVK_ANSI_KeypadClear; [layout] Apple keyboards put Clear here
    KEY_KP7: 0x59,            # kVK_ANSI_Keypad7
    KEY_KP8: 0x5B,            # kVK_ANSI_Keypad8
    KEY_KP9: 0x5C,            # kVK_ANSI_Keypad9
    KEY_KPMINUS: 0x4E,        # kVK_ANSI_KeypadMinus
    KEY_KP4: 0x56,            # kVK_ANSI_Keypad4
    KEY_KP5: 0x57,            # kVK_ANSI_Keypad5
    KEY_KP6: 0x58,            # kVK_ANSI_Keypad6
    KEY_KPPLUS: 0x45,         # kVK_ANSI_KeypadPlus
    KEY_KP1: 0x53,            # kVK_ANSI_Keypad1
    KEY_KP2: 0x54,            # kVK_ANSI_Keypad2
    KEY_KP3: 0x55,            # kVK_ANSI_Keypad3
    KEY_KP0: 0x52,            # kVK_ANSI_Keypad0
    KEY_KPDOT: 0x41,          # kVK_ANSI_KeypadDecimal
    KEY_102ND: 0x0A,          # kVK_ISO_Section; [layout] the ISO extra key, absent on ANSI boards
    KEY_F11: 0x67,            # kVK_F11
    KEY_F12: 0x6F,            # kVK_F12
    KEY_KPENTER: 0x4C,        # kVK_ANSI_KeypadEnter
    KEY_RIGHTCTRL: 0x3E,      # kVK_RightControl
    KEY_KPSLASH: 0x4B,        # kVK_ANSI_KeypadDivide
    KEY_SYSRQ: 0x69,          # kVK_F13; [approximation] PrintScreen acts as F13 on Macs
    KEY_RIGHTALT: 0x3D,       # kVK_RightOption
    KEY_HOME: 0x73,           # kVK_Home
    KEY_UP: 0x7E,             # kVK_UpArrow
    KEY_PAGEUP: 0x74,         # kVK_PageUp
    KEY_LEFT: 0x7B,           # kVK_LeftArrow
    KEY_RIGHT: 0x7C,          # kVK_RightArrow
    KEY_END: 0x77,            # kVK_End
    KEY_DOWN: 0x7D,           # kVK_DownArrow
    KEY_PAGEDOWN: 0x79,       # kVK_PageDown
    KEY_DELETE: 0x75,         # kVK_ForwardDelete
    KEY_LEFTMETA: 0x37,       # kVK_Command
    KEY_RIGHTMETA: 0x36,      # kVK_RightCommand
    # Consumer keys: NX_KEYTYPE_* values (IOKit hidsystem ev_keymap.h).
    # The sink posts these as NSSystemDefined events, not keystrokes.
    KEY_MUTE: 0x07,           # NX_KEYTYPE_MUTE
    KEY_VOLUMEDOWN: 0x01,     # NX_KEYTYPE_SOUND_DOWN
    KEY_VOLUMEUP: 0x00,       # NX_KEYTYPE_SOUND_UP
    KEY_NEXTSONG: 0x11,       # NX_KEYTYPE_NEXT
    KEY_PLAYPAUSE: 0x10,      # NX_KEYTYPE_PLAY
    KEY_PREVIOUSSONG: 0x12,   # NX_KEYTYPE_PREVIOUS
}

# The evdev codes whose macOS value is an NX_KEYTYPE, not a CGKeyCode.
# MAC_TO_EVDEV must exclude them: NX values collide with real CGKeyCodes.
MAC_CONSUMER_CODES = frozenset(
    {KEY_MUTE, KEY_VOLUMEDOWN, KEY_VOLUMEUP, KEY_NEXTSONG, KEY_PLAYPAUSE, KEY_PREVIOUSSONG}
)

# CGKeyCode -> evdev code, for the keyboard tap (keyDown/keyUp events).
MAC_TO_EVDEV: dict[int, int] = {
    mac: code for code, mac in EVDEV_TO_MAC.items() if code not in MAC_CONSUMER_CODES
}

# NX_KEYTYPE -> evdev code, for the NSSystemDefined media key events.
NX_TO_EVDEV: dict[int, int] = {
    mac: code for code, mac in EVDEV_TO_MAC.items() if code in MAC_CONSUMER_CODES
}

# ---------------------------------------------------------------------------
# evdev -> Windows (virtual key, scan code).
#
# The scan code is the PS/2 set-1 make code; 0xE0xx means the extended-key
# prefix E0, which SendInput expresses as KEYEVENTF_EXTENDEDKEY. Virtual
# keys are listed for documentation and diagnosis: injection is
# scan-code driven (KEYEVENTF_SCANCODE), which keeps it positional, and
# VK_OEM_* names assume a US layout.
#
# Omitted on purpose: KEY_PAUSE (the PS/2 Pause make code is an
# E1-prefixed multi-byte sequence that a single KEYEVENTF_SCANCODE
# SendInput cannot express).
# ---------------------------------------------------------------------------
EVDEV_TO_WIN: dict[int, tuple[int, int]] = {
    KEY_ESC: (0x1B, 0x01),          # VK_ESCAPE
    KEY_1: (0x30, 0x02),            # '1'
    KEY_2: (0x31, 0x03),            # '2'
    KEY_3: (0x32, 0x04),            # '3'
    KEY_4: (0x33, 0x05),            # '4'
    KEY_5: (0x34, 0x06),            # '5'
    KEY_6: (0x35, 0x07),            # '6'
    KEY_7: (0x36, 0x08),            # '7'
    KEY_8: (0x37, 0x09),            # '8'
    KEY_9: (0x38, 0x0A),            # '9'
    KEY_0: (0x39, 0x0B),            # '0'
    KEY_MINUS: (0xBD, 0x0C),        # VK_OEM_MINUS
    KEY_EQUAL: (0xBB, 0x0D),        # VK_OEM_PLUS
    KEY_BACKSPACE: (0x08, 0x0E),    # VK_BACK
    KEY_TAB: (0x09, 0x0F),          # VK_TAB
    KEY_Q: (0x51, 0x10),            # 'Q'
    KEY_W: (0x57, 0x11),            # 'W'
    KEY_E: (0x45, 0x12),            # 'E'
    KEY_R: (0x52, 0x13),            # 'R'
    KEY_T: (0x54, 0x14),            # 'T'
    KEY_Y: (0x59, 0x15),            # 'Y'
    KEY_U: (0x55, 0x16),            # 'U'
    KEY_I: (0x49, 0x17),            # 'I'
    KEY_O: (0x4F, 0x18),            # 'O'
    KEY_P: (0x50, 0x19),            # 'P'
    KEY_LEFTBRACE: (0xDB, 0x1A),    # VK_OEM_4 ('[' on US)
    KEY_RIGHTBRACE: (0xDD, 0x1B),   # VK_OEM_6 (']' on US)
    KEY_ENTER: (0x0D, 0x1C),        # VK_RETURN
    KEY_LEFTCTRL: (0xA2, 0x1D),     # VK_LCONTROL
    KEY_A: (0x41, 0x1E),            # 'A'
    KEY_S: (0x53, 0x1F),            # 'S'
    KEY_D: (0x44, 0x20),            # 'D'
    KEY_F: (0x46, 0x21),            # 'F'
    KEY_G: (0x47, 0x22),            # 'G'
    KEY_H: (0x48, 0x23),            # 'H'
    KEY_J: (0x4A, 0x24),            # 'J'
    KEY_K: (0x4B, 0x25),            # 'K'
    KEY_L: (0x4C, 0x26),            # 'L'
    KEY_SEMICOLON: (0xBA, 0x27),    # VK_OEM_1 (';' on US)
    KEY_APOSTROPHE: (0xDE, 0x28),   # VK_OEM_7 ('\'' on US)
    KEY_GRAVE: (0xC0, 0x29),        # VK_OEM_3 ('`' on US)
    KEY_LEFTSHIFT: (0xA0, 0x2A),    # VK_LSHIFT
    KEY_BACKSLASH: (0xDC, 0x2B),    # VK_OEM_5 ('\\' on US)
    KEY_Z: (0x5A, 0x2C),            # 'Z'
    KEY_X: (0x58, 0x2D),            # 'X'
    KEY_C: (0x43, 0x2E),            # 'C'
    KEY_V: (0x56, 0x2F),            # 'V'
    KEY_B: (0x42, 0x30),            # 'B'
    KEY_N: (0x4E, 0x31),            # 'N'
    KEY_M: (0x4D, 0x32),            # 'M'
    KEY_COMMA: (0xBC, 0x33),        # VK_OEM_COMMA
    KEY_DOT: (0xBE, 0x34),          # VK_OEM_PERIOD
    KEY_SLASH: (0xBF, 0x35),       # VK_OEM_2 ('/' on US)
    KEY_RIGHTSHIFT: (0xA1, 0x36),   # VK_RSHIFT
    KEY_KPASTERISK: (0x6A, 0x37),   # VK_MULTIPLY
    KEY_LEFTALT: (0xA4, 0x38),      # VK_LMENU (left Alt)
    KEY_SPACE: (0x20, 0x39),       # VK_SPACE
    KEY_CAPSLOCK: (0x14, 0x3A),    # VK_CAPITAL
    KEY_F1: (0x70, 0x3B),          # VK_F1
    KEY_F2: (0x71, 0x3C),          # VK_F2
    KEY_F3: (0x72, 0x3D),          # VK_F3
    KEY_F4: (0x73, 0x3E),          # VK_F4
    KEY_F5: (0x74, 0x3F),          # VK_F5
    KEY_F6: (0x75, 0x40),          # VK_F6
    KEY_F7: (0x76, 0x41),          # VK_F7
    KEY_F8: (0x77, 0x42),          # VK_F8
    KEY_F9: (0x78, 0x43),          # VK_F9
    KEY_F10: (0x79, 0x44),         # VK_F10
    KEY_NUMLOCK: (0x90, 0x45),     # VK_NUMLOCK
    KEY_SCROLLLOCK: (0x91, 0x46),  # VK_SCROLL
    KEY_KP7: (0x67, 0x47),         # VK_NUMPAD7
    KEY_KP8: (0x68, 0x48),         # VK_NUMPAD8
    KEY_KP9: (0x69, 0x49),         # VK_NUMPAD9
    KEY_KPMINUS: (0x6D, 0x4A),     # VK_SUBTRACT
    KEY_KP4: (0x64, 0x4B),         # VK_NUMPAD4
    KEY_KP5: (0x65, 0x4C),         # VK_NUMPAD5
    KEY_KP6: (0x66, 0x4D),         # VK_NUMPAD6
    KEY_KPPLUS: (0x6B, 0x4E),      # VK_ADD
    KEY_KP1: (0x61, 0x4F),         # VK_NUMPAD1
    KEY_KP2: (0x62, 0x50),         # VK_NUMPAD2
    KEY_KP3: (0x63, 0x51),         # VK_NUMPAD3
    KEY_KP0: (0x60, 0x52),         # VK_NUMPAD0
    KEY_KPDOT: (0x6E, 0x53),       # VK_DECIMAL
    KEY_102ND: (0xE2, 0x56),       # VK_OEM_102; [layout] the ISO extra key
    KEY_F11: (0x7A, 0x57),         # VK_F11
    KEY_F12: (0x7B, 0x58),         # VK_F12
    KEY_KPENTER: (0x0D, 0xE01C),   # VK_RETURN, extended
    KEY_RIGHTCTRL: (0xA3, 0xE01D),  # VK_RCONTROL, extended
    KEY_KPSLASH: (0x6F, 0xE035),   # VK_DIVIDE, extended
    KEY_SYSRQ: (0x2C, 0xE037),     # VK_SNAPSHOT (PrintScreen), extended
    KEY_RIGHTALT: (0xA5, 0xE038),   # VK_RMENU (right Alt/AltGr), extended
    KEY_HOME: (0x24, 0xE047),      # VK_HOME, extended
    KEY_UP: (0x26, 0xE048),        # VK_UP, extended
    KEY_PAGEUP: (0x21, 0xE049),    # VK_PRIOR, extended
    KEY_LEFT: (0x25, 0xE04B),      # VK_LEFT, extended
    KEY_RIGHT: (0x27, 0xE04D),     # VK_RIGHT, extended
    KEY_END: (0x23, 0xE04F),       # VK_END, extended
    KEY_DOWN: (0x28, 0xE050),      # VK_DOWN, extended
    KEY_PAGEDOWN: (0x22, 0xE051),  # VK_NEXT, extended
    KEY_INSERT: (0x2D, 0xE052),    # VK_INSERT, extended
    KEY_DELETE: (0x2E, 0xE053),    # VK_DELETE, extended
    KEY_LEFTMETA: (0x5B, 0xE05B),  # VK_LWIN, extended
    KEY_RIGHTMETA: (0x5C, 0xE05C),  # VK_RWIN, extended
    # Consumer keys: multimedia scan codes from the USB HID-to-PS/2
    # translation table (usage -> E0-prefixed make code).
    KEY_MUTE: (0xAD, 0xE020),       # VK_VOLUME_MUTE
    KEY_VOLUMEDOWN: (0xAE, 0xE02E),  # VK_VOLUME_DOWN
    KEY_VOLUMEUP: (0xAF, 0xE030),   # VK_VOLUME_UP
    KEY_NEXTSONG: (0xB0, 0xE019),    # VK_MEDIA_NEXT_TRACK
    KEY_PLAYPAUSE: (0xB3, 0xE022),   # VK_MEDIA_PLAY_PAUSE
    KEY_PREVIOUSSONG: (0xB1, 0xE010),  # VK_MEDIA_PREV_TRACK
    KEY_STOPCD: (0xB2, 0xE024),      # VK_MEDIA_STOP
}

# (virtual key, scan code) -> evdev code, for the low-level keyboard hook.
WIN_TO_EVDEV: dict[tuple[int, int], int] = {
    vk_scan: code for code, vk_scan in EVDEV_TO_WIN.items()
}


# ---------------------------------------------------------------------------
# Pure helpers, shared by the platform adapters.
# ---------------------------------------------------------------------------
def is_down(v: int) -> bool:
    """evdev key value semantics: 1 press, 2 autorepeat, 0 release."""
    return v != 0


class HeldKeys:
    """Which evdev key codes are currently down.

    Every KeySource and KeySink owns one. stop() must drain it and emit or
    inject a key-up per held code, so a relay that ends mid-chord never
    leaves a stuck key on the peer (KeySource/KeySink protocols in
    periflow/input/__init__.py).
    """

    def __init__(self) -> None:
        self._down: dict[int, int] = {}

    def note(self, code: int, v: int) -> None:
        """Record one key event value: 0 releases, anything else presses."""
        if v:
            self._down[code] = v
        else:
            self._down.pop(code, None)

    def codes(self) -> tuple[int, ...]:
        """Held codes, sorted so stop() order is deterministic."""
        return tuple(sorted(self._down))

    def release_all(self) -> tuple[tuple[int, int], ...]:
        """Drain and return one (code, 0) release pair per held key."""
        releases = tuple((code, 0) for code in sorted(self._down))
        self._down.clear()
        return releases


def caps_for(table: dict[int, object]) -> tuple[tuple[int, int], ...]:
    """Advertised caps for one translation table: every (EV_KEY, code) it maps."""
    return tuple((EV_KEY, code) for code in sorted(table))


def injectable_caps(
    caps: tuple[tuple[int, int], ...], table: dict[int, object]
) -> tuple[tuple[tuple[int, int], ...], tuple[tuple[int, int], ...]]:
    """Split caps into (pairs the table can inject, pairs it cannot).

    The sink uses this at start(): a peer advertising an exotic key (a vendor
    media button, EV_MSC) is a warning, not a fatal error, but an empty
    supported set means the relay cannot type anything.
    """
    supported: list[tuple[int, int]] = []
    missing: list[tuple[int, int]] = []
    for t, c in caps:
        if t == EV_KEY and c in table:
            supported.append((t, c))
        else:
            missing.append((t, c))
    return tuple(supported), tuple(missing)


# ---------------------------------------------------------------------------
# macOS-side helpers.
# ---------------------------------------------------------------------------
_MAC_MODIFIERS: dict[int, tuple[int, int]] = {
    # kVK_* keycode (Events.h) -> (evdev code, CGEventFlags bit (CGEvent.h)).
    0x38: (KEY_LEFTSHIFT, 0x00020000),    # kVK_Shift, kCGEventFlagMaskShift
    0x3C: (KEY_RIGHTSHIFT, 0x00020000),   # kVK_RightShift
    0x3A: (KEY_LEFTALT, 0x00080000),     # kVK_Option, kCGEventFlagMaskAlternate
    0x3D: (KEY_RIGHTALT, 0x00080000),    # kVK_RightOption
    0x3B: (KEY_LEFTCTRL, 0x00040000),    # kVK_Control, kCGEventFlagMaskControl
    0x3E: (KEY_RIGHTCTRL, 0x00040000),   # kVK_RightControl
    0x37: (KEY_LEFTMETA, 0x00100000),    # kVK_Command, kCGEventFlagMaskCommand
    0x36: (KEY_RIGHTMETA, 0x00100000),   # kVK_RightCommand
    0x39: (KEY_CAPSLOCK, 0x00010000),    # kVK_CapsLock, kCGEventFlagMaskAlphaLocked
}


def mac_modifier_event(keycode: int, flags: int) -> tuple[int, int] | None:
    """One flagsChanged event -> (evdev code, 1 if now down else 0), or None.

    Caps lock is the odd one out: macOS reports lock STATE, not a held key,
    so each toggle yields a single event carrying the lock bit's new value.
    There is no clean release; sinks must not wait for one.
    """
    entry = _MAC_MODIFIERS.get(keycode)
    if entry is None:
        return None
    code, bit = entry
    return code, 1 if flags & bit else 0


# NSEvent data1 key-state byte of a media key event (community-documented;
# see the flagged uncertainties in docs/platform-notes.md).
_NX_MEDIA_DOWN = 0xA0
_NX_MEDIA_UP = 0xB0


def mac_media_data1(keytype: int, down: bool) -> int:
    """The NSEvent data1 word to synthesize one media key event."""
    state = _NX_MEDIA_DOWN if down else _NX_MEDIA_UP
    return ((keytype & 0xFF) << 16) | (state << 8)


def mac_media_event(data1: int) -> tuple[int, int] | None:
    """One NSSystemDefined media event -> (evdev code, value), or None."""
    keytype = (data1 >> 16) & 0xFF
    code = NX_TO_EVDEV.get(keytype)
    if code is None:
        return None
    return code, 1 if ((data1 >> 8) & 0xFF) == _NX_MEDIA_DOWN else 0


# ---------------------------------------------------------------------------
# Windows-side helpers.
# ---------------------------------------------------------------------------
def win_scan_parts(scan: int) -> tuple[int, bool]:
    """Split a table scan code into (wScan byte, needs KEYEVENTF_EXTENDEDKEY)."""
    return scan & 0xFF, scan >= 0xE000


def win_ll_to_evdev(vk: int, scan: int, extended: bool) -> int | None:
    """Low-level hook (vkCode, scanCode, LLKHF_EXTENDED) -> evdev code.

    The hook reports extended keys with the E0 prefix stripped into the
    flags bit, so rebuild the full scan code before the table lookup.
    """
    full = (0xE000 | (scan & 0xFF)) if extended else scan
    return WIN_TO_EVDEV.get((vk, full))
