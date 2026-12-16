"""Table-driven spot checks of the keymaps against documented constants.

Every asserted value is copied from the cited public header
(HIToolbox Events.h for CGKeyCodes, IOKit ev_keymap.h for NX_KEYTYPE,
winuser.h for VK_*), not from our own table, so a transcription error
in periflow/input/keymaps.py fails here. The scrambled digit and
F-key rows are included on purpose: they are where naive tables go
wrong. Pure data, no native imports.
"""
from __future__ import annotations

from periflow.input import keymaps as km

# --- macOS: CGKeyCodes (HIToolbox Events.h) -------------------------------


def test_mac_letters():
    # The ANSI letter block, including the scrambled A-row/H/G positions.
    assert km.EVDEV_TO_MAC[km.KEY_A] == 0x00  # kVK_ANSI_A
    assert km.EVDEV_TO_MAC[km.KEY_G] == 0x05  # kVK_ANSI_G
    assert km.EVDEV_TO_MAC[km.KEY_H] == 0x04  # kVK_ANSI_H (before G!)
    assert km.EVDEV_TO_MAC[km.KEY_Q] == 0x0C  # kVK_ANSI_Q
    assert km.EVDEV_TO_MAC[km.KEY_Y] == 0x10  # kVK_ANSI_Y
    assert km.EVDEV_TO_MAC[km.KEY_P] == 0x23  # kVK_ANSI_P
    assert km.EVDEV_TO_MAC[km.KEY_N] == 0x2D  # kVK_ANSI_N
    assert km.EVDEV_TO_MAC[km.KEY_M] == 0x2E  # kVK_ANSI_M
    assert km.EVDEV_TO_MAC[km.KEY_Z] == 0x06  # kVK_ANSI_Z


def test_mac_digit_row_is_scrambled():
    assert km.EVDEV_TO_MAC[km.KEY_1] == 0x12  # kVK_ANSI_1
    assert km.EVDEV_TO_MAC[km.KEY_5] == 0x17  # kVK_ANSI_5
    assert km.EVDEV_TO_MAC[km.KEY_6] == 0x16  # kVK_ANSI_6 (before 5!)
    assert km.EVDEV_TO_MAC[km.KEY_7] == 0x1A  # kVK_ANSI_7
    assert km.EVDEV_TO_MAC[km.KEY_8] == 0x1C  # kVK_ANSI_8
    assert km.EVDEV_TO_MAC[km.KEY_9] == 0x19  # kVK_ANSI_9
    assert km.EVDEV_TO_MAC[km.KEY_0] == 0x1D  # kVK_ANSI_0


def test_mac_punctuation():
    assert km.EVDEV_TO_MAC[km.KEY_MINUS] == 0x1B      # kVK_ANSI_Minus
    assert km.EVDEV_TO_MAC[km.KEY_EQUAL] == 0x18     # kVK_ANSI_Equal
    assert km.EVDEV_TO_MAC[km.KEY_LEFTBRACE] == 0x21   # kVK_ANSI_LeftBracket
    assert km.EVDEV_TO_MAC[km.KEY_RIGHTBRACE] == 0x1E  # kVK_ANSI_RightBracket
    assert km.EVDEV_TO_MAC[km.KEY_SEMICOLON] == 0x29  # kVK_ANSI_Semicolon
    assert km.EVDEV_TO_MAC[km.KEY_APOSTROPHE] == 0x27  # kVK_ANSI_Quote
    assert km.EVDEV_TO_MAC[km.KEY_GRAVE] == 0x32     # kVK_ANSI_Grave
    assert km.EVDEV_TO_MAC[km.KEY_BACKSLASH] == 0x2A  # kVK_ANSI_Backslash
    assert km.EVDEV_TO_MAC[km.KEY_COMMA] == 0x2B     # kVK_ANSI_Comma
    assert km.EVDEV_TO_MAC[km.KEY_DOT] == 0x2F       # kVK_ANSI_Period
    assert km.EVDEV_TO_MAC[km.KEY_SLASH] == 0x2C     # kVK_ANSI_Slash
    assert km.EVDEV_TO_MAC[km.KEY_SPACE] == 0x31     # kVK_Space


def test_mac_control_keys():
    assert km.EVDEV_TO_MAC[km.KEY_ESC] == 0x35          # kVK_Escape
    assert km.EVDEV_TO_MAC[km.KEY_BACKSPACE] == 0x33    # kVK_Delete (backspace)
    assert km.EVDEV_TO_MAC[km.KEY_TAB] == 0x30          # kVK_Tab
    assert km.EVDEV_TO_MAC[km.KEY_ENTER] == 0x24        # kVK_Return
    assert km.EVDEV_TO_MAC[km.KEY_DELETE] == 0x75       # kVK_ForwardDelete
    assert km.EVDEV_TO_MAC[km.KEY_CAPSLOCK] == 0x39     # kVK_CapsLock
    assert km.EVDEV_TO_MAC[km.KEY_NUMLOCK] == 0x47       # kVK_ANSI_KeypadClear
    assert km.EVDEV_TO_MAC[km.KEY_KPENTER] == 0x4C       # kVK_ANSI_KeypadEnter


def test_mac_modifiers_both_sides():
    assert km.EVDEV_TO_MAC[km.KEY_LEFTSHIFT] == 0x38    # kVK_Shift
    assert km.EVDEV_TO_MAC[km.KEY_RIGHTSHIFT] == 0x3C   # kVK_RightShift
    assert km.EVDEV_TO_MAC[km.KEY_LEFTALT] == 0x3A      # kVK_Option
    assert km.EVDEV_TO_MAC[km.KEY_RIGHTALT] == 0x3D     # kVK_RightOption
    assert km.EVDEV_TO_MAC[km.KEY_LEFTCTRL] == 0x3B     # kVK_Control
    assert km.EVDEV_TO_MAC[km.KEY_RIGHTCTRL] == 0x3E    # kVK_RightControl
    assert km.EVDEV_TO_MAC[km.KEY_LEFTMETA] == 0x37     # kVK_Command
    assert km.EVDEV_TO_MAC[km.KEY_RIGHTMETA] == 0x36    # kVK_RightCommand


def test_mac_navigation():
    assert km.EVDEV_TO_MAC[km.KEY_HOME] == 0x73       # kVK_Home
    assert km.EVDEV_TO_MAC[km.KEY_UP] == 0x7E         # kVK_UpArrow
    assert km.EVDEV_TO_MAC[km.KEY_PAGEUP] == 0x74     # kVK_PageUp
    assert km.EVDEV_TO_MAC[km.KEY_LEFT] == 0x7B       # kVK_LeftArrow
    assert km.EVDEV_TO_MAC[km.KEY_RIGHT] == 0x7C      # kVK_RightArrow
    assert km.EVDEV_TO_MAC[km.KEY_END] == 0x77        # kVK_End
    assert km.EVDEV_TO_MAC[km.KEY_DOWN] == 0x7D       # kVK_DownArrow
    assert km.EVDEV_TO_MAC[km.KEY_PAGEDOWN] == 0x79   # kVK_PageDown


def test_mac_function_keys_are_scrambled():
    assert km.EVDEV_TO_MAC[km.KEY_F1] == 0x7A   # kVK_F1
    assert km.EVDEV_TO_MAC[km.KEY_F2] == 0x78   # kVK_F2
    assert km.EVDEV_TO_MAC[km.KEY_F3] == 0x63   # kVK_F3
    assert km.EVDEV_TO_MAC[km.KEY_F5] == 0x60   # kVK_F5
    assert km.EVDEV_TO_MAC[km.KEY_F8] == 0x64   # kVK_F8
    assert km.EVDEV_TO_MAC[km.KEY_F10] == 0x6D  # kVK_F10
    assert km.EVDEV_TO_MAC[km.KEY_F11] == 0x67  # kVK_F11
    assert km.EVDEV_TO_MAC[km.KEY_F12] == 0x6F  # kVK_F12


def test_mac_consumer_keys_are_nx_keytypes():
    # IOKit hidsystem ev_keymap.h, not CGKeyCodes.
    assert km.EVDEV_TO_MAC[km.KEY_VOLUMEUP] == 0x00       # NX_KEYTYPE_SOUND_UP
    assert km.EVDEV_TO_MAC[km.KEY_VOLUMEDOWN] == 0x01     # NX_KEYTYPE_SOUND_DOWN
    assert km.EVDEV_TO_MAC[km.KEY_MUTE] == 0x07           # NX_KEYTYPE_MUTE
    assert km.EVDEV_TO_MAC[km.KEY_PLAYPAUSE] == 0x10      # NX_KEYTYPE_PLAY
    assert km.EVDEV_TO_MAC[km.KEY_NEXTSONG] == 0x11       # NX_KEYTYPE_NEXT
    assert km.EVDEV_TO_MAC[km.KEY_PREVIOUSSONG] == 0x12   # NX_KEYTYPE_PREVIOUS


def test_mac_documented_omissions():
    # No Apple key exists for these; the omissions are documented, not lost.
    for code in (km.KEY_SCROLLLOCK, km.KEY_INSERT, km.KEY_PAUSE, km.KEY_STOPCD):
        assert code not in km.EVDEV_TO_MAC


# --- Windows: VK_* (winuser.h) and PS/2 set-1 scan codes --------------------


def test_win_letters_and_digits():
    assert km.EVDEV_TO_WIN[km.KEY_A] == (0x41, 0x1E)
    assert km.EVDEV_TO_WIN[km.KEY_Z] == (0x5A, 0x2C)
    assert km.EVDEV_TO_WIN[km.KEY_M] == (0x4D, 0x32)
    assert km.EVDEV_TO_WIN[km.KEY_1] == (0x30, 0x02)
    assert km.EVDEV_TO_WIN[km.KEY_0] == (0x39, 0x0B)


def test_win_control_keys():
    assert km.EVDEV_TO_WIN[km.KEY_ESC] == (0x1B, 0x01)        # VK_ESCAPE
    assert km.EVDEV_TO_WIN[km.KEY_BACKSPACE] == (0x08, 0x0E)  # VK_BACK
    assert km.EVDEV_TO_WIN[km.KEY_TAB] == (0x09, 0x0F)       # VK_TAB
    assert km.EVDEV_TO_WIN[km.KEY_ENTER] == (0x0D, 0x1C)      # VK_RETURN
    assert km.EVDEV_TO_WIN[km.KEY_SPACE] == (0x20, 0x39)      # VK_SPACE
    assert km.EVDEV_TO_WIN[km.KEY_DELETE] == (0x2E, 0xE053)   # VK_DELETE, extended


def test_win_punctuation_is_oem_block():
    assert km.EVDEV_TO_WIN[km.KEY_MINUS] == (0xBD, 0x0C)    # VK_OEM_MINUS
    assert km.EVDEV_TO_WIN[km.KEY_EQUAL] == (0xBB, 0x0D)   # VK_OEM_PLUS
    assert km.EVDEV_TO_WIN[km.KEY_LEFTBRACE] == (0xDB, 0x1A)   # VK_OEM_4
    assert km.EVDEV_TO_WIN[km.KEY_RIGHTBRACE] == (0xDD, 0x1B)  # VK_OEM_6
    assert km.EVDEV_TO_WIN[km.KEY_SEMICOLON] == (0xBA, 0x27)   # VK_OEM_1
    assert km.EVDEV_TO_WIN[km.KEY_APOSTROPHE] == (0xDE, 0x28)  # VK_OEM_7
    assert km.EVDEV_TO_WIN[km.KEY_GRAVE] == (0xC0, 0x29)    # VK_OEM_3
    assert km.EVDEV_TO_WIN[km.KEY_BACKSLASH] == (0xDC, 0x2B)   # VK_OEM_5
    assert km.EVDEV_TO_WIN[km.KEY_COMMA] == (0xBC, 0x33)    # VK_OEM_COMMA
    assert km.EVDEV_TO_WIN[km.KEY_DOT] == (0xBE, 0x34)     # VK_OEM_PERIOD
    assert km.EVDEV_TO_WIN[km.KEY_SLASH] == (0xBF, 0x35)   # VK_OEM_2


def test_win_modifiers_both_sides():
    assert km.EVDEV_TO_WIN[km.KEY_LEFTSHIFT] == (0xA0, 0x2A)     # VK_LSHIFT
    assert km.EVDEV_TO_WIN[km.KEY_RIGHTSHIFT] == (0xA1, 0x36)   # VK_RSHIFT
    assert km.EVDEV_TO_WIN[km.KEY_LEFTCTRL] == (0xA2, 0x1D)      # VK_LCONTROL
    assert km.EVDEV_TO_WIN[km.KEY_RIGHTCTRL] == (0xA3, 0xE01D)   # VK_RCONTROL, ext
    assert km.EVDEV_TO_WIN[km.KEY_LEFTALT] == (0xA4, 0x38)      # VK_LMENU
    assert km.EVDEV_TO_WIN[km.KEY_RIGHTALT] == (0xA5, 0xE038)   # VK_RMENU, ext
    assert km.EVDEV_TO_WIN[km.KEY_LEFTMETA] == (0x5B, 0xE05B)    # VK_LWIN, ext
    assert km.EVDEV_TO_WIN[km.KEY_RIGHTMETA] == (0x5C, 0xE05C)  # VK_RWIN, ext


def test_win_navigation_is_extended():
    assert km.EVDEV_TO_WIN[km.KEY_HOME] == (0x24, 0xE047)    # VK_HOME
    assert km.EVDEV_TO_WIN[km.KEY_UP] == (0x26, 0xE048)      # VK_UP
    assert km.EVDEV_TO_WIN[km.KEY_PAGEUP] == (0x21, 0xE049)  # VK_PRIOR
    assert km.EVDEV_TO_WIN[km.KEY_LEFT] == (0x25, 0xE04B)    # VK_LEFT
    assert km.EVDEV_TO_WIN[km.KEY_RIGHT] == (0x27, 0xE04D)   # VK_RIGHT
    assert km.EVDEV_TO_WIN[km.KEY_END] == (0x23, 0xE04F)     # VK_END
    assert km.EVDEV_TO_WIN[km.KEY_DOWN] == (0x28, 0xE050)    # VK_DOWN
    assert km.EVDEV_TO_WIN[km.KEY_PAGEDOWN] == (0x22, 0xE051)  # VK_NEXT
    assert km.EVDEV_TO_WIN[km.KEY_INSERT] == (0x2D, 0xE052)  # VK_INSERT


def test_win_function_keys():
    assert km.EVDEV_TO_WIN[km.KEY_F1] == (0x70, 0x3B)
    assert km.EVDEV_TO_WIN[km.KEY_F10] == (0x79, 0x44)
    assert km.EVDEV_TO_WIN[km.KEY_F11] == (0x7A, 0x57)
    assert km.EVDEV_TO_WIN[km.KEY_F12] == (0x7B, 0x58)


def test_win_consumer_keys():
    # Multimedia scan codes from the USB HID-to-PS/2 translation table.
    assert km.EVDEV_TO_WIN[km.KEY_MUTE] == (0xAD, 0xE020)        # VK_VOLUME_MUTE
    assert km.EVDEV_TO_WIN[km.KEY_VOLUMEDOWN] == (0xAE, 0xE02E)  # VK_VOLUME_DOWN
    assert km.EVDEV_TO_WIN[km.KEY_VOLUMEUP] == (0xAF, 0xE030)   # VK_VOLUME_UP
    assert km.EVDEV_TO_WIN[km.KEY_NEXTSONG] == (0xB0, 0xE019)   # VK_MEDIA_NEXT_TRACK
    assert km.EVDEV_TO_WIN[km.KEY_PLAYPAUSE] == (0xB3, 0xE022)  # VK_MEDIA_PLAY_PAUSE
    assert km.EVDEV_TO_WIN[km.KEY_PREVIOUSSONG] == (0xB1, 0xE010)  # VK_MEDIA_PREV_TRACK
    assert km.EVDEV_TO_WIN[km.KEY_STOPCD] == (0xB2, 0xE024)     # VK_MEDIA_STOP


def test_win_documented_omission():
    assert km.KEY_PAUSE not in km.EVDEV_TO_WIN


# --- Coverage: the required key groups exist in both tables ----------------
_LETTERS = [
    km.KEY_A, km.KEY_B, km.KEY_C, km.KEY_D, km.KEY_E, km.KEY_F, km.KEY_G,
    km.KEY_H, km.KEY_I, km.KEY_J, km.KEY_K, km.KEY_L, km.KEY_M, km.KEY_N,
    km.KEY_O, km.KEY_P, km.KEY_Q, km.KEY_R, km.KEY_S, km.KEY_T, km.KEY_U,
    km.KEY_V, km.KEY_W, km.KEY_X, km.KEY_Y, km.KEY_Z,
]
_DIGITS = [km.KEY_1, km.KEY_2, km.KEY_3, km.KEY_4, km.KEY_5,
           km.KEY_6, km.KEY_7, km.KEY_8, km.KEY_9, km.KEY_0]
_REQUIRED = _LETTERS + _DIGITS + [
    km.KEY_MINUS, km.KEY_EQUAL, km.KEY_LEFTBRACE, km.KEY_RIGHTBRACE,
    km.KEY_SEMICOLON, km.KEY_APOSTROPHE, km.KEY_GRAVE, km.KEY_BACKSLASH,
    km.KEY_COMMA, km.KEY_DOT, km.KEY_SLASH, km.KEY_SPACE, km.KEY_ENTER,
    km.KEY_TAB, km.KEY_BACKSPACE, km.KEY_DELETE, km.KEY_ESC,
    km.KEY_LEFTCTRL, km.KEY_RIGHTCTRL, km.KEY_LEFTSHIFT, km.KEY_RIGHTSHIFT,
    km.KEY_LEFTALT, km.KEY_RIGHTALT, km.KEY_LEFTMETA, km.KEY_RIGHTMETA,
    km.KEY_UP, km.KEY_DOWN, km.KEY_LEFT, km.KEY_RIGHT, km.KEY_HOME,
    km.KEY_END, km.KEY_PAGEUP, km.KEY_PAGEDOWN,
] + [getattr(km, f"KEY_F{i}") for i in range(1, 13)] + [
    km.KEY_MUTE, km.KEY_VOLUMEDOWN, km.KEY_VOLUMEUP,
    km.KEY_PLAYPAUSE, km.KEY_NEXTSONG, km.KEY_PREVIOUSSONG,
]


def test_required_keys_covered_by_both_tables():
    missing_mac = [hex(c) for c in _REQUIRED if c not in km.EVDEV_TO_MAC]
    missing_win = [hex(c) for c in _REQUIRED if c not in km.EVDEV_TO_WIN]
    assert not missing_mac, f"mac table missing: {missing_mac}"
    assert not missing_win, f"win table missing: {missing_win}"


# --- Table integrity and inverses ------------------------------------------


def test_mac_inverse_excludes_consumer_codes_and_is_lossless():
    non_consumer = [c for c in km.EVDEV_TO_MAC if c not in km.MAC_CONSUMER_CODES]
    assert len(km.MAC_TO_EVDEV) == len(non_consumer)
    assert len(km.NX_TO_EVDEV) == len(km.MAC_CONSUMER_CODES)
    # NX values collide with real CGKeyCodes (NX_KEYTYPE_SOUND_UP == kVK_ANSI_A);
    # the split is what keeps the keyboard-page inverse unambiguous.
    assert 0x00 in km.MAC_TO_EVDEV and 0x00 in km.NX_TO_EVDEV
    assert km.MAC_TO_EVDEV[0x00] == km.KEY_A
    assert km.NX_TO_EVDEV[0x00] == km.KEY_VOLUMEUP


def test_win_inverse_is_lossless():
    assert len(km.WIN_TO_EVDEV) == len(km.EVDEV_TO_WIN)


def test_win_ll_to_evdev_round_trips_every_entry():
    for code, (vk, scan) in km.EVDEV_TO_WIN.items():
        extended = scan >= 0xE000
        assert km.win_ll_to_evdev(vk, scan & 0xFF, extended) == code, hex(code)


def test_win_scan_parts():
    assert km.win_scan_parts(0x1E) == (0x1E, False)
    assert km.win_scan_parts(0xE047) == (0x47, True)
    assert km.win_scan_parts(0xE020) == (0x20, True)


# --- Pure helper behavior ---------------------------------------------------


def test_is_down():
    assert km.is_down(1) is True
    assert km.is_down(2) is True  # autorepeat is still down
    assert km.is_down(0) is False


def test_held_keys_lifecycle():
    held = km.HeldKeys()
    held.note(km.KEY_A, 1)
    held.note(km.KEY_LEFTSHIFT, 1)
    held.note(km.KEY_A, 2)  # autorepeat: still held, not duplicated
    assert held.codes() == (km.KEY_A, km.KEY_LEFTSHIFT)
    held.note(km.KEY_A, 0)
    assert held.codes() == (km.KEY_LEFTSHIFT,)
    held.note(km.KEY_A, 0)  # stray release is not an error
    assert held.codes() == (km.KEY_LEFTSHIFT,)


def test_held_keys_release_all_is_sorted_and_drains():
    held = km.HeldKeys()
    held.note(km.KEY_M, 1)
    held.note(km.KEY_A, 1)
    held.note(km.KEY_RIGHTCTRL, 1)
    assert held.release_all() == (
        (km.KEY_A, 0), (km.KEY_M, 0), (km.KEY_RIGHTCTRL, 0)
    )
    assert held.release_all() == ()


def test_caps_for_lists_every_code_as_ev_key():
    caps = km.caps_for(km.EVDEV_TO_WIN)
    assert caps == tuple((1, code) for code in sorted(km.EVDEV_TO_WIN))


def test_injectable_caps_splits_supported_from_missing():
    caps = ((1, km.KEY_A), (1, 9999), (4, 4))  # unknown key, MSC_SCAN
    supported, missing = km.injectable_caps(caps, km.EVDEV_TO_WIN)
    assert supported == ((1, km.KEY_A),)
    assert missing == ((1, 9999), (4, 4))


def test_mac_modifier_event_toggle_by_flag_bit():
    # kVK_Shift (0x38) with/without kCGEventFlagMaskShift (0x20000).
    assert km.mac_modifier_event(0x38, 0x00020000) == (km.KEY_LEFTSHIFT, 1)
    assert km.mac_modifier_event(0x38, 0) == (km.KEY_LEFTSHIFT, 0)
    # kVK_RightCommand (0x36) with kCGEventFlagMaskCommand (0x100000).
    assert km.mac_modifier_event(0x36, 0x00100000) == (km.KEY_RIGHTMETA, 1)
    # kVK_CapsLock (0x39) reports lock state, one event per toggle.
    assert km.mac_modifier_event(0x39, 0x00010000) == (km.KEY_CAPSLOCK, 1)
    assert km.mac_modifier_event(0x39, 0) == (km.KEY_CAPSLOCK, 0)
    assert km.mac_modifier_event(0x3F, 0) is None  # kVK_Function: not relayed


def test_mac_media_event_and_data1_round_trip():
    for code in km.MAC_CONSUMER_CODES:
        keytype = km.EVDEV_TO_MAC[code]
        down = km.mac_media_data1(keytype, True)
        up = km.mac_media_data1(keytype, False)
        assert km.mac_media_event(down) == (code, 1), hex(code)
        assert km.mac_media_event(up) == (code, 0), hex(code)
    # Brightness (NX key types 2/3) is not ours to relay.
    assert km.mac_media_event(km.mac_media_data1(2, True)) is None
    assert km.mac_media_event(km.mac_media_data1(3, True)) is None
    # A data1 of 0 is the NX key type for volume up: still a real event.
    assert km.mac_media_event(0) == (km.KEY_VOLUMEUP, 0)


def test_windows_numpad_4_and_6_use_their_own_virtual_keys():
    assert km.EVDEV_TO_WIN[km.KEY_KP4] == (0x64, 0x4B)  # VK_NUMPAD4
    assert km.EVDEV_TO_WIN[km.KEY_KP6] == (0x66, 0x4D)  # VK_NUMPAD6
