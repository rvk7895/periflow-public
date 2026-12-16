"""Behavioral tests of the pure helpers in periflow/input/windows.py.

No native imports happen here: every test drives the pure dispatch with
fake low-level hook values. The stop() test calls the source's stop()
before it was ever started (hook is None), the one path through stop()
that touches no native code.
"""
from __future__ import annotations

import logging

import pytest

from periflow.input import KeyEvent
from periflow.input import keymaps as km
from periflow.input import windows as win
from periflow.messages import EV_KEY


def test_ll_keyboard_value():
    assert win.win_ll_keyboard_value(win.WM_KEYDOWN) == 1
    assert win.win_ll_keyboard_value(win.WM_SYSKEYDOWN) == 1
    assert win.win_ll_keyboard_value(win.WM_KEYUP) == 0
    assert win.win_ll_keyboard_value(win.WM_SYSKEYUP) == 0
    assert win.win_ll_keyboard_value(0x0102) is None  # WM_CHAR


def test_dispatch_inactive_passes_through():
    held = km.HeldKeys()
    seen: list[KeyEvent] = []
    result = win.win_ll_keyboard_dispatch(
        False, win.WM_KEYDOWN, 0x41, 0x1E, False, False, held, seen.append
    )
    assert result == 0
    assert seen == []
    assert held.codes() == ()


def test_dispatch_active_blocks_and_relays():
    held = km.HeldKeys()
    seen: list[KeyEvent] = []
    result = win.win_ll_keyboard_dispatch(
        True, win.WM_KEYDOWN, 0x41, 0x1E, False, False, held, seen.append
    )
    assert result == 1
    assert seen == [KeyEvent(EV_KEY, km.KEY_A, 1)]
    assert held.codes() == (km.KEY_A,)
    result = win.win_ll_keyboard_dispatch(
        True, win.WM_KEYUP, 0x41, 0x1E, False, False, held, seen.append
    )
    assert result == 1
    assert seen[-1] == KeyEvent(EV_KEY, km.KEY_A, 0)
    assert held.codes() == ()


def test_dispatch_translates_extended_navigation():
    held = km.HeldKeys()
    seen: list[KeyEvent] = []
    result = win.win_ll_keyboard_dispatch(
        True, win.WM_KEYDOWN, 0x24, 0x47, True, False, held, seen.append
    )  # VK_HOME with LLKHF_EXTENDED
    assert result == 1
    assert seen == [KeyEvent(EV_KEY, km.KEY_HOME, 1)]


def test_dispatch_blocks_syskey_messages():
    held = km.HeldKeys()
    seen: list[KeyEvent] = []
    result = win.win_ll_keyboard_dispatch(
        True, win.WM_SYSKEYDOWN, 0x5B, 0x5B, True, False, held, seen.append
    )  # the Windows key arrives as a sys key with the extended bit
    assert result == 1
    assert seen == [KeyEvent(EV_KEY, km.KEY_LEFTMETA, 1)]


def test_dispatch_active_blocks_even_when_untranslatable():
    """The grab is total: unknown pairs never reach the local OS."""
    held = km.HeldKeys()
    seen: list[KeyEvent] = []
    result = win.win_ll_keyboard_dispatch(
        True, win.WM_KEYDOWN, 0xFF, 0xFF, False, False, held, seen.append
    )
    assert result == 1
    assert seen == []


def test_dispatch_passes_injected_events_through():
    """LLKHF_INJECTED means local software, not the keyboard: no block, no
    relay. This is also what keeps the sink's own SendInput from looping."""
    held = km.HeldKeys()
    seen: list[KeyEvent] = []
    result = win.win_ll_keyboard_dispatch(
        True, win.WM_KEYDOWN, 0x41, 0x1E, False, True, held, seen.append
    )
    assert result == 0
    assert seen == []
    assert held.codes() == ()


def test_source_stop_releases_every_held_key():
    """stop() must first emit key-up for each held key, sorted by code."""
    source = win.WindowsKeyboardSource()
    source._active = True
    seen: list[KeyEvent] = []
    source._on_event = seen.append
    win.win_ll_keyboard_dispatch(
        True, win.WM_KEYDOWN, 0x41, 0x1E, False, False, source._held, seen.append
    )  # A down
    win.win_ll_keyboard_dispatch(
        True, win.WM_KEYDOWN, 0xA3, 0x1D, True, False, source._held, seen.append
    )  # right ctrl down
    source.stop()
    assert seen[-2:] == [
        KeyEvent(EV_KEY, km.KEY_A, 0),
        KeyEvent(EV_KEY, km.KEY_RIGHTCTRL, 0),
    ]
    assert source._held.codes() == ()


def test_ll_mouse_position_filters_to_moves():
    assert win.win_ll_mouse_position(win.WM_MOUSEMOVE, 128, 256) == (128, 256)
    assert win.win_ll_mouse_position(0x0201, 128, 256) is None  # WM_LBUTTONDOWN


def test_sendinput_parts_plain_down_up():
    scan, flags = win.win_sendinput_parts(km.KEY_A, True)
    assert (scan, flags) == (0x1E, win.KEYEVENTF_SCANCODE)
    scan, flags = win.win_sendinput_parts(km.KEY_A, False)
    assert scan == 0x1E
    assert flags == win.KEYEVENTF_SCANCODE | win.KEYEVENTF_KEYUP


def test_sendinput_parts_extended():
    scan, flags = win.win_sendinput_parts(km.KEY_HOME, True)
    assert (scan, flags) == (
        0x47,
        win.KEYEVENTF_SCANCODE | win.KEYEVENTF_EXTENDEDKEY,
    )
    scan, flags = win.win_sendinput_parts(km.KEY_MUTE, False)
    assert (scan, flags) == (
        0x20,
        win.KEYEVENTF_SCANCODE | win.KEYEVENTF_EXTENDEDKEY | win.KEYEVENTF_KEYUP,
    )


def test_sendinput_parts_unknown_is_none():
    assert win.win_sendinput_parts(9999, True) is None


def test_hook_and_sink_round_trip_whole_win_table():
    """Whatever the hook observes, the sink can inject: source -> evdev ->
    SendInput parts stay consistent across the whole table."""
    for code, (vk, scan) in km.EVDEV_TO_WIN.items():
        extended = scan >= 0xE000
        assert km.win_ll_to_evdev(vk, scan & 0xFF, extended) == code
        parts = win.win_sendinput_parts(code, True)
        assert parts is not None, hex(code)
        assert parts[0] == scan & 0xFF


def test_win_caps_are_ev_key_pairs_over_the_whole_table():
    caps = win.win_caps()
    assert caps == km.caps_for(km.EVDEV_TO_WIN)
    assert all(t == EV_KEY for t, _code in caps)
    assert km.KEY_PLAYPAUSE in {c for _t, c in caps}


def test_sink_start_accepts_partial_caps_and_warns(caplog):
    sink = win.WindowsKeySink()
    caps = ((1, km.KEY_A), (1, 9999))
    with caplog.at_level(logging.WARNING):
        sink.start(caps)  # one unknown cap is a warning, not a failure
    assert any("cannot inject" in record.message for record in caplog.records)


def test_sink_start_refuses_when_nothing_is_injectable():
    sink = win.WindowsKeySink()
    with pytest.raises(ValueError, match="no caps"):
        sink.start(((1, 9999),))
