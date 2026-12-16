"""Behavioral tests of the pure helpers in periflow/input/macos.py.

No native imports happen here: every test drives the pure dispatch and
translation functions with fake CGEventTap values. The stop() tests call
the source's stop() before it was ever started (tap is None), which is
the one path through stop() that touches no native code.
"""
from __future__ import annotations

import logging

from periflow.input import KeyEvent
from periflow.input import keymaps as km
from periflow.input import macos as mac
from periflow.messages import EV_KEY


def test_translate_key_down_and_up():
    held = km.HeldKeys()
    ev = mac.mac_translate_key_event(mac._ET_KEY_DOWN, 0x00, 0, 0, held)
    assert ev == KeyEvent(EV_KEY, km.KEY_A, 1)
    assert held.codes() == (km.KEY_A,)
    ev = mac.mac_translate_key_event(mac._ET_KEY_UP, 0x00, 0, 0, held)
    assert ev == KeyEvent(EV_KEY, km.KEY_A, 0)
    assert held.codes() == ()


def test_translate_unknown_keycode_is_none():
    held = km.HeldKeys()
    assert mac.mac_translate_key_event(mac._ET_KEY_DOWN, 0x7F, 0, 0, held) is None
    assert held.codes() == ()


def test_translate_flags_changed():
    held = km.HeldKeys()
    ev = mac.mac_translate_key_event(
        mac._ET_FLAGS_CHANGED, 0x38, 0x00020000, 0, held
    )
    assert ev == KeyEvent(EV_KEY, km.KEY_LEFTSHIFT, 1)
    assert held.codes() == (km.KEY_LEFTSHIFT,)
    ev = mac.mac_translate_key_event(mac._ET_FLAGS_CHANGED, 0x38, 0, 0, held)
    assert ev == KeyEvent(EV_KEY, km.KEY_LEFTSHIFT, 0)
    assert held.codes() == ()


def test_translate_media_key_event():
    held = km.HeldKeys()
    data1 = km.mac_media_data1(0x07, True)  # NX_KEYTYPE_MUTE press
    ev = mac.mac_translate_key_event(mac._ET_MEDIA, 0, 0, data1, held)
    assert ev == KeyEvent(EV_KEY, km.KEY_MUTE, 1)
    data1 = km.mac_media_data1(0x07, False)
    ev = mac.mac_translate_key_event(mac._ET_MEDIA, 0, 0, data1, held)
    assert ev == KeyEvent(EV_KEY, km.KEY_MUTE, 0)
    assert held.codes() == ()


def test_dispatch_inactive_is_transparent():
    """Suppression off: no relay, no bookkeeping, tap must pass events through."""
    held = km.HeldKeys()
    seen: list[KeyEvent] = []
    suppress = mac.mac_key_tap_dispatch(
        False, mac._ET_KEY_DOWN, 0x00, 0, 0, held, seen.append
    )
    assert suppress is False
    assert seen == []
    assert held.codes() == ()


def test_dispatch_active_suppresses_and_relays():
    held = km.HeldKeys()
    seen: list[KeyEvent] = []
    suppress = mac.mac_key_tap_dispatch(
        True, mac._ET_KEY_DOWN, 0x00, 0, 0, held, seen.append
    )
    assert suppress is True
    assert seen == [KeyEvent(EV_KEY, km.KEY_A, 1)]
    assert held.codes() == (km.KEY_A,)


def test_dispatch_active_suppresses_even_when_untranslatable():
    """The grab is total: an unknown key is still hidden from the local OS."""
    held = km.HeldKeys()
    seen: list[KeyEvent] = []
    suppress = mac.mac_key_tap_dispatch(
        True, mac._ET_KEY_DOWN, 0x7F, 0, 0, held, seen.append
    )
    assert suppress is True
    assert seen == []
    assert held.codes() == ()


def test_source_stop_releases_every_held_key():
    """stop() must first emit key-up for each held key, sorted by code."""
    source = mac.MacKeyboardSource()
    source._active = True
    seen: list[KeyEvent] = []
    source._on_event = seen.append
    mac.mac_key_tap_dispatch(
        True, mac._ET_KEY_DOWN, 0x00, 0, 0, source._held, seen.append
    )  # A down
    mac.mac_key_tap_dispatch(
        True, mac._ET_FLAGS_CHANGED, 0x38, 0x00020000, 0, source._held, seen.append
    )  # shift down
    source.stop()
    assert seen[-2:] == [
        KeyEvent(EV_KEY, km.KEY_A, 0),
        KeyEvent(EV_KEY, km.KEY_LEFTSHIFT, 0),
    ]
    assert source._held.codes() == ()


def test_keycode_for_splits_media_from_keystrokes():
    assert mac.mac_keycode_for(km.KEY_A) == (False, 0x00)
    assert mac.mac_keycode_for(km.KEY_DELETE) == (False, 0x75)
    assert mac.mac_keycode_for(km.KEY_MUTE) == (True, 0x07)
    assert mac.mac_keycode_for(km.KEY_VOLUMEUP) == (True, 0x00)
    assert mac.mac_keycode_for(9999) is None


def test_source_and_sink_round_trip_whole_mac_table():
    """Every keyboard-page code the sink can inject is one the source can
    observe again; consumer codes round trip through the media path."""
    for code in km.EVDEV_TO_MAC:
        is_media, native = mac.mac_keycode_for(code)
        if is_media:
            data1 = km.mac_media_data1(native, True)
            ev = mac.mac_translate_key_event(mac._ET_MEDIA, 0, 0, data1, km.HeldKeys())
            assert (ev.c, ev.v) == (code, 1)
        else:
            ev = mac.mac_translate_key_event(
                mac._ET_KEY_DOWN, native, 0, 0, km.HeldKeys()
            )
            assert (ev.c, ev.v) == (code, 1)
            ev = mac.mac_translate_key_event(
                mac._ET_KEY_UP, native, 0, 0, km.HeldKeys()
            )
            assert (ev.c, ev.v) == (code, 0)


def test_mac_caps_are_ev_key_pairs_over_the_whole_table():
    caps = mac.mac_caps()
    assert caps == km.caps_for(km.EVDEV_TO_MAC)
    assert all(t == EV_KEY for t, _code in caps)
    assert km.KEY_MUTE in {c for _t, c in caps}


def test_sink_start_accepts_partial_caps_and_warns(caplog):
    sink = mac.MacKeySink()
    caps = ((1, km.KEY_A), (1, 9999))
    with caplog.at_level(logging.WARNING):
        sink.start(caps)  # one unknown cap is a warning, not a failure
    assert any("cannot inject" in record.message for record in caplog.records)


def test_sink_start_refuses_when_nothing_is_injectable():
    import pytest

    sink = mac.MacKeySink()
    with pytest.raises(ValueError, match="no caps"):
        sink.start(((1, 9999),))
